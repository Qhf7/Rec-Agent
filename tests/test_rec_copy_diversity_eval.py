"""Unit tests for generation-side diversity, exploration, and user-relevance eval."""
from __future__ import annotations

from pathlib import Path

from rec_copy_diversity_eval import (
    ANGLE_KEYS,
    classify_expression_angles,
    evaluate_cohort_diversity_and_relevance,
    evaluate_user_item_relevance,
    normalize_copy_tokens,
)
from scripts.run_generation_diversity_relevance_eval import run_evaluation


def test_normalize_copy_tokens_and_expression_angles() -> None:
    tokens = normalize_copy_tokens("通勤戴上它，降噪又轻便！")
    assert tokens == ["通", "勤", "戴", "上", "它", "降", "噪", "又", "轻", "便"]

    diverse = classify_expression_angles(
        "租房党桌面收纳，PP材质防尘不占地？",
        evidence_fields=["items.material", "items.functions", "items.suit_audience"],
    )
    assert "scene_anchor" in diverse["angles"]
    assert "audience_callout" in diverse["angles"]
    assert "spec_or_material" in diverse["angles"]
    assert "function_or_benefit" in diverse["angles"]
    assert "dialogue_or_question" in diverse["angles"]
    assert diverse["is_multi_angle"] is True
    assert diverse["cliche_template_hit"] is False

    cliche = classify_expression_angles("70L透明的收纳盒，支持折叠、防尘")
    assert cliche["cliche_template_hit"] is True


def test_relevance_exploration_and_baseline_novelty() -> None:
    users = {
        "u1": {
            "user_id": "u1",
            "preferred_categories": ["家居日用"],
            "tags": ["租房", "通勤"],
            "life_stage": "单身职场",
            "recent_cart_item_ids": ["i2"],
            "recent_order_item_ids": [],
            "last_search_terms": ["快充"],
        }
    }
    items = {
        "i1": {
            "item_id": "i1",
            "title": "极简折叠收纳盒",
            "category_l1": "家居日用",
            "category_l2": "收纳整理",
            "category_l3": "收纳盒",
            "functions": ["折叠", "防尘"],
            "material": "PP",
            "suit_audience": "租房人群",
            "suit_season": "全季",
            "stock": 50,
        },
        "i2": {
            "item_id": "i2",
            "title": "自带线快充便携充电宝",
            "category_l1": "3C数码",
            "category_l2": "充电配件",
            "category_l3": "充电宝",
            "functions": ["快充", "便携"],
            "material": "ABS",
            "suit_audience": "通勤人群",
            "suit_season": "全季",
            "stock": 80,
        },
    }
    rel_home = evaluate_user_item_relevance(
        {"user_id": "u1", "item_id": "i1", "exposure_reason": "租房可折叠防尘收纳", "evidence_fields": ["items.functions", "users.tags"]},
        users=users,
        items=items,
        positive_feedback_index={},
    )
    assert rel_home["category_pref_match"] is True
    assert rel_home["scene_tag_match"] is True
    assert rel_home["is_cross_category_exploration"] is False
    assert rel_home["user_relevance_score"] == 80.0

    rel_cross = evaluate_user_item_relevance(
        {"user_id": "u1", "item_id": "i2", "exposure_reason": "通勤自带线快充不焦虑", "evidence_fields": ["items.functions", "users.tags"]},
        users=users,
        items=items,
        positive_feedback_index={},
    )
    assert rel_cross["category_pref_match"] is False
    assert rel_cross["scene_tag_match"] is True
    assert rel_cross["feedback_signal_match"] is True
    assert rel_cross["is_cross_category_exploration"] is True
    assert rel_cross["compatible_exploration"] is True
    assert rel_cross["user_relevance_score"] == 50.0

    summary = evaluate_cohort_diversity_and_relevance(
        [
            {"task_id": "t1", "user_id": "u1", "item_id": "i1", "exposure_reason": "租房可折叠防尘收纳", "evidence_fields": ["items.functions", "users.tags"]},
            {"task_id": "t1", "user_id": "u1", "item_id": "i2", "exposure_reason": "通勤自带线快充不焦虑", "evidence_fields": ["items.functions", "users.tags"]},
        ],
        cohort_name="unit_cohort",
        users=users,
        items=items,
        baseline_pairs={("u1", "i1")},
        positive_feedback_index={},
    )
    assert summary["rec_count"] == 2
    assert summary["content_diversity"]["unique_reason_ratio"] == 1.0
    assert summary["expression_angles"]["total_angle_types"] == len(ANGLE_KEYS)
    assert summary["exploration"]["intra_list_category_diversity"] == 1.0
    assert summary["exploration"]["cross_category_exploration_rate"] == 0.5
    assert summary["exploration"]["compatible_exploration_among_cross_rate"] == 1.0
    assert summary["exploration"]["novelty_vs_baseline_rate"] == 0.5
    assert summary["personalization"]["mean_user_relevance_score"] == 65.0


def test_run_evaluation_canonical_smoke(tmp_path: Path) -> None:
    summary = run_evaluation(output_dir=tmp_path, include_local_runs=False, export_docs=False)
    names = [c["cohort"] for c in summary["cohorts"]]
    assert "rule_template_baseline_200" in names
    assert "corpus_reference_300" in names
    assert (tmp_path / "summary.json").is_file()
    assert (tmp_path / "cohort_metrics.csv").is_file()
    assert (tmp_path / "report.md").is_file()
