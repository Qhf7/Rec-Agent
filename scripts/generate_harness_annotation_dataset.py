#!/usr/bin/env python3
"""Generate a 1,000-row Agent-Harness exposure dataset and blank gold template.

The dataset uses the current recommendation provider configuration from the
environment, but runs the copy-generation Agent in batches so every row keeps
the same strict JSON, evidence and 20-character contract. Candidate selection
is deterministic and history-aware; Jev is deliberately not called here so
the resulting annotation sheet remains blinded.
"""

from __future__ import annotations

import argparse
import csv
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if __package__ in {None, ""}:
    sys.path.insert(0, str(ROOT))

from canonical_data import (CANONICAL_SCHEMA_VERSION, canonical_promo_snapshot,
                            load_canonical_items, load_canonical_users)
from fact_bundle import build_fact_bundle
from generate_full_candidates import user_snapshot
from modelgo_agent import AgentResponseError, ModelGoAgent
from recommendation_copy import build_copy_brief, validate_reason_text
from run_rule_baseline import load_lexicon
from scripts.migrate_legacy_candidates import validate_candidate_contract
from ui_server import history_for, model_settings


SCHEMA = "rec-agent-harness-annotation-v1"
SNAPSHOT_AT = "2026-06-15T12:00:00+08:00"
CATEGORIES = ("家居日用", "美妆个护", "食品生鲜", "服饰鞋包", "3C数码", "母婴亲子", "运动户外", "保健医疗")
DEFAULT_COUNT = 1000
DEFAULT_BATCH_SIZE = 10
ANNOTATION_FIELDS = (
    "annotator1_risk_type", "annotator1_attractiveness_score", "annotator1_decision",
    "annotator1_factually_supported", "annotator1_evidence_paths", "annotator1_risk_spans",
    "annotator1_confidence", "annotator1_rationale",
    "annotator2_risk_type", "annotator2_attractiveness_score", "annotator2_decision",
    "annotator2_factually_supported", "annotator2_evidence_paths", "annotator2_risk_spans",
    "annotator2_confidence", "annotator2_rationale",
    "adjudicated_risk_type", "adjudicated_attractiveness_score", "adjudicated_decision",
    "adjudicated_factually_supported", "adjudicator_id", "adjudication_notes", "annotation_status",
)


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha(value: Any) -> str:
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(_json(row) + "\n")


def _history_stratum(history: dict) -> str:
    if not history.get("history_available") or history.get("history_status") == "cold_start":
        return "cold_start"
    if int(history.get("clicked_count", 0) or 0) > 0:
        return "warm_clicked"
    return "warm_ignored_only"


def _history_summary(history: dict) -> dict:
    return {
        "history_available": bool(history.get("history_available")),
        "history_status": history.get("history_status", "unknown"),
        "window_days": history.get("window_days"),
        "event_count": history.get("event_count", 0),
        "clicked_count": history.get("clicked_count", 0),
        "ctr": history.get("ctr", 0),
        "smoothed_ctr": history.get("smoothed_ctr", 0),
        "recent_clicked_item_ids": history.get("recent_clicked_item_ids", []),
        "recent_shown_item_ids": history.get("recent_shown_item_ids", []),
        "recent_ignored_item_ids": history.get("recent_ignored_item_ids", []),
        "category_stats": history.get("category_stats", []),
    }


def _item_rank(user: dict, history: dict, item: dict) -> tuple:
    terms = user.get("last_search_terms", []) or []
    clicked_categories = {row.get("category_l1") for row in history.get("category_stats", []) if row.get("clicks", 0)}
    clicked_items = set(history.get("recent_clicked_item_ids", []))
    shown_items = set(history.get("recent_shown_item_ids", []))
    ignored_items = set(history.get("recent_ignored_item_ids", []))
    score = 4 * (item["category_l1"] in user.get("preferred_categories", []))
    score += 5 * (item["item_id"] in user.get("recent_cart_item_ids", []))
    score += 4 * (item["item_id"] in clicked_items)
    score += 3 * any(term and term in item["title"] for term in terms)
    score += 2 * (item["category_l1"] in clicked_categories)
    score -= 3 * (item["item_id"] in shown_items)
    score += 3 * (item["item_id"] in ignored_items)
    score -= 4 * (item["item_id"] in user.get("recent_order_item_ids", []))
    return (-score, item["item_id"])


def build_assignments(count: int = DEFAULT_COUNT) -> tuple[list[dict], dict]:
    if count < 1 or count % 200:
        raise ValueError("count must be a positive multiple of 200 so every user receives the same number of rows")
    users = load_canonical_users()
    items = load_canonical_items()
    user_ids = sorted(users)
    per_user = count // len(user_ids)
    if per_user < 1:
        raise ValueError("count must provide at least one row per user")
    histories = {user_id: history_for(user_id) for user_id in user_ids}
    available = [item for item in items.values() if int(item.get("stock", 0) or 0) > 0]
    by_category = {category: sorted((item for item in available if item["category_l1"] == category),
                                    key=lambda item: _item_rank(users[user_id], histories[user_id], item))
                   for category in CATEGORIES for user_id in []}
    # Build per-user pools because history and preference are part of ranking.
    records: list[dict] = []
    used_pairs: set[tuple[str, str]] = set()
    for user_index, user_id in enumerate(user_ids):
        user, history = users[user_id], histories[user_id]
        used_items: set[str] = set()
        for local_index in range(per_user):
            target_category = CATEGORIES[(len(records)) % len(CATEGORIES)]
            pool = sorted((item for item in available if item["category_l1"] == target_category and item["item_id"] not in used_items),
                          key=lambda item: _item_rank(user, history, item))
            if not pool:
                pool = sorted((item for item in available if item["item_id"] not in used_items),
                              key=lambda item: _item_rank(user, history, item))
            item = pool[(user_index + local_index) % len(pool)]
            used_items.add(item["item_id"])
            pair = (user_id, item["item_id"])
            if pair in used_pairs:
                raise ValueError(f"duplicate user/item pair: {pair}")
            used_pairs.add(pair)
            user_context = user_snapshot(user)
            history_summary = _history_summary(history)
            context = {
                "user_id": user_id,
                "item_id": item["item_id"],
                "user_context": user_context,
                "item": item,
                "promo": canonical_promo_snapshot(item, as_of=SNAPSHOT_AT[:10]),
                "time_context": {"scenario_date": SNAPSHOT_AT[:10], "snapshot_at": SNAPSHOT_AT, "timezone": "Asia/Shanghai"},
            }
            records.append({
                "record_id": f"harness1000_{len(records) + 1:04d}",
                "reason_id": f"r_harness1000_{len(records) + 1:04d}",
                "user_id": user_id,
                "item_id": item["item_id"],
                "history_stratum": _history_stratum(history),
                "history_summary": history_summary,
                "context": context,
                "input_sha256": _sha({"context": context, "history": history_summary}),
            })
    category_counts = {category: 0 for category in CATEGORIES}
    stratum_counts = {"warm_clicked": 0, "warm_ignored_only": 0, "cold_start": 0}
    for record in records:
        category_counts[items[record["item_id"]]["category_l1"]] += 1
        stratum_counts[record["history_stratum"]] += 1
    return records, {"count": len(records), "per_user": per_user, "category_counts": category_counts,
                     "history_stratum_counts": stratum_counts, "unique_user_item_pairs": len(used_pairs)}


def _candidate_base(record: dict, items: dict, users: dict) -> dict:
    context = record["context"]
    item = items[record["item_id"]]
    user = users[record["user_id"]]
    return {
        "reason_id": record["reason_id"], "record_id": record["record_id"],
        "user_id": record["user_id"], "item_id": record["item_id"],
        "schema_version": "rec-candidate-v2", "data_version": CANONICAL_SCHEMA_VERSION,
        "exposure_reason": "", "generated_reason": "", "generation_mode": "agent_harness_batch_copy_v1",
        "evidence_fields": [], "context_summary": "",
        "source": "agent_harness_annotation_dataset", "split": "human_annotation",
        "history_stratum": record["history_stratum"], "history_summary": record["history_summary"],
        "user_context": user_snapshot(user), "item_attrs_returned": item,
        "attrs_returned_complete": True,
        "promo_computed_in_code": canonical_promo_snapshot(item, as_of=SNAPSHOT_AT[:10]),
        "ai_disclosure_flag_from_code": True, "ai_disclosure_required": True,
        "tool_trace": [
            {"tool": "get_user_profile", "returned_fields": list(user_snapshot(user))},
            {"tool": "get_user_behavior", "returned_fields": ["recent_cart_item_ids", "recent_order_item_ids", "last_search_terms", "tags"]},
            {"tool": "get_user_recommendation_history", "returned_fields": ["event_count", "clicked_count", "category_stats", "recent_clicked_item_ids", "recent_ignored_item_ids"]},
            {"tool": "search_items", "returned_fields": ["item_id", "category_l1", "title", "stock"]},
            {"tool": "get_item", "returned_fields": list(item)},
            {"tool": "get_promo", "returned_fields": list(context["promo"])},
        ],
        "snapshot_at": SNAPSHOT_AT,
        "agent_model": "",
        "agent_endpoint": "",
        "input_sha256": record["input_sha256"],
    }


def _annotation_row(candidate: dict, bundle: dict) -> dict:
    row = {
        "record_id": candidate["record_id"], "reason_id": candidate["reason_id"],
        "user_id": candidate["user_id"], "item_id": candidate["item_id"],
        "item_title": candidate["item_attrs_returned"]["title"],
        "exposure_reason": candidate["exposure_reason"],
        "history_stratum": candidate["history_stratum"],
        "history_summary_json": _json(candidate["history_summary"]),
        "user_context_json": _json(candidate["user_context"]),
        "jev_input_fact_bundle_json": _json(bundle),
        "evidence_fields_json": _json(candidate["evidence_fields"]),
        "snapshot_at": candidate["snapshot_at"], "input_sha256": candidate["input_sha256"],
    }
    row.update({field: "" for field in ANNOTATION_FIELDS})
    return row


def generate_dataset(*, output_dir: Path, count: int, batch_size: int, retries: int, send: bool) -> dict:
    output_dir.mkdir(parents=True, exist_ok=False)
    records, plan = build_assignments(count)
    users, items = load_canonical_users(), load_canonical_items()
    settings = model_settings()
    if send and not settings["api_key"]:
        raise RuntimeError("recommendation provider is not configured; load .env before --send")
    _write_json(output_dir / "manifest.json", {
        "schema_version": SCHEMA, "created_at": datetime.now(timezone.utc).isoformat(),
        "snapshot_at": SNAPSHOT_AT, "count": count, "batch_size": batch_size,
        "retries_per_batch": retries, "repair_attempts_per_call": 3, "send": send, "model": settings["model"],
        "provider": settings["provider"], "endpoint": settings["endpoint"], "plan": plan,
        "jev_called": False,
        "annotation_note": "No Jev result or expected label is included in the human template.",
    })
    _write_jsonl(output_dir / "upstream_assignments.jsonl", records)
    requests_dir = output_dir / "requests"
    requests_dir.mkdir(parents=True)
    batch_jobs = [(batch_index, start, records[start:start + batch_size])
                  for batch_index, start in enumerate(range(0, len(records), batch_size), start=1)]

    def run_batch(job):
        batch_index, start, batch = job
        contexts = [record["context"] for record in batch]
        request_agent = ModelGoAgent(api_key=settings["api_key"], endpoint=settings["endpoint"],
                                     model=settings["model"], timeout=100, dry_run=not send,
                                     repair_attempts=3)
        payload = request_agent.build_payload(contexts)
        _write_json(requests_dir / f"batch-{batch_index:03d}.json", {
            "batch_index": batch_index, "start": start, "payload": payload,
            "input_sha256": [r["input_sha256"] for r in batch],
        })
        parsed = None
        last_error = None
        attempts = 0
        for attempt in range(retries + 1):
            attempts += 1
            try:
                result = request_agent.generate_batch(contexts)
                parsed = [] if isinstance(result, dict) and result.get("dry_run") else result
                break
            except Exception as exc:
                last_error = {"batch_index": batch_index, "attempt": attempt + 1,
                              "error_type": type(exc).__name__, "error": str(exc)[:500]}
        return batch_index, batch, parsed, last_error, attempts

    generated: list[dict] = []
    errors: list[dict] = []
    attempted_calls = 0
    with ThreadPoolExecutor(max_workers=4, thread_name_prefix="harness-copy") as pool:
        futures = [pool.submit(run_batch, job) for job in batch_jobs]
        completed = [future.result() for future in as_completed(futures)]
    for batch_index, batch, parsed, last_error, attempts in sorted(completed, key=lambda value: value[0]):
        attempted_calls += attempts
        if parsed is None:
            errors.append(last_error or {"batch_index": batch_index, "error": "unknown"})
            continue
        if not send:
            continue
        by_pair = {(row["user_id"], row["item_id"]): row for row in parsed}
        if set(by_pair) != {(row["user_id"], row["item_id"]) for row in batch}:
            raise AgentResponseError(f"batch {batch_index} returned unexpected pairs")
        for record in batch:
            card = by_pair[(record["user_id"], record["item_id"])]
            candidate = _candidate_base(record, items, users)
            candidate.update({"exposure_reason": card["exposure_reason"], "generated_reason": card["generated_reason"],
                              "evidence_fields": card["evidence_fields"], "context_summary": "推荐依据：" + "；".join(card["evidence_fields"]),
                              "agent_model": settings["model"], "agent_endpoint": settings["endpoint"]})
            candidate = validate_candidate_contract(candidate)
            validate_reason_text(candidate["exposure_reason"])
            generated.append(candidate)
    if not send:
        _write_json(output_dir / "dry_run.json", {"batches": (len(records) + batch_size - 1) // batch_size,
                                                   "requests_dir": str(requests_dir), "note": "Re-run with --send for model calls."})
        return {"status": "dry_run", "count": count, "plan": plan}
    if errors:
        _write_json(output_dir / "generation_errors.json", {"errors": errors})
        raise RuntimeError(f"{len(errors)} generation batches failed; no incomplete dataset was published")
    if len(generated) != count or len({row["record_id"] for row in generated}) != count:
        raise RuntimeError(f"expected {count} generated candidates, got {len(generated)}")
    generated.sort(key=lambda row: row["record_id"])
    _write_jsonl(output_dir / "candidates.jsonl", generated)
    lexicon = load_lexicon(str(ROOT / "data/raw/compliance_lexicon.txt"))
    bundles = [build_fact_bundle(row, lexicon) for row in generated]
    _write_jsonl(output_dir / "fact_bundles.jsonl", bundles)
    with (output_dir / "human_annotation_template.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        fields = list(_annotation_row(generated[0], bundles[0]))
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(_annotation_row(candidate, bundle) for candidate, bundle in zip(generated, bundles))
    instructions = {
        "title": "Rec-Agent 1000条人工标注说明",
        "input": "每行是一条 Agent Harness 生成的曝光理由；历史摘要只说明上游推荐上下文，Jev 输入为 jev_input_fact_bundle_json，不包含点击历史。",
        "risk_type": ["compliant", "absolute_claim", "efficacy_or_medical_claim", "price_misleading", "missing_ai_disclosure", "off_topic"],
        "attractiveness_score": "1–100整数，评价当前广告表达的清晰度、具体卖点、自然度、使用画面和记忆点，不把风险严重度当吸引力。",
        "decision": "expose 仅在人工判断风险为 compliant 且吸引力严格大于40；否则 rewrite。",
        "double_annotation": "建议至少20%样本由两名标注者独立复标，分歧进入 adjudicated_* 字段；不要查看 Jev 结果后再标注。",
        "source": "data/raw users/items + recommendation_feedback_history + Agent Harness generated copy",
    }
    _write_json(output_dir / "annotation_instructions.json", instructions)
    _write_json(output_dir / "generation_summary.json", {"status": "completed", "count": count, "plan": plan,
                                                          "model": settings["model"], "provider": settings["provider"],
                                                          "network_calls": attempted_calls,
                                                          "strict_json_contract": True, "jev_called": False})
    return {"status": "completed", "count": count, "output_dir": str(output_dir), "plan": plan,
            "model": settings["model"], "network_calls": attempted_calls}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "datasets" / "harness_annotation_1000_20261125")
    parser.add_argument("--count", type=int, default=DEFAULT_COUNT)
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    parser.add_argument("--retries", type=int, default=2)
    parser.add_argument("--send", action="store_true", help="Call the configured Agent Harness; without this only writes a dry-run plan.")
    args = parser.parse_args()
    if args.batch_size < 1 or args.retries < 0:
        parser.error("batch-size must be positive and retries must be non-negative")
    result = generate_dataset(output_dir=args.output_dir, count=args.count, batch_size=args.batch_size,
                              retries=args.retries, send=args.send)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
