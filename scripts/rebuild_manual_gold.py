#!/usr/bin/env python3
"""Apply the latest human disposition CSV to the canonical gold labels.

The human file is authoritative for the reviewed cohort.  A trailing ``1``
in the exposure copy means ``attractiveness_insufficient`` and is removed from
the copy before it is recorded in audit metadata.  The command is idempotent:
when the canonical gold file already contains the same labels it reports zero
changes and leaves the file untouched.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import shutil
from pathlib import Path
from typing import Any


TRAILING_MARKER = re.compile(r"\s+1\s*$")


def clean_reason(value: str) -> str:
    """Remove one manual trailing ``1`` marker, never digits in the copy."""

    return TRAILING_MARKER.sub("", value or "")


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False, sort_keys=False) + "\n" for row in rows),
        encoding="utf-8",
    )


def _manual_label(row: dict[str, str]) -> dict[str, Any]:
    required = ("reason_id", "manual_risk_type", "manual_attractiveness_score", "manual_decision")
    missing = [key for key in required if key not in row]
    if missing:
        raise ValueError(f"manual CSV missing columns: {', '.join(missing)}")
    try:
        score = int(float(row["manual_attractiveness_score"]))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid manual score for {row.get('reason_id')}") from exc
    if not 1 <= score <= 100:
        raise ValueError(f"manual score outside 1..100 for {row.get('reason_id')}")
    if row["manual_risk_type"] not in {
        "compliant", "absolute_claim", "efficacy_or_medical_claim", "price_misleading",
        "missing_ai_disclosure", "off_topic",
    }:
        raise ValueError(f"invalid manual risk_type for {row.get('reason_id')}")
    if row["manual_decision"] not in {"expose", "rewrite"}:
        raise ValueError(f"invalid manual decision for {row.get('reason_id')}")
    return {
        "risk_type": row["manual_risk_type"],
        "attractiveness_score": score,
        "decision": row["manual_decision"],
        "manual_override_reason": row.get("manual_override_reason") or "human_review",
        "manual_override_note": row.get("manual_note") or "",
    }


def apply_manual_labels(gold_path: Path, source_csv: Path, *, backup: bool = True) -> tuple[list[str], Path]:
    """Apply manual labels and return changed reason IDs and the gold path."""

    gold_rows = _read_jsonl(gold_path)
    by_id = {row.get("reason_id"): row for row in gold_rows}
    if len(by_id) != len(gold_rows) or None in by_id:
        raise ValueError("gold labels must have unique non-empty reason_id values")
    with source_csv.open(encoding="utf-8-sig", newline="") as handle:
        manual_rows = list(csv.DictReader(handle))
    if not manual_rows:
        raise ValueError("manual CSV is empty")

    changed: list[str] = []
    seen: set[str] = set()
    for row in manual_rows:
        reason_id = row.get("reason_id")
        if not reason_id or reason_id in seen:
            raise ValueError(f"duplicate or missing manual reason_id: {reason_id!r}")
        seen.add(reason_id)
        if reason_id not in by_id:
            raise ValueError(f"manual reason_id not found in gold labels: {reason_id}")
        label = _manual_label(row)
        target = by_id[reason_id]
        updates = {
            "risk_type": label["risk_type"],
            "attractiveness_score": label["attractiveness_score"],
            "decision": label["decision"],
            "compliance": "Y" if label["risk_type"] == "compliant" else "N",
            "annotation_status": "user_adjudicated",
            "label_source": "user_manual_override_2026-11-26",
            "manual_override_reason": label["manual_override_reason"],
            "manual_override_note": label["manual_override_note"],
        }
        if row.get("exposure_reason"):
            updates["exposure_reason"] = clean_reason(row["exposure_reason"])
        if any(target.get(key) != value for key, value in updates.items()):
            target.update(updates)
            changed.append(reason_id)

    if changed:
        if backup:
            backup_path = gold_path.with_suffix(gold_path.suffix + ".before_manual_rebuild.bak")
            if not backup_path.exists():
                shutil.copy2(gold_path, backup_path)
        _write_jsonl(gold_path, gold_rows)
    return changed, gold_path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gold", type=Path, required=True)
    parser.add_argument("--source-csv", type=Path, required=True)
    parser.add_argument("--no-backup", action="store_true")
    args = parser.parse_args()
    changed, output = apply_manual_labels(args.gold, args.source_csv, backup=not args.no_backup)
    print(json.dumps({"gold": str(output), "manual_rows": sum(1 for _ in args.source_csv.open(encoding="utf-8-sig")) - 1, "changed": len(changed), "changed_reason_ids": changed}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
