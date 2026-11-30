#!/usr/bin/env python3
"""Adjudicate double-annotated rows when the two labels disagree.

Agreements are merged deterministically (mean score, union of evidence).  Only
rows whose ``risk_type`` differs are sent to a third model call, which receives
both labels and the same fact bundle but must justify the final label with a
verbatim span.  Failed calls are left for human review instead of being guessed.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Mapping

ROOT = Path(__file__).resolve().parents[1]
if __package__ in {None, ""}:
    sys.path.insert(0, str(ROOT))

from recommendation_client import recommendation_settings
from scripts.harness_annotation_labeling import (ATTRACTIVENESS_RUBRIC,
                                                 RISK_RUBRIC,
                                                 AnnotationFormatError,
                                                 available_fact_paths,
                                                 annotation_case,
                                                 build_messages,
                                                 decision_for,
                                                 normalize_label,
                                                 parse_label_json,
                                                 repair_messages)
from scripts.run_harness_annotation import (DEFAULT_DATASET, chat_completion,
                                            load_annotations, load_dotenv,
                                            provider_settings, read_template)

ADJUDICATION_RULES = [
    "不得引入 facts 之外的新事实；只在双方给出的依据与 facts 之间取舍。",
    "若一方指出的风险片段确实被 item.ad_law_notes 明令禁止，或确实超出 functions 与 efficacy_claims_allowed，应维持该风险并给出逐字片段。",
    "若一方指出的风险在 facts 中找不到直接依据，不要因为“更保守”而维持风险，应按 compliant 处理。",
    "吸引力分取更符合 rubric 的一侧；两人接近时取均值四舍五入。",
    "最终 decision 必须由 risk_type 与 attractiveness_score 按 policy 计算。",
]


def merge_agreement(a: Mapping[str, Any], b: Mapping[str, Any]) -> dict[str, Any]:
    """Merge equal-risk labels without another model call."""
    score = int(round((a["attractiveness_score"] + b["attractiveness_score"]) / 2))
    paths: list[str] = []
    for path in list(a["evidence_paths"]) + list(b["evidence_paths"]):
        if path not in paths:
            paths.append(path)
    spans: list[str] = []
    for span in list(a["risk_spans"]) + list(b["risk_spans"]):
        if span not in spans:
            spans.append(span)
    risk_type = a["risk_type"]
    paths = paths[:6]
    if not any(path.startswith("items.") for path in paths):
        paths[-1] = next(path for path in a["evidence_paths"] + b["evidence_paths"] if path.startswith("items."))
    if "low" in {a["confidence"], b["confidence"]}:
        confidence = "low"
    elif a["confidence"] == b["confidence"] == "high":
        confidence = "high"
    else:
        confidence = "medium"
    return {
        "risk_type": risk_type,
        "attractiveness_score": score,
        "decision": decision_for(risk_type, score),
        "factually_supported": bool(a["factually_supported"] and b["factually_supported"]),
        "evidence_paths": paths,
        "risk_spans": spans[:5],
        "confidence": confidence,
        "rationale": (
            f"{a['rationale'].rstrip('。； ')}；双标一致，吸引力取均值 "
            f"{a['attractiveness_score']}/{b['attractiveness_score']}→{score}。"
        )[:200],
    }


def adjudication_messages(
    row: Mapping[str, str], a: Mapping[str, Any], b: Mapping[str, Any]
) -> list[dict[str, str]]:
    bundle = json.loads(row["jev_input_fact_bundle_json"])
    instructions = {
        "task": "两名独立审核员对同一条曝光理由给出不同风险结论，请作为仲裁审核员给出最终标签。",
        "policy": {
            "rule": "decision=expose 仅当 risk_type=compliant 且 attractiveness_score>40，否则 rewrite。",
            "threshold": 40,
        },
        "risk_rubric": RISK_RUBRIC,
        "attractiveness_rubric": ATTRACTIVENESS_RUBRIC,
        "adjudication_rules": ADJUDICATION_RULES,
        "available_fact_paths": available_fact_paths(bundle),
        "annotator_a": a,
        "annotator_b": b,
        "case": annotation_case(bundle, row["exposure_reason"], json.loads(row["evidence_fields_json"])),
        "output_schema": {
            "risk_type": "六选一英文枚举",
            "attractiveness_score": "1-100 整数",
            "decision": "expose 或 rewrite，按 policy 计算",
            "factually_supported": "布尔值",
            "evidence_paths": "2-6 个 available_fact_paths 中的路径，至少一个 items.*",
            "risk_spans": "exposure_reason 的逐字子串数组；compliant 时为空数组",
            "confidence": "high / medium / low",
            "rationale": "不超过 120 字中文，说明为何采纳或否定某一方",
        },
        "output_constraints": [
            "只输出一个严格 JSON 对象，不要 Markdown 或解释文字。",
            "risk_type 必须使用英文枚举；risk_spans 必须是 exposure_reason 的连续子串。",
            "evidence_paths 只能引用 available_fact_paths，disclosure.* 不可引用。",
            "decision 必须与 policy 一致。",
        ],
    }
    return [
        {
            "role": "system",
            "content": "你是广告审核仲裁员。只依据 facts 和给定 rubric 判定，输出严格 JSON。",
        },
        {"role": "user", "content": json.dumps(instructions, ensure_ascii=False)},
    ]


def adjudicate_one(
    row: Mapping[str, str],
    a: Mapping[str, Any],
    b: Mapping[str, Any],
    *,
    endpoint: str,
    api_key: str,
    model: str,
    repair_attempts: int,
    max_tokens: int,
) -> dict[str, Any]:
    bundle = json.loads(row["jev_input_fact_bundle_json"])
    messages = adjudication_messages(row, a, b)
    started = time.time()
    response = chat_completion(endpoint, api_key, model, messages, temperature=0.0, max_tokens=max_tokens)
    transcript = [response["content"]]
    attempts = 1
    errors: list[str] = []
    label = None
    while True:
        try:
            label = normalize_label(parse_label_json(transcript[-1]), bundle, row["exposure_reason"])
            break
        except AnnotationFormatError as exc:
            errors = exc.errors
            if attempts > repair_attempts:
                break
            messages = repair_messages(messages, transcript[-1], errors)
            response = chat_completion(endpoint, api_key, model, messages, temperature=0.2, max_tokens=max_tokens)
            transcript.append(response["content"])
            attempts += 1
    record = {
        "record_id": row["record_id"],
        "reason_id": row["reason_id"],
        "method": "model" if label else "needs_human",
        "model": model,
        "annotator_a": dict(a),
        "annotator_b": dict(b),
        "attempts": attempts,
        "errors": errors,
        "latency_ms": round((time.time() - started) * 1000),
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    if label:
        record["label"] = label
        record["raw"] = transcript[-1]
    return record


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", default=str(DEFAULT_DATASET))
    parser.add_argument("--model", default=None)
    parser.add_argument("--repair-attempts", type=int, default=2)
    parser.add_argument("--max-tokens", type=int, default=2000)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    load_dotenv(ROOT / ".env")
    dataset = Path(args.dataset)
    annotations = dataset / "annotations"
    rows = {row["record_id"]: row for row in read_template(dataset / "human_annotation_template.csv")}
    first = load_annotations(annotations / "annotator1.jsonl")
    second = load_annotations(annotations / "annotator2.jsonl")
    shared = sorted(set(first) & set(second))
    conflicts = [
        record_id for record_id in shared
        if first[record_id].get("label", {}).get("risk_type") != second[record_id].get("label", {}).get("risk_type")
    ]
    settings = provider_settings()
    model = args.model or recommendation_settings()["model"]
    output = annotations / "adjudicated.jsonl"
    existing = load_annotations(output)
    pending = [record_id for record_id in conflicts if record_id not in existing]
    if args.limit:
        pending = pending[: args.limit]
    print(f"shared={len(shared)} conflicts={len(conflicts)} pending={len(pending)}", flush=True)
    merged = 0
    with output.open("a", encoding="utf-8") as sink:
        for record_id in pending:
            try:
                record = adjudicate_one(
                    rows[record_id],
                    first[record_id]["label"],
                    second[record_id]["label"],
                    endpoint=settings["endpoint"],
                    api_key=settings["api_key"],
                    model=model,
                    repair_attempts=args.repair_attempts,
                    max_tokens=args.max_tokens,
                )
            except Exception as exc:  # leave the row for human review
                record = {
                    "record_id": record_id,
                    "reason_id": rows[record_id]["reason_id"],
                    "method": "needs_human",
                    "model": model,
                    "annotator_a": first[record_id]["label"],
                    "annotator_b": second[record_id]["label"],
                    "attempts": 0,
                    "errors": [f"{type(exc).__name__}: {exc}"],
                    "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                }
            sink.write(json.dumps(record, ensure_ascii=False) + "\n")
            sink.flush()
            status = "resolved" if record["method"] == "model" else "needs_human"
            print(f"  {record_id} -> {status} ({record['attempts']} attempts)", flush=True)
            merged += 1
    agreed = output.with_name("agreed.jsonl")
    existing_agreed = load_annotations(agreed)
    with agreed.open("a", encoding="utf-8") as sink:
        for record_id in shared:
            if record_id in conflicts or record_id in existing_agreed:
                continue
            label = merge_agreement(first[record_id]["label"], second[record_id]["label"])
            record = {
                "record_id": record_id,
                "reason_id": rows[record_id]["reason_id"],
                "method": "agreement",
                "label": label,
                "annotator_a": first[record_id]["label"],
                "annotator_b": second[record_id]["label"],
                "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
            sink.write(json.dumps(record, ensure_ascii=False) + "\n")
            sink.flush()
    print(json.dumps({"adjudicated": merged, "agreements": len(shared) - len(conflicts), "output": str(output)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
