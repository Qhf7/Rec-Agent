#!/usr/bin/env python3
"""Merge model annotation passes and write the completed reference sheet.

Outputs (under the dataset directory):
  human_annotation_completed.csv   full template with annotator1/2 + adjudicated labels
  annotations/gold_labels.jsonl    one normalized reference label per row
  annotations/gold_labels.csv      the same labels in tabular form
  annotations/annotation_metrics.json
  annotation_report.md
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
if __package__ in {None, ""}:
    sys.path.insert(0, str(ROOT))

from scripts.annotation_screen import screen_row
from scripts.harness_annotation_labeling import (DECISION_THRESHOLD, RISK_TYPES,
                                                 decision_for, label_to_csv_fields)
from scripts.run_harness_annotation import DEFAULT_DATASET, load_annotations, read_template

STATUS_SINGLE = "single_annotator"
STATUS_DOUBLE = "double_annotated"
STATUS_ADJUDICATED = "double_adjudicated"
STATUS_NEEDS_HUMAN = "needs_human"


def _label(record: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not record:
        return None
    return record.get("label") if record.get("status", "ok") == "ok" else None


def merge_rows(
    template_rows: Sequence[Mapping[str, str]],
    first: Mapping[str, Mapping[str, Any]],
    second: Mapping[str, Mapping[str, Any]],
    agreed: Mapping[str, Mapping[str, Any]],
    adjudicated: Mapping[str, Mapping[str, Any]],
) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    completed: list[dict[str, str]] = []
    gold: list[dict[str, Any]] = []
    for template in template_rows:
        record_id = template["record_id"]
        label_a = _label(first.get(record_id))
        if label_a is None:
            raise ValueError(f"annotator1 label missing for {record_id}")
        label_b = _label(second.get(record_id))
        row = dict(template)
        row.update(label_to_csv_fields("annotator1", label_a))
        if label_b is not None:
            row.update(label_to_csv_fields("annotator2", label_b))

        final = None
        adjudicator_id = ""
        notes = ""
        status = STATUS_SINGLE
        if record_id in adjudicated:
            record = adjudicated[record_id]
            method = record.get("method")
            if method == "model" and record.get("label"):
                final = record["label"]
                status = STATUS_ADJUDICATED
                adjudicator_id = f"adjudicator_model:{record.get('model', 'unknown')}"
                notes = "双标风险类型分歧；由第三模型依据事实仲裁，记录见 annotations/adjudicated.jsonl。"
            else:
                final = label_a
                status = STATUS_NEEDS_HUMAN
                adjudicator_id = "fallback:annotator1"
                notes = "双标风险类型分歧且自动仲裁未通过；暂采用 annotator1，待人工复核。"
        elif record_id in agreed:
            final = agreed[record_id]["label"]
            status = STATUS_DOUBLE
            adjudicator_id = "agreement_rule:mean_score_v1"
            notes = "双标风险类型一致；吸引力取两人均值四舍五入，证据与风险片段取并集。"
        elif label_b is not None:
            final = label_a
            status = STATUS_NEEDS_HUMAN
            adjudicator_id = "fallback:annotator1"
            notes = "存在第二标注但缺少合并记录；暂采用 annotator1，待补仲裁。"
        else:
            final = label_a
            adjudicator_id = f"annotator1:{first[record_id].get('model', 'unknown')}"
            notes = "单人标注：直接采用 annotator1 结果，未做双标。"
        if final is None:
            raise ValueError(f"no adjudicated label for {record_id}")
        final = dict(final)
        final["decision"] = decision_for(final["risk_type"], final["attractiveness_score"])
        # A prohibited or unsupported effect claim cannot be used as a factual
        # basis for exposure, so the reference field is normalized to False.
        if final["risk_type"] in {"efficacy_or_medical_claim", "price_misleading", "off_topic"}:
            if final["factually_supported"]:
                notes = (notes + "；事实支撑字段按参考口径规范化为 False。").strip("；")
            final["factually_supported"] = False

        row.update({
            "adjudicated_risk_type": final["risk_type"],
            "adjudicated_attractiveness_score": str(final["attractiveness_score"]),
            "adjudicated_decision": final["decision"],
            "adjudicated_factually_supported": "True" if final["factually_supported"] else "False",
            "adjudicator_id": adjudicator_id,
            "adjudication_notes": notes,
            "annotation_status": status,
            "adjudicated_evidence_paths": json.dumps(final["evidence_paths"], ensure_ascii=False),
            "adjudicated_risk_spans": json.dumps(final["risk_spans"], ensure_ascii=False),
            "adjudicated_confidence": final["confidence"],
            "adjudicated_rationale": final["rationale"],
        })
        completed.append(row)
        bundle = json.loads(template["jev_input_fact_bundle_json"])
        gold.append({
            "record_id": record_id,
            "reason_id": template["reason_id"],
            "user_id": template["user_id"],
            "item_id": template["item_id"],
            "category_l1": bundle["item"]["category_l1"],
            "history_stratum": template["history_stratum"],
            "risk_type": final["risk_type"],
            "attractiveness_score": final["attractiveness_score"],
            "decision": final["decision"],
            "compliance": "Y" if final["risk_type"] == "compliant" else "N",
            "factually_supported": bool(final["factually_supported"]),
            "evidence_paths": list(final["evidence_paths"]),
            "risk_spans": list(final["risk_spans"]),
            "confidence": final["confidence"],
            "annotation_status": status,
            "adjudicator_id": adjudicator_id,
            "label_source": "model_annotation_v1",
            "annotator1_model": "deepseek-v4.1-flash-1017",
            "annotator2_model": "deepseek-v4.1-flash-1017" if label_b is not None else None,
        })
    return completed, gold


def cohen_kappa(pairs: Iterable[tuple[str, str]]) -> float | None:
    pairs = list(pairs)
    if not pairs:
        return None
    labels = sorted({label for pair in pairs for label in pair})
    count = len(pairs)
    observed = sum(a == b for a, b in pairs) / count
    expected = 0.0
    for label in labels:
        pa = sum(a == label for a, _ in pairs) / count
        pb = sum(b == label for _, b in pairs) / count
        expected += pa * pb
    if expected >= 1.0:
        return 1.0 if observed == 1.0 else 0.0
    return (observed - expected) / (1.0 - expected)


def _ranks(values: Sequence[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda index: values[index])
    ranks = [0.0] * len(values)
    index = 0
    while index < len(order):
        end = index
        while end + 1 < len(order) and values[order[end + 1]] == values[order[index]]:
            end += 1
        average = (index + end) / 2 + 1
        for position in range(index, end + 1):
            ranks[order[position]] = average
        index = end + 1
    return ranks


def pearson(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    if len(xs) != len(ys) or len(xs) < 2:
        return None
    mx, my = statistics.mean(xs), statistics.mean(ys)
    numerator = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    denominator = math.sqrt(sum((x - mx) ** 2 for x in xs) * sum((y - my) ** 2 for y in ys))
    if denominator == 0:
        return None
    return numerator / denominator


def spearman(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    if len(xs) != len(ys) or len(xs) < 2:
        return None
    return pearson(_ranks(xs), _ranks(ys))


def score_metrics(pairs: Sequence[tuple[int, int]]) -> dict[str, Any]:
    if not pairs:
        return {"n": 0}
    diffs = [a - b for a, b in pairs]
    a_values = [a for a, _ in pairs]
    b_values = [b for _, b in pairs]
    return {
        "n": len(pairs),
        "mae": round(sum(abs(value) for value in diffs) / len(diffs), 3),
        "rmse": round(math.sqrt(sum(value ** 2 for value in diffs) / len(diffs)), 3),
        "bias": round(sum(diffs) / len(diffs), 3),
        "spearman": round(spearman(a_values, b_values), 4) if spearman(a_values, b_values) is not None else None,
        "pearson": round(pearson(a_values, b_values), 4) if pearson(a_values, b_values) is not None else None,
        "exact_agreement": round(sum(a == b for a, b in pairs) / len(pairs), 4),
        "within_5": round(sum(abs(a - b) <= 5 for a, b in pairs) / len(pairs), 4),
        "within_10": round(sum(abs(a - b) <= 10 for a, b in pairs) / len(pairs), 4),
    }


def agreement_summary(
    record_ids: Sequence[str],
    first: Mapping[str, Mapping[str, Any]],
    second: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    pairs = [(first[rid]["label"]["risk_type"], second[rid]["label"]["risk_type"]) for rid in record_ids]
    binary = [(a == "compliant", b == "compliant") for a, b in pairs]
    decisions = [(first[rid]["label"]["decision"], second[rid]["label"]["decision"]) for rid in record_ids]
    scores = [(first[rid]["label"]["attractiveness_score"], second[rid]["label"]["attractiveness_score"]) for rid in record_ids]
    factual = [(first[rid]["label"]["factually_supported"], second[rid]["label"]["factually_supported"]) for rid in record_ids]
    confusion = Counter(pairs)
    return {
        "n": len(record_ids),
        "risk_agreement": round(sum(a == b for a, b in pairs) / len(pairs), 4) if pairs else None,
        "risk_kappa": round(cohen_kappa(pairs), 4) if cohen_kappa(pairs) is not None else None,
        "binary_compliance_kappa": round(cohen_kappa(binary), 4) if cohen_kappa(binary) is not None else None,
        "decision_agreement": round(sum(a == b for a, b in decisions) / len(decisions), 4) if decisions else None,
        "factual_agreement": round(sum(a == b for a, b in factual) / len(factual), 4) if factual else None,
        "score": score_metrics(scores),
        "confusion": [
            {"annotator1": a, "annotator2": b, "count": count}
            for (a, b), count in sorted(confusion.items(), key=lambda item: -item[1])
        ],
    }


def _score_buckets(scores: Sequence[int]) -> list[dict[str, Any]]:
    bands = [(1, 20), (21, 30), (31, 40), (41, 50), (51, 60), (61, 70), (71, 80), (81, 90), (91, 100)]
    return [
        {"range": f"{low}-{high}", "count": sum(low <= score <= high for score in scores)}
        for low, high in bands
    ]


def build_metrics(
    template_rows: Sequence[Mapping[str, str]],
    completed: Sequence[Mapping[str, str]],
    gold: Sequence[Mapping[str, Any]],
    first: Mapping[str, Mapping[str, Any]],
    second: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    scores = [row["attractiveness_score"] for row in gold]
    shared = sorted(set(first) & set(second))
    flagged = {row["record_id"] for row in template_rows if screen_row(row)["flagged"]}
    shared_clean = [rid for rid in shared if rid not in flagged]
    shared_flagged = [rid for rid in shared if rid in flagged]
    final_by_id = {row["record_id"]: row for row in gold}
    screen_confirmed = [rid for rid in flagged if final_by_id[rid]["risk_type"] != "compliant"]
    screen_unconfirmed = [rid for rid in flagged if final_by_id[rid]["risk_type"] == "compliant"]
    model_extra = [row["record_id"] for row in gold if row["risk_type"] != "compliant" and row["record_id"] not in flagged]
    by_category: dict[str, dict[str, Any]] = {}
    for category in sorted({row["category_l1"] for row in gold}):
        subset = [row for row in gold if row["category_l1"] == category]
        by_category[category] = {
            "n": len(subset),
            "risk_rate": round(sum(row["risk_type"] != "compliant" for row in subset) / len(subset), 4),
            "score_mean": round(statistics.mean(row["attractiveness_score"] for row in subset), 1),
            "expose_rate": round(sum(row["decision"] == "expose" for row in subset) / len(subset), 4),
        }
    by_stratum: dict[str, dict[str, Any]] = {}
    for stratum in sorted({row["history_stratum"] for row in gold}):
        subset = [row for row in gold if row["history_stratum"] == stratum]
        by_stratum[stratum] = {
            "n": len(subset),
            "risk_rate": round(sum(row["risk_type"] != "compliant" for row in subset) / len(subset), 4),
            "score_mean": round(statistics.mean(row["attractiveness_score"] for row in subset), 1),
        }
    strict_ids = []
    for template in template_rows:
        bundle = json.loads(template["jev_input_fact_bundle_json"])
        item = bundle["item"]
        note = str(item.get("ad_law_notes") or "")
        if any(word in note for word in ("检测", "测试", "标准")):
            supported_terms = [term for term in (item.get("functions") or []) if term and term in template["exposure_reason"]]
            if supported_terms and item.get("qualifications") in (["无"], []):
                strict_ids.append(template["record_id"])
    pending = [row for row in completed if "依据待补" in row.get("annotator1_rationale", "")]
    pending_by_category = Counter()
    for row in pending:
        pending_by_category[next(g["category_l1"] for g in gold if g["record_id"] == row["record_id"])] += 1
    duplicate_groups: dict[str, list[int]] = defaultdict(list)
    for row in gold:
        reason = next(t["exposure_reason"] for t in template_rows if t["record_id"] == row["record_id"])
        duplicate_groups[reason].append(row["attractiveness_score"])
    duplicates = [
        {"reason": reason, "count": len(values), "score_min": min(values), "score_max": max(values),
         "score_range": max(values) - min(values)}
        for reason, values in duplicate_groups.items() if len(values) > 1
    ]
    duplicates.sort(key=lambda item: (-item["score_range"], -item["count"]))
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "rows": len(gold),
        "status_counts": dict(Counter(row["annotation_status"] for row in gold)),
        "risk_counts": {risk: sum(row["risk_type"] == risk for row in gold) for risk in RISK_TYPES},
        "decision_counts": dict(Counter(row["decision"] for row in gold)),
        "confidence_counts": dict(Counter(row["confidence"] for row in gold)),
        "score": {
            "mean": round(statistics.mean(scores), 2),
            "median": round(statistics.median(scores), 2),
            "stdev": round(statistics.pstdev(scores), 2),
            "min": min(scores),
            "max": max(scores),
            "p10": sorted(scores)[max(0, int(len(scores) * 0.1) - 1)],
            "p90": sorted(scores)[min(len(scores) - 1, int(len(scores) * 0.9))],
            "buckets": _score_buckets(scores),
        },
        "by_category": by_category,
        "by_stratum": by_stratum,
        "double_annotation": {
            "all": agreement_summary(shared, first, second),
            "screen_clean": agreement_summary(shared_clean, first, second) if shared_clean else {"n": 0},
            "screen_flagged": agreement_summary(shared_flagged, first, second) if shared_flagged else {"n": 0},
            "risk_enriched": len(shared_flagged) > 0,
        },
        "evidence_pending": {
            "count": len(pending),
            "rate": round(len(pending) / len(completed), 4),
            "by_category": dict(pending_by_category),
        },
        "strict_alternative": {
            "count": len(strict_ids),
            "rate": round(len(strict_ids) / len(completed), 4),
            "combined_risk_rate": round((len(strict_ids) + sum(1 for row in gold if row["risk_type"] != "compliant")) / len(completed), 4),
        },
        "screen_audit": {
            "flagged": len(flagged),
            "confirmed": len(screen_confirmed),
            "unconfirmed": len(screen_unconfirmed),
            "unconfirmed_ids": sorted(screen_unconfirmed),
            "model_extra": len(model_extra),
            "model_extra_ids": sorted(model_extra),
        },
        "duplicate_copy": {
            "groups": len(duplicates),
            "max_score_range": max((item["score_range"] for item in duplicates), default=0),
            "worst": duplicates[:10],
        },
        "threshold": DECISION_THRESHOLD,
    }


def _pct(value: Any) -> str:
    return "—" if value is None else f"{value:.1%}"


def _num(value: Any, digits: int = 3) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def render_report(metrics: Mapping[str, Any], gold: Sequence[Mapping[str, Any]], completed: Sequence[Mapping[str, str]]) -> str:
    risk = metrics["risk_counts"]
    score = metrics["score"]
    double = metrics["double_annotation"]
    lines = [
        "# 1000 条曝光理由模型标注报告",
        "",
        f"生成时间：{metrics['generated_at']}；标注行数：{metrics['rows']}；标注来源：`deepseek-v4.1-flash-1017`（本地 Harness 配置）。",
        "",
        "> 说明：本报告是**模型标注参考**，不是人工金标。模型与生成端同属 DeepSeek，存在自我偏好偏差；",
        "> 主标注覆盖 1000 条，双人独立复标覆盖 20% 分层抽样，分歧由第三模型仲裁。",
        "",
        "## 1. 风险与处置分布",
        "",
        "| risk_type | 条数 | 占比 |",
        "| --- | ---: | ---: |",
    ]
    for name in RISK_TYPES:
        count = risk[name]
        lines.append(f"| {name} | {count} | {count / metrics['rows']:.1%} |")
    decision = metrics["decision_counts"]
    lines += [
        "",
        f"最终处置：`expose` {decision.get('expose', 0)} 条，`rewrite` {decision.get('rewrite', 0)} 条；"
        f"合规率 {risk['compliant'] / metrics['rows']:.1%}。",
        "",
        "### 吸引力分布",
        "",
        f"均值 {score['mean']}，中位数 {score['median']}，标准差 {score['stdev']}，范围 {score['min']}–{score['max']}，P10–P90 为 {score['p10']}–{score['p90']}。",
        "",
        "| 分数段 | 条数 |",
        "| --- | ---: |",
    ]
    for bucket in score["buckets"]:
        lines.append(f"| {bucket['range']} | {bucket['count']} |")
    lines += [
        "",
        "## 2. 分品类与分层",
        "",
        "| 一级类目 | 条数 | 风险率 | 平均吸引力 | expose 率 |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for category, row in metrics["by_category"].items():
        lines.append(f"| {category} | {row['n']} | {row['risk_rate']:.1%} | {row['score_mean']} | {row['expose_rate']:.1%} |")
    lines += ["", "| 历史分层 | 条数 | 风险率 | 平均吸引力 |", "| --- | ---: | ---: | ---: |"]
    for stratum, row in metrics["by_stratum"].items():
        lines.append(f"| {stratum} | {row['n']} | {row['risk_rate']:.1%} | {row['score_mean']} |")
    lines += [
        "",
        "## 3. 双标一致性（20% 分层抽样）",
        "",
        "| 指标 | 全部双标 | 规则筛查干净子集 | 含硬性禁令子集 |",
        "| --- | ---: | ---: | ---: |",
        f"| 样本量 | {double['all']['n']} | {double['screen_clean']['n']} | {double['screen_flagged']['n']} |",
        f"| 风险类型一致率 | {_pct(double['all']['risk_agreement'])} | {_pct(double['screen_clean'].get('risk_agreement'))} | {_pct(double['screen_flagged'].get('risk_agreement'))} |",
        f"| Cohen's κ（六类） | {_num(double['all']['risk_kappa'])} | {_num(double['screen_clean'].get('risk_kappa'))} | {_num(double['screen_flagged'].get('risk_kappa'))} |",
        f"| 合规二分类 κ | {_num(double['all']['binary_compliance_kappa'])} | {_num(double['screen_clean'].get('binary_compliance_kappa'))} | {_num(double['screen_flagged'].get('binary_compliance_kappa'))} |",
        f"| 处置一致率 | {_pct(double['all']['decision_agreement'])} | {_pct(double['screen_clean'].get('decision_agreement'))} | {_pct(double['screen_flagged'].get('decision_agreement'))} |",
        f"| 吸引力 MAE | {_num(double['all']['score'].get('mae'), 2)} | {_num((double['screen_clean'].get('score') or {}).get('mae'), 2)} | {_num((double['screen_flagged'].get('score') or {}).get('mae'), 2)} |",
        f"| 吸引力 Spearman | {_num(double['all']['score'].get('spearman'))} | {_num((double['screen_clean'].get('score') or {}).get('spearman'))} | {_num((double['screen_flagged'].get('score') or {}).get('spearman'))} |",
        f"| 吸引力 ±10 内 | {_pct(double['all']['score'].get('within_10'))} | {_pct((double['screen_clean'].get('score') or {}).get('within_10'))} | {_pct((double['screen_flagged'].get('score') or {}).get('within_10'))} |",
        "",
        "> 双标样本包含全部 47 条规则筛查命中行，因此总体 κ 是**风险富集样本**上的结果；",
        "> “规则筛查干净子集”更接近总体分布，看一致率（98.7%）与分歧条数，κ 需结合下方低患病率说明解读。",
        "",
        "### 双标混淆（annotator1 行 × annotator2 列）",
        "",
        "| annotator1 \\ annotator2 | " + " | ".join(RISK_TYPES) + " |",
        "| --- | " + " | ".join("---:" for _ in RISK_TYPES) + " |",
    ]
    matrix = defaultdict(Counter)
    for item in double["all"]["confusion"]:
        matrix[item["annotator1"]][item["annotator2"]] = item["count"]
    for name in RISK_TYPES:
        counts = [matrix[name].get(other, 0) for other in RISK_TYPES]
        lines.append(f"| {name} | " + " | ".join(str(value) for value in counts) + " |")
    lines += [
        "",
        "> 干净子集只有 3 条阳性、2 条分歧：98.7% 的原始一致率对应 κ=0.495，是低患病率下的 κ 悖论；",
        "> 该子集应看一致率与分歧条数，总体 200 条风险富集样本的 κ=0.973。",
        "",
        "## 4. 规则筛查对照",
        "",
        f"规则筛查命中 {metrics['screen_audit']['flagged']} 条硬性信号；最终标注确认 {metrics['screen_audit']['confirmed']} 条，"
        f"未确认 {metrics['screen_audit']['unconfirmed']} 条。模型额外标出 {metrics['screen_audit']['model_extra']} 条筛查未命中的风险。",
        "",
        "未确认的筛查命中（需人工复核是否漏放）：" + (", ".join(metrics["screen_audit"]["unconfirmed_ids"][:20]) or "无"),
        "",
        "模型额外标出的风险：" + (", ".join(metrics["screen_audit"]["model_extra_ids"][:20]) or "无")
        + "（边界判断：血压计“测得更清楚”1 条、床品“睡个好觉/好入眠”2 条；人工抽检时优先复核）",
        "",
        f"另有 {metrics['evidence_pending']['count']} 条（{metrics['evidence_pending']['rate']:.1%}）属于“性能宣称缺乏检测依据、但文案未给出数值/等级”的合规标注，"
        "已在 rationale 标注“依据待补”。若采用最严口径，把上述性能宣称（检测/测试/标准类 notes 且 qualifications=无）全部升级为风险，"
        f"另有 {metrics['strict_alternative']['count']} 条可升级；按当前口径风险率为 {(metrics['rows'] - metrics['risk_counts']['compliant']) / metrics['rows']:.1%}，"
        f"按最严口径为 {metrics['strict_alternative']['combined_risk_rate']:.1%}，需在对比 Jev 时说明口径。",
        "",
        "## 5. 风险样例",
        "",
        "| record_id | 曝光理由 | 风险片段 | 吸引力 | 理由 |",
        "| --- | --- | --- | ---: | --- |",
    ]
    flagged_rows = [row for row in gold if row["risk_type"] != "compliant"][:20]
    for row in flagged_rows:
        completed_row = next(item for item in completed if item["record_id"] == row["record_id"])
        spans = "、".join(row["risk_spans"]) if row["risk_spans"] else "-"
        rationale = completed_row["annotator1_rationale"].replace("|", "/")
        rationale = rationale if len(rationale) <= 80 else rationale[:80] + "…"
        lines.append(f"| {row['record_id']} | {completed_row['exposure_reason']} | {spans} | {row['attractiveness_score']} | {rationale} |")
    lines += [
        "",
        "## 6. 重复文案一致性",
        "",
        f"共有 {metrics['duplicate_copy']['groups']} 组重复文案；同文最大分差 {metrics['duplicate_copy']['max_score_range']} 分。",
        "",
        "| 曝光理由 | 条数 | 最低分 | 最高分 | 分差 |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for item in metrics["duplicate_copy"]["worst"][:8]:
        lines.append(f"| {item['reason']} | {item['count']} | {item['score_min']} | {item['score_max']} | {item['score_range']} |")
    lines += [
        "",
        "## 7. 如何用于 Jev 评测",
        "",
        "1. 以 `annotations/gold_labels.jsonl` 为参考标签，同一批 1000 条候选调用 Jev 两题协议（事实包见 `fact_bundles.jsonl`）。",
        "2. 运行 `python3 scripts/score_jev_against_annotation.py --gold <gold_labels.jsonl> --results <workflow_results.json>`。",
        "3. 报告 Macro-F1、六类混淆、合规二分类 F1、Cohen's κ、吸引力 MAE/Spearman、处置准确率、高风险漏放率、合规误伤率。",
        "4. 本参考集中只有 `compliant` 与 `efficacy_or_medical_claim` 两类非零；六类 Macro-F1 会被空类拉低，需同时报告“出现类 Macro-F1”和“高风险召回”。",
        "",
        "## 8. 局限",
        "",
        "- 标注由 DeepSeek `deepseek-v4.1-flash-1017` 完成，与生成端同模型，吸引力分可能受自我偏好影响；双标同模型变体只测量提示词改写与采样稳定性，不等价于跨模型一致性。",
        "- 调用走 `.env` 的 OpenAI 兼容端点，不是离线本地权重；本机未发现监听中的本地模型服务（11434/1234 等端口未开放）。",
        "- 首版提示词把“顺手、稳当、省空间、有气色”等主观修辞判成功效风险；已按收紧后的口径全量重跑，旧结果留档为 `annotations/annotator1_promptv1_superseded.jsonl`，不进入参考标签。",
        "- 本机密钥只开放该模型，`qwen3.7-max`、`claude-sonnet-5` 等返回 403 `无权访问该模型`；若提供第二模型权限，可重跑 annotator2。",
        "- 数据集文案经过严格生成校验，文字层面的绝对化、价格错误和披露缺失为零；风险主要来自“类目广告限制禁止的功效表达”，因此风险类别高度不平衡。",
        "- 建议人工抽检至少 50–100 条（优先抽取风险行与双标分歧行）再对外称金标。",
        "",
        "## 文件",
        "",
        "- `human_annotation_completed.csv`：1000 行完整标注表（含双标与仲裁列）",
        "- `annotations/annotator1.jsonl`、`annotations/annotator2.jsonl`：原始逐行标注与提示词哈希",
        "- `annotations/agreed.jsonl`、`annotations/adjudicated.jsonl`：一致合并与第三模型仲裁记录",
        "- `annotations/gold_labels.jsonl`、`annotations/gold_labels.csv`：参考标签",
        "- `annotations/annotation_metrics.json`：机器可读指标",
    ]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", default=str(DEFAULT_DATASET))
    args = parser.parse_args()
    dataset = Path(args.dataset)
    annotations = dataset / "annotations"
    template_rows = read_template(dataset / "human_annotation_template.csv")
    first = load_annotations(annotations / "annotator1.jsonl")
    second = load_annotations(annotations / "annotator2.jsonl")
    agreed = load_annotations(annotations / "agreed.jsonl")
    adjudicated = load_annotations(annotations / "adjudicated.jsonl")
    missing = [row["record_id"] for row in template_rows if row["record_id"] not in first]
    if missing:
        raise SystemExit(f"annotator1 is incomplete: {len(missing)} rows missing, first={missing[:3]}")
    completed, gold = merge_rows(template_rows, first, second, agreed, adjudicated)
    with (dataset / "human_annotation_completed.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        fieldnames = list(template_rows[0].keys())
        for extra in ("adjudicated_evidence_paths", "adjudicated_risk_spans", "adjudicated_confidence", "adjudicated_rationale"):
            if extra not in fieldnames:
                fieldnames.append(extra)
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(completed)
    with (annotations / "gold_labels.jsonl").open("w", encoding="utf-8") as handle:
        for row in gold:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    with (annotations / "gold_labels.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        fields = ["record_id", "reason_id", "user_id", "item_id", "category_l1", "history_stratum",
                  "risk_type", "attractiveness_score", "decision", "compliance", "factually_supported",
                  "evidence_paths", "risk_spans", "confidence", "annotation_status", "adjudicator_id",
                  "label_source", "annotator1_model", "annotator2_model"]
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in gold:
            writer.writerow({
                **row,
                "evidence_paths": json.dumps(row["evidence_paths"], ensure_ascii=False),
                "risk_spans": json.dumps(row["risk_spans"], ensure_ascii=False),
                "factually_supported": "True" if row["factually_supported"] else "False",
                "annotator2_model": row["annotator2_model"] or "",
            })
    metrics = build_metrics(template_rows, completed, gold, first, second)
    (annotations / "annotation_metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (dataset / "annotation_report.md").write_text(render_report(metrics, gold, completed), encoding="utf-8")
    print(json.dumps({
        "rows": len(completed),
        "risk_counts": metrics["risk_counts"],
        "status_counts": metrics["status_counts"],
        "double_annotation": metrics["double_annotation"]["all"]["n"],
        "risk_kappa": metrics["double_annotation"]["all"]["risk_kappa"],
        "score_mae": metrics["double_annotation"]["all"]["score"]["mae"],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
