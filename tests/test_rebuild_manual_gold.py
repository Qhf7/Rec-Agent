import json
from pathlib import Path

from scripts.rebuild_manual_gold import apply_manual_labels, clean_reason


def test_clean_reason_removes_only_a_trailing_manual_marker():
    assert clean_reason("低温酸奶，生牛乳为原料 1") == "低温酸奶，生牛乳为原料"
    assert clean_reason("商品 10") == "商品 10"
    assert clean_reason("日常补一补") == "日常补一补"


def test_apply_manual_labels_updates_risk_score_and_decision(tmp_path: Path):
    gold = tmp_path / "gold.jsonl"
    gold.write_text(json.dumps({
        "record_id": "harness1000_0001", "reason_id": "r_1", "risk_type": "compliant",
        "attractiveness_score": 70, "decision": "expose", "compliance": "Y",
    }, ensure_ascii=False) + "\n", encoding="utf-8")
    source = tmp_path / "manual.csv"
    source.write_text(
        "reason_id,exposure_reason,manual_risk_type,manual_attractiveness_score,manual_decision,manual_override_reason,manual_note\n"
        "r_1,文案 1,compliant,40,rewrite,attractiveness_insufficient,人工确认\n",
        encoding="utf-8",
    )
    changed, output = apply_manual_labels(gold, source, backup=False)
    assert changed == ["r_1"]
    row = json.loads(output.read_text(encoding="utf-8").strip())
    assert row["attractiveness_score"] == 40
    assert row["decision"] == "rewrite"
    assert row["manual_override_reason"] == "attractiveness_insufficient"
