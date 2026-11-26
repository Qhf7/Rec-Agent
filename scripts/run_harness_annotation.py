#!/usr/bin/env python3
"""Run model annotators over the harness annotation dataset.

Passes:
  annotator1  - primary labels for every template row
  annotator2  - independent labels for the double-annotation sample
  adjudicate  - third-model review of rows where annotator1 and annotator2 disagree

Every answer is parsed as strict JSON, validated against the label contract and
repaired at most ``--repair-attempts`` times.  Results are appended to JSONL so
a run can resume after an interruption.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import http.client
import json
import os
import random
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
if __package__ in {None, ""}:
    sys.path.insert(0, str(ROOT))

from jev_adapter import build_ssl_context
from scripts.annotation_screen import screen_row
from scripts.harness_annotation_labeling import (AnnotationFormatError,
                                                 build_messages,
                                                 normalize_label,
                                                 parse_label_json,
                                                 repair_messages)

DEFAULT_DATASET = ROOT / "datasets" / "harness_annotation_1000_20261125"
PASS_NAMES = ("annotator1", "annotator2", "adjudicate")


class ProviderError(RuntimeError):
    pass


def load_dotenv(path: Path) -> None:
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and value and not os.environ.get(key):
            os.environ[key] = value


def provider_settings() -> dict[str, str]:
    base = os.getenv("DEEPSEEK_BASE_URL", "").rstrip("/")
    key = os.getenv("DEEPSEEK_API_KEY", "")
    if not base or not key:
        raise ProviderError("DEEPSEEK_BASE_URL and DEEPSEEK_API_KEY are required")
    return {"endpoint": base + "/chat/completions", "api_key": key}


def chat_completion(
    endpoint: str,
    api_key: str,
    model: str,
    messages: list[dict[str, str]],
    *,
    temperature: float = 0.0,
    max_tokens: int = 2000,
    timeout: float = 180.0,
    retries: int = 3,
) -> dict[str, Any]:
    payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        request = urllib.request.Request(
            endpoint,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout, context=build_ssl_context()) as response:
                body = json.loads(response.read().decode("utf-8"))
            message = body["choices"][0]["message"]
            return {
                "content": message.get("content") or "",
                "reasoning": message.get("reasoning_content") or "",
                "usage": body.get("usage") or {},
                "model": body.get("model") or model,
            }
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:600]
            last_error = ProviderError(f"HTTP {exc.code}: {detail}")
            if exc.code not in {408, 409, 425, 429, 500, 502, 503, 504}:
                raise last_error from exc
        except (urllib.error.URLError, TimeoutError, http.client.HTTPException, ConnectionError) as exc:
            last_error = ProviderError(f"request failed: {type(exc).__name__}: {exc}")
        except (KeyError, IndexError, TypeError) as exc:
            last_error = ProviderError(f"response missing choices[0].message: {exc}")
        time.sleep(min(30.0, 2.0 ** attempt))
    raise last_error or ProviderError("request failed")


def read_template(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    if not rows:
        raise ValueError(f"empty annotation template: {path}")
    return rows


def load_annotations(path: Path) -> dict[str, dict[str, Any]]:
    labels: dict[str, dict[str, Any]] = {}
    if not path.is_file():
        return labels
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            record = json.loads(line)
            labels[record["record_id"]] = record
    return labels


def choose_double_sample(rows: Sequence[Mapping[str, str]], *, fraction: float, seed: int,
                         extra_ids: Iterable[str] = ()) -> list[str]:
    """Category x history stratum sample, plus every row with a hard screen signal."""
    flagged = [row["record_id"] for row in rows if screen_row(row)["flagged"]]
    chosen = set(flagged) | set(extra_ids)
    target = max(len(chosen), round(len(rows) * fraction))
    rng = random.Random(seed)
    cells: dict[tuple[str, str], list[str]] = {}
    for row in rows:
        if row["record_id"] in chosen:
            continue
        bundle = json.loads(row["jev_input_fact_bundle_json"])
        key = (bundle["item"]["category_l1"], row["history_stratum"])
        cells.setdefault(key, []).append(row["record_id"])
    for ids in cells.values():
        ids.sort()
        rng.shuffle(ids)
    cursor = {key: 0 for key in cells}
    keys = sorted(cells)
    while len(chosen) < target:
        progressed = False
        for key in keys:
            if len(chosen) >= target:
                break
            index = cursor[key]
            if index < len(cells[key]):
                chosen.add(cells[key][index])
                cursor[key] += 1
                progressed = True
        if not progressed:
            break
    return sorted(chosen)


def label_one(
    row: Mapping[str, str],
    *,
    endpoint: str,
    api_key: str,
    model: str,
    pass_name: str,
    prompt_variant: str,
    repair_attempts: int,
    temperature: float,
    max_tokens: int,
) -> dict[str, Any]:
    bundle = json.loads(row["jev_input_fact_bundle_json"])
    reason = row["exposure_reason"]
    claimed = json.loads(row["evidence_fields_json"])
    messages = build_messages(bundle, reason, claimed, variant=prompt_variant)
    prompt_sha = hashlib.sha256(json.dumps(messages, ensure_ascii=False).encode()).hexdigest()
    started = time.time()
    errors: list[str] = []
    transcript: list[str] = []
    response = chat_completion(endpoint, api_key, model, messages, temperature=temperature, max_tokens=max_tokens)
    transcript.append(response["content"])
    attempts = 1
    label: dict[str, Any] | None = None
    while True:
        try:
            label = normalize_label(parse_label_json(transcript[-1]), bundle, reason)
            break
        except AnnotationFormatError as exc:
            errors = exc.errors
            if attempts > repair_attempts:
                break
            messages = repair_messages(messages, transcript[-1], errors)
            response = chat_completion(endpoint, api_key, model, messages, temperature=0.2, max_tokens=max_tokens)
            transcript.append(response["content"])
            attempts += 1
    if label is None:
        return {
            "record_id": row["record_id"],
            "reason_id": row["reason_id"],
            "pass": pass_name,
            "model": model,
            "status": "failed",
            "errors": errors,
            "attempts": attempts,
            "raw": transcript[-1][:4000],
            "latency_ms": round((time.time() - started) * 1000),
            "prompt_sha256": prompt_sha,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
    return {
        "record_id": row["record_id"],
        "reason_id": row["reason_id"],
        "pass": pass_name,
        "model": model,
        "status": "ok",
        "label": label,
        "attempts": attempts,
        "repair_errors": errors,
        "raw": transcript[-1],
        "usage": response.get("usage") or {},
        "latency_ms": round((time.time() - started) * 1000),
        "prompt_sha256": prompt_sha,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


def run_pass(args: argparse.Namespace) -> dict[str, Any]:
    dataset = Path(args.dataset)
    rows = read_template(dataset / "human_annotation_template.csv")
    by_id = {row["record_id"]: row for row in rows}
    if args.record_ids:
        record_ids = [value.strip() for value in Path(args.record_ids).read_text(encoding="utf-8").splitlines() if value.strip()]
    elif args.sample_fraction:
        extra: list[str] = []
        previous = load_annotations(dataset / "annotations" / "annotator1.jsonl")
        extra = [record_id for record_id, record in previous.items() if record.get("label", {}).get("risk_type") not in (None, "compliant")]
        record_ids = choose_double_sample(rows, fraction=args.sample_fraction, seed=args.sample_seed, extra_ids=extra)
    else:
        record_ids = [row["record_id"] for row in rows]
    if args.limit:
        record_ids = record_ids[: args.limit]
    unknown = [record_id for record_id in record_ids if record_id not in by_id]
    if unknown:
        raise ValueError(f"unknown record_id values: {unknown[:5]}")

    variant = args.prompt_variant or ("independent" if args.pass_name == "annotator2" else "primary")
    settings = provider_settings()
    output = Path(args.output) if args.output else dataset / "annotations" / f"{args.pass_name}.jsonl"
    output.parent.mkdir(parents=True, exist_ok=True)
    existing = load_annotations(output)
    todo = [by_id[record_id] for record_id in record_ids if record_id not in existing]
    print(f"{args.pass_name}: {len(record_ids)} selected, {len(existing)} already labeled, {len(todo)} to run", flush=True)
    if args.dry_run:
        return {"pass": args.pass_name, "selected": len(record_ids), "pending": len(todo), "output": str(output)}

    lock = threading.Lock()
    counts = {"ok": 0, "failed": 0, "repaired": 0}

    def worker(row: Mapping[str, str]) -> dict[str, Any]:
        try:
            return label_one(
                row,
                endpoint=settings["endpoint"],
                api_key=settings["api_key"],
                model=args.model,
                pass_name=args.pass_name,
                prompt_variant=variant,
                repair_attempts=args.repair_attempts,
                temperature=args.temperature,
                max_tokens=args.max_tokens,
            )
        except Exception as exc:  # keep one transport failure from aborting the batch
            return {
                "record_id": row["record_id"],
                "reason_id": row["reason_id"],
                "pass": args.pass_name,
                "model": args.model,
                "status": "failed",
                "errors": [f"{type(exc).__name__}: {exc}"],
                "attempts": 0,
                "latency_ms": 0,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }

    with output.open("a", encoding="utf-8") as sink, ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(worker, row): row for row in todo}
        for index, future in enumerate(as_completed(futures), 1):
            record = future.result()
            with lock:
                sink.write(json.dumps(record, ensure_ascii=False) + "\n")
                sink.flush()
                counts["ok" if record["status"] == "ok" else "failed"] += 1
                if record.get("attempts", 0) > 1 and record["status"] == "ok":
                    counts["repaired"] += 1
            if index % 25 == 0 or index == len(todo):
                print(f"  {index}/{len(todo)} ok={counts['ok']} failed={counts['failed']} repaired={counts['repaired']}", flush=True)
    summary = {"pass": args.pass_name, "model": args.model, "selected": len(record_ids), **counts, "output": str(output)}
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    return summary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", default=str(DEFAULT_DATASET))
    parser.add_argument("--pass", dest="pass_name", choices=PASS_NAMES, required=True)
    parser.add_argument("--model", default=os.getenv("DEEPSEEK_MODEL", "deepseek-v4.1-flash-1017"))
    parser.add_argument("--output")
    parser.add_argument("--record-ids", help="file with one record_id per line")
    parser.add_argument("--sample-fraction", type=float, default=0.0)
    parser.add_argument("--sample-seed", type=int, default=20261125)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--repair-attempts", type=int, default=2)
    parser.add_argument("--temperature", type=float, default=None)
    parser.add_argument("--prompt-variant", choices=("primary", "independent"))
    parser.add_argument("--max-tokens", type=int, default=2000)
    parser.add_argument("--dry-run", action="store_true")
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    load_dotenv(ROOT / ".env")
    if args.temperature is None:
        args.temperature = 0.6 if args.pass_name == "annotator2" else 0.0
    if args.pass_name == "adjudicate":
        raise SystemExit("use scripts/adjudicate_harness_annotation.py for the adjudication pass")
    summary = run_pass(args)
    if summary.get("failed"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
