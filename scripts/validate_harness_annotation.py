#!/usr/bin/env python3
"""Validate the completed annotation sheet and reference labels."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Mapping

ROOT = Path(__file__).resolve().parents[1]
if __package__ in {None, ""}:
    sys.path.insert(0, str(ROOT))

from scripts.harness_annotation_labeling import (CONFIDENCES, RISK_TYPES,
                                                 decision_for)
from jev_protocol import _evidence_path_present

STATUSES = {"single_annotator", "double_annotated", "double_adjudicated", "needs_human"}
REQUIRED = (
    "adjudicated_risk_type", "adjudicated_attractiveness_score", "adjudicated_decision",
    "adjudicated_factually_supported", "adjudicator_id", "adjudication_notes", "annotation_status",
)


def _json_list(value: str) -> list[Any] | None:
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, list) else None


def validate_rows(rows: list[Mapping[str, str]]) -> dict[str, Any]:
    errors: list[str] = []
    seen: set[str] = set()
    status_counts: Counter[str] = Counter()
    for row in rows:
        record_id = row["record_id"]
        if record_id in seen:
            errors.append(f"{record_id}: duplicate record_id")
        seen.add(record_id)
        if row["annotation_status"] not in STATUSES:
            errors.append(f"{record_id}: invalid annotation_status {row['annotation_status']!r}")
        status_counts[row["annotation_status"]] += 1
        for column in REQUIRED:
            if not row.get(column, "").strip():
                errors.append(f"{record_id}: empty adjudicated column {column}")
        bundle = json.loads(row["jev_input_fact_bundle_json"])
        reason = row["exposure_reason"]
        for prefix in ("annotator1", "annotator2", "adjudicated"):
            risk = row.get(f"{prefix}_risk_type", "")
            if not risk and prefix == "annotator2":
                continue
            if risk not in RISK_TYPES:
                errors.append(f"{record_id}: {prefix}_risk_type invalid")
                continue
            try:
                score = int(row[f"{prefix}_attractiveness_score"])
            except (KeyError, TypeError, ValueError):
                errors.append(f"{record_id}: {prefix}_attractiveness_score not an integer")
                continue
            if not 1 <= score <= 100:
                errors.append(f"{record_id}: {prefix}_attractiveness_score out of range")
            expected = decision_for(risk, score)
            if row.get(f"{prefix}_decision") != expected:
                errors.append(f"{record_id}: {prefix}_decision {row.get(f'{prefix}_decision')!r} != {expected}")
            if row.get(f"{prefix}_factually_supported") not in {"True", "False"}:
                errors.append(f"{record_id}: {prefix}_factually_supported invalid")
            if row.get(f"{prefix}_confidence") not in CONFIDENCES:
                errors.append(f"{record_id}: {prefix}_confidence invalid")
            paths = _json_list(row.get(f"{prefix}_evidence_paths", ""))
            if paths is None or not 2 <= len(paths) <= 6:
                errors.append(f"{record_id}: {prefix}_evidence_paths must hold 2-6 items")
            else:
                invalid = [path for path in paths if not isinstance(path, str) or not _evidence_path_present(path, bundle)]
                if invalid:
                    errors.append(f"{record_id}: {prefix}_evidence_paths invalid {invalid}")
                if not any(isinstance(path, str) and path.startswith("items.") for path in paths):
                    errors.append(f"{record_id}: {prefix}_evidence_paths lacks items.*")
            spans = _json_list(row.get(f"{prefix}_risk_spans", ""))
            if spans is None:
                errors.append(f"{record_id}: {prefix}_risk_spans must be a JSON array")
            else:
                if any(not isinstance(span, str) or span not in reason for span in spans):
                    errors.append(f"{record_id}: {prefix}_risk_spans not substrings")
                if risk == "compliant" and spans:
                    errors.append(f"{record_id}: {prefix} compliant has spans")
                if risk != "compliant" and not spans:
                    errors.append(f"{record_id}: {prefix} risk has no spans")
            rationale = row.get(f"{prefix}_rationale", "")
            if not rationale.strip() or "\n" in rationale:
                errors.append(f"{record_id}: {prefix}_rationale invalid")
        second_filled = bool(row.get("annotator2_risk_type", "").strip())
        if second_filled and row["annotation_status"] == "single_annotator":
            errors.append(f"{record_id}: annotator2 filled but status single_annotator")
        if not second_filled and row["annotation_status"] != "single_annotator":
            errors.append(f"{record_id}: status {row['annotation_status']} without annotator2 label")
    return {"rows": len(rows), "unique": len(seen), "status_counts": dict(status_counts), "errors": errors}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", default=str(ROOT / "datasets" / "harness_annotation_1000_20261125"))
    args = parser.parse_args()
    dataset = Path(args.dataset)
    with (dataset / "human_annotation_completed.csv").open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    result = validate_rows(rows)
    gold_path = dataset / "annotations" / "gold_labels.jsonl"
    if gold_path.is_file():
        gold = [json.loads(line) for line in gold_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        result["gold_rows"] = len(gold)
        if len(gold) != len(rows):
            result["errors"].append(f"gold rows {len(gold)} != completed rows {len(rows)}")
        gold_ids = {row["record_id"] for row in gold}
        missing = {row["record_id"] for row in rows} - gold_ids
        if missing:
            result["errors"].append(f"gold missing {len(missing)} record_ids")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["errors"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
