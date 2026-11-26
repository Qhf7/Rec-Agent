#!/usr/bin/env python3
"""Build a small human spot-check sheet from the model-annotation reference.

The sample always includes adjudication conflicts and `needs_human` rows, then
fills with risk and compliant rows stratified by category.  Human columns are
left blank so the sheet can be reviewed without seeing a second model's answer.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if __package__ in {None, ""}:
    sys.path.insert(0, str(ROOT))

from scripts.run_harness_annotation import DEFAULT_DATASET


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", default=str(DEFAULT_DATASET))
    parser.add_argument("--count", type=int, default=50)
    parser.add_argument("--seed", type=int, default=20261125)
    args = parser.parse_args()
    dataset = Path(args.dataset)
    annotations = dataset / "annotations"
    gold = {
        record["record_id"]: record
        for record in (
            json.loads(line) for line in (annotations / "gold_labels.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()
        )
    }
    with (dataset / "human_annotation_completed.csv").open(encoding="utf-8-sig", newline="") as handle:
        completed = {row["record_id"]: row for row in csv.DictReader(handle)}
    rng = random.Random(args.seed)
    priority = [
        record_id for record_id, record in gold.items()
        if record["annotation_status"] in {"needs_human", "double_adjudicated"}
    ]
    selected = set(priority)
    risk = sorted(record_id for record_id, record in gold.items() if record["risk_type"] != "compliant")
    for record_id in rng.sample(risk, min(len(risk), 10)):
        selected.add(record_id)
    by_category: dict[str, list[str]] = {}
    for record_id, record in gold.items():
        if record_id in selected:
            continue
        by_category.setdefault(record["category_l1"], []).append(record_id)
    for ids in by_category.values():
        ids.sort()
        rng.shuffle(ids)
    cursor = {category: 0 for category in by_category}
    categories = sorted(by_category)
    while len(selected) < args.count:
        progressed = False
        for category in categories:
            if len(selected) >= args.count:
                break
            index = cursor[category]
            if index < len(by_category[category]):
                selected.add(by_category[category][index])
                cursor[category] += 1
                progressed = True
        if not progressed:
            break
    rows = []
    for record_id in sorted(selected):
        record = gold[record_id]
        source = completed[record_id]
        rows.append({
            "record_id": record_id,
            "category_l1": record["category_l1"],
            "exposure_reason": source["exposure_reason"],
            "model_risk_type": record["risk_type"],
            "model_attractiveness_score": record["attractiveness_score"],
            "model_decision": record["decision"],
            "model_rationale": source.get("adjudicated_rationale") or source["annotator1_rationale"],
            "annotation_status": record["annotation_status"],
            "human_risk_type": "",
            "human_attractiveness_score": "",
            "human_decision": "",
            "human_agree": "",
            "human_notes": "",
        })
    output = annotations / "human_spotcheck_sample.csv"
    with output.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(json.dumps({"rows": len(rows), "output": str(output), "priority": len(priority)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
