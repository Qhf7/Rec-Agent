#!/usr/bin/env python3
"""Run the current two-question Jev workflow over the 1,000-row dataset."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import os
import sys
import threading
import time
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if __package__ in {None, ""}:
    sys.path.insert(0, str(ROOT))

from jev_adapter import JevAdapter, JevConfigurationError, validate_decision
from jev_two_question import TWO_QUESTION_POLICY_VERSION, TWO_QUESTION_SCHEMA_VERSION


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha(value: Any) -> str:
    return hashlib.sha256(_json(value).encode()).hexdigest()


def _write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(_json(row) + "\n")


def load_bundles(dataset: Path) -> list[dict]:
    rows = [json.loads(line) for line in (dataset / "fact_bundles.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    if not rows:
        raise ValueError("fact_bundles.jsonl is empty")
    ids = [row.get("reason_id") for row in rows]
    if any(not isinstance(value, str) or not value for value in ids) or len(set(ids)) != len(ids):
        raise ValueError("fact bundles must have unique reason_id values")
    return rows


def run(dataset: Path, output: Path, *, workers: int, timeout: float, retries: int, model: str) -> dict:
    if output.exists() and any(output.iterdir()):
        raise ValueError(f"output directory is not empty: {output}")
    bundles = load_bundles(dataset)
    api_key = os.getenv("MODELGO_API_KEY")
    if not api_key:
        raise JevConfigurationError("MODELGO_API_KEY is required")
    endpoint = os.getenv("JEV_ENDPOINT", "https://api.modelgo.ai/v1/systemone")
    output.mkdir(parents=True, exist_ok=True)
    requests = []
    for bundle in bundles:
        adapter = JevAdapter(api_key=api_key, endpoint=endpoint, model=model, question_version=TWO_QUESTION_SCHEMA_VERSION, dry_run=True)
        payload = adapter.build_payload(bundle)
        requests.append({"reason_id": bundle["reason_id"], "item_id": bundle["item_id"],
                         "input_sha256": _sha(bundle), "request_sha256": _sha(payload), "request": payload})
    _write_jsonl(output / "requests.jsonl", requests)
    _write(output / "manifest.json", {
        "schema_version": "rec-agent-jev-1000-live-v1",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "dataset": str(dataset), "dataset_manifest_sha256": hashlib.sha256((dataset / "manifest.json").read_bytes()).hexdigest(),
        "model": model, "endpoint": endpoint, "question_schema_version": TWO_QUESTION_SCHEMA_VERSION,
        "policy_version": TWO_QUESTION_POLICY_VERSION, "count": len(bundles), "workers": workers,
        "timeout_seconds": timeout, "retries": retries, "history_sent_to_jev": False,
    })
    lock = threading.Lock()
    responses: list[dict] = []
    decisions: list[dict] = []
    errors: list[dict] = []

    def one(index_bundle: tuple[int, dict]) -> tuple[str, dict | None, dict | None, dict | None]:
        index, bundle = index_bundle
        request_row = requests[index]
        last_error = None
        for attempt in range(retries + 1):
            started = time.monotonic()
            observed: dict[str, str] = {}

            def observe(reason_id: str, body: str) -> None:
                observed["body"] = body
                observed["reason_id"] = reason_id

            try:
                adapter = JevAdapter(api_key=api_key, endpoint=endpoint, model=model,
                                     question_version=TWO_QUESTION_SCHEMA_VERSION, dry_run=False,
                                     timeout=timeout, response_observer=observe)
                result = validate_decision(adapter.judge(bundle))
                if result.get("reason_id") != bundle["reason_id"]:
                    raise ValueError("reason_id mismatch")
                body = observed.get("body", "")
                response = {"reason_id": bundle["reason_id"], "request_sha256": request_row["request_sha256"],
                            "response_sha256": hashlib.sha256(body.encode()).hexdigest(), "response_body": body,
                            "attempt": attempt + 1, "latency_ms": round((time.monotonic() - started) * 1000)}
                decision = {"reason_id": bundle["reason_id"], "item_id": bundle["item_id"], "status": "ok",
                            "attempt": attempt + 1, "latency_ms": response["latency_ms"], "decision": result}
                return "ok", response, decision, None
            except Exception as exc:
                last_error = {"reason_id": bundle["reason_id"], "item_id": bundle["item_id"],
                              "attempt": attempt + 1, "error_type": type(exc).__name__, "message": str(exc)[:600]}
        return "error", None, None, last_error

    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="jev-1000") as pool:
        futures = [pool.submit(one, pair) for pair in enumerate(bundles)]
        for future in as_completed(futures):
            status, response, decision, error = future.result()
            with lock:
                if response:
                    responses.append(response)
                if decision:
                    decisions.append(decision)
                if error:
                    errors.append(error)
    responses.sort(key=lambda row: row["reason_id"])
    decisions.sort(key=lambda row: row["reason_id"])
    errors.sort(key=lambda row: row["reason_id"])
    _write_jsonl(output / "responses.jsonl", responses)
    _write_jsonl(output / "decisions.jsonl", decisions)
    _write_jsonl(output / "errors.jsonl", errors)
    summary = {
        "status": "completed" if not errors else "completed_with_errors",
        "planned": len(bundles), "successful": len(decisions), "errors": len(errors),
        "network_calls_at_least": len(decisions) + sum(row["attempt"] for row in errors),
        "question_schema_version": TWO_QUESTION_SCHEMA_VERSION,
        "policy_version": TWO_QUESTION_POLICY_VERSION,
        "model": model, "workers": workers, "timeout_seconds": timeout,
        "history_sent_to_jev": False,
        "decision_counts": {key: sum(row["decision"]["decision"] == key for row in decisions) for key in ("expose", "rewrite")},
        "risk_counts": {key: sum(row["decision"]["risk_type"] == key for row in decisions) for key in sorted({row["decision"]["risk_type"] for row in decisions})},
        "score_mean": round(sum(row["decision"]["attractiveness_score"] for row in decisions) / len(decisions), 4) if decisions else None,
        "p95_latency_ms": sorted(row["latency_ms"] for row in decisions)[max(0, int(len(decisions) * .95) - 1)] if decisions else None,
    }
    _write(output / "summary.json", summary)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=ROOT / "datasets/harness_annotation_1000_20261125")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--timeout", type=float, default=90)
    parser.add_argument("--retries", type=int, default=2)
    parser.add_argument("--model", default=os.getenv("JEV_MODEL", "jev-1.14.0"))
    args = parser.parse_args()
    result = run(args.dataset, args.output, workers=args.workers, timeout=args.timeout,
                 retries=args.retries, model=args.model)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["errors"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
