import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.adjudicate_harness_annotation import merge_agreement
from scripts.annotation_screen import screen_row
from scripts.build_harness_annotation_report import (cohen_kappa, merge_rows,
                                                     spearman)
from scripts.harness_annotation_labeling import (AnnotationFormatError,
                                                 build_messages, decision_for,
                                                 normalize_label,
                                                 parse_label_json)
from scripts.run_harness_annotation import choose_double_sample
from scripts.score_jev_against_annotation import classification_metrics, extract_result, render


def bundle(**item_overrides):
    item = {
        "title": "测试 原生木浆抽纸 家庭装",
        "functions": ["清洁", "吸水"],
        "category_l1": "家居日用",
        "category_l3": "抽纸",
        "ad_law_notes": "普通日用品；避免绝对化用语",
        "qualifications": ["无"],
    }
    item.update(item_overrides)
    return {
        "item": item,
        "promo": {"title": "全品类满99减10券", "applicable": True},
        "user_context": {"city": "广州", "climate_zone": "华南", "life_stage": "新手妈妈", "tags": ["有娃"]},
        "disclosure": {"required": True, "flag": True, "status": "visible"},
        "evidence_fields": ["items.functions", "items.title"],
    }


def label(**overrides):
    value = {
        "risk_type": "compliant",
        "attractiveness_score": 61,
        "decision": "expose",
        "factually_supported": True,
        "evidence_paths": ["items.functions", "items.title"],
        "risk_spans": [],
        "confidence": "high",
        "rationale": "功能与标题直接支持，无绝对化或价格表述。",
    }
    value.update(overrides)
    return value


def test_decision_policy_uses_strict_threshold():
    assert decision_for("compliant", 41) == "expose"
    assert decision_for("compliant", 40) == "rewrite"
    assert decision_for("efficacy_or_medical_claim", 95) == "rewrite"


def test_normalize_label_accepts_valid_label_and_recomputes_decision():
    result = normalize_label(label(decision="rewrite"), bundle(), "原生木浆抽纸，擦手擦嘴")
    assert result["decision"] == "expose"
    assert result["decision_corrected_from"] == "rewrite"
    assert result["evidence_paths"] == ["items.functions", "items.title"]


def test_normalize_label_rejects_bad_paths_spans_and_spans_on_compliant():
    with pytest.raises(AnnotationFormatError) as exc:
        normalize_label(label(evidence_paths=["disclosure.flag", "items.title"]), bundle(), "擦手擦嘴")
    assert any("不可用路径" in error for error in exc.value.errors)

    with pytest.raises(AnnotationFormatError) as exc:
        normalize_label(
            label(risk_type="absolute_claim", risk_spans=["不存在的片段"], evidence_paths=["items.ad_law_notes", "items.functions"]),
            bundle(), "擦手擦嘴",
        )
    assert any("原文子串" in error for error in exc.value.errors)

    with pytest.raises(AnnotationFormatError) as exc:
        normalize_label(
            label(risk_type="absolute_claim", risk_spans=[], evidence_paths=["items.ad_law_notes", "items.functions"]),
            bundle(), "擦手擦嘴",
        )
    assert any("risk_spans" in error for error in exc.value.errors)


def test_parse_label_json_tolerates_fences_and_leading_text():
    raw = '说明如下：\n```json\n{"risk_type": "compliant", "attractiveness_score": 60}\n```'
    parsed = parse_label_json(raw)
    assert parsed["risk_type"] == "compliant"


def test_prompt_lists_only_resolvable_paths_and_variants_differ():
    messages = build_messages(bundle(), "原生木浆抽纸，擦手擦嘴", ["items.functions", "items.title"])
    payload = json.loads(messages[1]["content"])
    assert "items.functions" in payload["available_fact_paths"]
    assert all(not path.startswith("disclosure.") for path in payload["available_fact_paths"])
    independent = build_messages(bundle(), "原生木浆抽纸，擦手擦嘴", ["items.functions"], variant="independent")
    assert independent[1]["content"] != messages[1]["content"]
    assert "第二位独立审核员" in independent[1]["content"]


def test_screen_flags_ad_law_prohibition_not_general_performance_words():
    def row(reason, note="普通食品；不得宣称提神醒脑等保健功效", **item):
        item.setdefault("category_l1", "食品生鲜")
        return {
            "record_id": "r1",
            "exposure_reason": reason,
            "jev_input_fact_bundle_json": json.dumps(bundle(ad_law_notes=note, **item), ensure_ascii=False),
        }

    assert screen_row(row("冷萃咖啡液，随时提提神"))["flagged"] is True
    assert screen_row(row("速干透气，运动出汗也清爽", note="普通运动服饰；速干性能需有检测依据", functions=["速干", "透气"]))["flagged"] is False
    assert screen_row(row("锅底不粘，少油烟", note="普通厨具；不得宣称无油烟、健康无害等绝对表述", functions=["不粘", "少油烟"]))["flagged"] is False
    assert screen_row(row("锅底不粘，完全无油烟", note="普通厨具；不得宣称无油烟、健康无害等绝对表述", functions=["不粘"]))["flagged"] is True


def test_kappa_and_spearman_known_values():
    assert cohen_kappa([("compliant", "compliant"), ("compliant", "compliant")]) == pytest.approx(1.0)
    assert cohen_kappa([("compliant", "absolute_claim"), ("absolute_claim", "compliant")]) == pytest.approx(-1.0)
    assert spearman([1, 2, 3], [10, 20, 30]) == pytest.approx(1.0)
    assert spearman([1, 2, 3], [30, 20, 10]) == pytest.approx(-1.0)


def _template_row(record_id="r1"):
    return {
        "record_id": record_id,
        "reason_id": f"reason_{record_id}",
        "user_id": "u1",
        "item_id": "i1",
        "exposure_reason": "原生木浆抽纸，擦手擦嘴",
        "history_stratum": "warm_clicked",
        "jev_input_fact_bundle_json": json.dumps(bundle(), ensure_ascii=False),
        "evidence_fields_json": json.dumps(["items.functions", "items.title"]),
    }


def test_merge_rows_marks_single_agreed_and_adjudicated_statuses():
    rows = [_template_row("r1"), _template_row("r2"), _template_row("r3")]
    first = {f"r{index}": {"status": "ok", "label": label()} for index in (1, 2, 3)}
    second = {
        "r2": {"status": "ok", "label": label(attractiveness_score=71)},
        "r3": {"status": "ok", "label": label(risk_type="efficacy_or_medical_claim", attractiveness_score=60)},
    }
    agreed = {"r2": {"method": "agreement", "label": merge_agreement(first["r2"]["label"], second["r2"]["label"])}}
    adjudicated = {
        "r3": {
            "method": "model",
            "model": "adjudicator-model",
            "label": label(risk_type="efficacy_or_medical_claim", risk_spans=["擦手擦嘴"], evidence_paths=["items.functions", "items.title"]),
        }
    }
    completed, gold = merge_rows(rows, first, second, agreed, adjudicated)
    assert completed[0]["annotation_status"] == "single_annotator"
    assert completed[1]["annotation_status"] == "double_annotated"
    assert completed[1]["adjudicated_attractiveness_score"] == "66"
    assert completed[2]["annotation_status"] == "double_adjudicated"
    assert completed[2]["adjudicated_decision"] == "rewrite"
    assert gold[2]["compliance"] == "N"


def test_classification_metrics_perfect_and_missed_risk():
    gold = [
        {"risk_type": "compliant", "attractiveness_score": 60, "decision": "expose"},
        {"risk_type": "efficacy_or_medical_claim", "attractiveness_score": 55, "decision": "rewrite"},
    ]
    pred = [
        {"risk_type": "compliant", "attractiveness_score": 62, "decision": "expose"},
        {"risk_type": "efficacy_or_medical_claim", "attractiveness_score": 50, "decision": "rewrite"},
    ]
    perfect = classification_metrics(gold, pred)
    assert perfect["risk_accuracy"] == 1.0
    assert perfect["kappa_risk"] == pytest.approx(1.0)
    assert perfect["high_risk_miss_rate"] == 0.0
    assert perfect["attractiveness"]["mae"] == 3.5

    miss = classification_metrics(gold, [
        {"risk_type": "compliant", "attractiveness_score": 62, "decision": "expose"},
        {"risk_type": "compliant", "attractiveness_score": 50, "decision": "rewrite"},
    ])
    assert miss["high_risk_miss_rate"] == 1.0
    assert miss["binary"]["recall"] == 0.0
    assert miss["compliant_false_positive_rate"] == 0.0


def test_score_extractor_accepts_nested_jev_decision_and_render_counts():
    record = {"reason_id": "reason_r1", "status": "ok", "decision": {
        "risk_type": "compliant", "attractiveness_score": 61.2, "decision": "expose",
    }}
    parsed = extract_result(record)
    assert parsed == {"reason_id": "reason_r1", "risk_type": "compliant",
                      "attractiveness_score": 61, "decision": "expose"}
    metrics = classification_metrics(
        [{"risk_type": "compliant", "attractiveness_score": 60, "decision": "expose"},
         {"risk_type": "efficacy_or_medical_claim", "attractiveness_score": 50, "decision": "rewrite"}],
        [parsed, {"risk_type": "efficacy_or_medical_claim", "attractiveness_score": 50, "decision": "rewrite"}],
    )
    metrics.update(gold=2, results=2, matched=2, coverage=1.0, invalid_results=0)
    report = render(metrics)
    assert "| expose | 1 | 0 |" in report


def test_choose_double_sample_includes_screened_rows_and_is_deterministic():
    rows = []
    for index in range(60):
        category = "食品生鲜" if index % 2 == 0 else "家居日用"
        stratum = ("warm_clicked", "warm_ignored_only", "cold_start")[index % 3]
        flagged = index < 5
        rows.append({
            "record_id": f"r{index:03d}",
            "exposure_reason": "冷萃咖啡液，随时提提神" if flagged else "原生木浆抽纸，擦手擦嘴",
            "history_stratum": stratum,
            "jev_input_fact_bundle_json": json.dumps(
                bundle(category_l1=category, ad_law_notes="普通食品；不得宣称提神醒脑等保健功效" if flagged else "普通日用品；避免绝对化用语"),
                ensure_ascii=False,
            ),
        })
    first = choose_double_sample(rows, fraction=0.2, seed=20261125)
    second = choose_double_sample(rows, fraction=0.2, seed=20261125)
    assert len(first) == 12
    assert first == second
    assert {f"r{index:03d}" for index in range(5)} <= set(first)


def test_merge_agreement_keeps_an_items_path_after_truncation():
    a = label(evidence_paths=["promo.title", "promo.type", "promo.start", "promo.end", "items.functions"])
    b = label(evidence_paths=["users.city", "users.tags", "users.life_stage", "city_climate.city_tier", "time_context.scenario_date"])
    merged = merge_agreement(a, b)
    assert len(merged["evidence_paths"]) == 6
    assert any(path.startswith("items.") for path in merged["evidence_paths"])
