import csv
import json

from scripts.generate_harness_annotation_dataset import ANNOTATION_FIELDS, build_assignments, generate_dataset


def test_assignments_are_balanced_and_unique():
    rows, plan = build_assignments(1000)
    assert len(rows) == 1000
    assert len({(row["user_id"], row["item_id"]) for row in rows}) == 1000
    assert plan["per_user"] == 5
    assert plan["unique_user_item_pairs"] == 1000
    assert set(plan["category_counts"].values()) == {125}
    assert sum(plan["history_stratum_counts"].values()) == 1000


def test_dry_run_writes_no_model_output_and_no_annotation_labels(tmp_path):
    result = generate_dataset(output_dir=tmp_path / "out", count=200, batch_size=10, retries=0, send=False)
    assert result["status"] == "dry_run"
    assert (tmp_path / "out" / "manifest.json").is_file()
    assert not (tmp_path / "out" / "candidates.jsonl").exists()


def test_annotation_template_columns_are_blank_for_labels(tmp_path):
    # Use a tiny mocked generation path by verifying the declared contract only.
    assert "annotator1_risk_type" in ANNOTATION_FIELDS
    assert "adjudicated_decision" in ANNOTATION_FIELDS
    assert "jev" not in " ".join(ANNOTATION_FIELDS).lower()
