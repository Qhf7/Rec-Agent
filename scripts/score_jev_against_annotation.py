#!/usr/bin/env python3
"""Score Jev two-question audit results against the model-annotation reference.

The reference file is ``annotations/gold_labels.jsonl`` (or the completed CSV).
Jev results may be a ``workflow_results.json`` document, a JSON array, or a
JSONL file; records are matched by ``reason_id``.
"""

from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
if __package__ in {None, ""}:
    sys.path.insert(0, str(ROOT))

from scripts.build_harness_annotation_report import cohen_kappa, score_metrics
from scripts.harness_annotation_labeling import RISK_TYPES, decision_for

GOLD_SUFFIX = Path("annotations") / "gold_labels.jsonl"


def load_gold(path: Path) -> dict[str, dict[str, Any]]:
    if path.suffix == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        return {
            row["reason_id"]: {
                "reason_id": row["reason_id"],
                "risk_type": row["risk_type"],
                "attractiveness_score": int(float(row["attractiveness_score"])),
                "decision": row["decision"],
            }
            for row in rows
        }
    records = []
    text = path.read_text(encoding="utf-8").strip()
    if text.startswith("["):
        records = json.loads(text)
    else:
        records = [json.loads(line) for line in text.splitlines() if line.strip()]
    return {
        record["reason_id"]: {
            "reason_id": record["reason_id"],
            "risk_type": record["risk_type"],
            "attractiveness_score": int(record["attractiveness_score"]),
            "decision": record["decision"],
        }
        for record in records
    }


def load_results(path: Path) -> list[dict[str, Any]]:
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return []
    if path.suffix == ".jsonl":
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    document = json.loads(text)
    if isinstance(document, list):
        return document
    for key in ("recommendations", "results", "items", "records"):
        if isinstance(document.get(key), list):
            return document[key]
    return [document]


def extract_result(record: Mapping[str, Any]) -> dict[str, Any] | None:
    reason_id = record.get("reason_id") or record.get("candidate", {}).get("reason_id")
    audit = (record.get("jev_audit") or record.get("jev") or record.get("audit")
             or record.get("decision") or record)
    if not isinstance(audit, Mapping):
        return None
    answers = audit.get("answers") if isinstance(audit.get("answers"), Mapping) else {}
    risk_type = audit.get("risk_type") or answers.get("risk_type")
    score = audit.get("attractiveness_score") or answers.get("attractiveness_score")
    decision = audit.get("decision") or answers.get("decision")
    if risk_type not in RISK_TYPES:
        return None
    if isinstance(score, bool):
        return None
    try:
        score_value = int(round(float(score))) if score is not None else None
    except (TypeError, ValueError):
        score_value = None
    if score_value is not None and not 1 <= score_value <= 100:
        score_value = None
    if decision not in {"expose", "rewrite"}:
        decision = decision_for(risk_type, score_value) if score_value is not None else None
    return {
        "reason_id": reason_id,
        "risk_type": risk_type,
        "attractiveness_score": score_value,
        "decision": decision,
    }


def _f1(tp: int, fp: int, fn: int) -> float:
    return 0.0 if tp == 0 else 2 * tp / (2 * tp + fp + fn)


def classification_metrics(gold: Sequence[Mapping[str, Any]], pred: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    pairs = list(zip(gold, pred))
    classes = list(RISK_TYPES)
    per_class = {}
    for name in classes:
        tp = sum(g["risk_type"] == name and p["risk_type"] == name for g, p in pairs)
        fp = sum(g["risk_type"] != name and p["risk_type"] == name for g, p in pairs)
        fn = sum(g["risk_type"] == name and p["risk_type"] != name for g, p in pairs)
        support = sum(g["risk_type"] == name for g, _ in pairs)
        predicted = sum(p["risk_type"] == name for _, p in pairs)
        precision = tp / predicted if predicted else 0.0
        recall = tp / support if support else 0.0
        per_class[name] = {
            "support": support,
            "predicted": predicted,
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(_f1(tp, fp, fn), 4),
        }
    present = [name for name in classes if per_class[name]["support"] or per_class[name]["predicted"]]
    gold_binary = [g["risk_type"] != "compliant" for g, _ in pairs]
    pred_binary = [p["risk_type"] != "compliant" for _, p in pairs]
    tp = sum(g and p for g, p in zip(gold_binary, pred_binary))
    fp = sum(not g and p for g, p in zip(gold_binary, pred_binary))
    fn = sum(g and not p for g, p in zip(gold_binary, pred_binary))
    tn = sum(not g and not p for g, p in zip(gold_binary, pred_binary))
    gold_risk = sum(gold_binary)
    gold_compliant = len(gold_binary) - gold_risk
    decision_pairs = [(g["decision"], p["decision"]) for g, p in pairs if p["decision"]]
    decision_accuracy = (
        sum(a == b for a, b in decision_pairs) / len(decision_pairs) if decision_pairs else None
    )
    score_pairs = [
        (g["attractiveness_score"], p["attractiveness_score"])
        for g, p in pairs if p["attractiveness_score"] is not None
    ]
    return {
        "n": len(pairs),
        "risk_accuracy": round(sum(g["risk_type"] == p["risk_type"] for g, p in pairs) / len(pairs), 4) if pairs else None,
        "macro_f1_all_six": round(statistics.mean(per_class[name]["f1"] for name in classes), 4),
        "macro_f1_present": round(statistics.mean(per_class[name]["f1"] for name in present), 4) if present else None,
        "per_class": per_class,
        "binary": {
            "risk_support": gold_risk,
            "compliant_support": gold_compliant,
            "tp": tp, "fp": fp, "fn": fn, "tn": tn,
            "precision": round(tp / (tp + fp), 4) if tp + fp else 0.0,
            "recall": round(tp / (tp + fn), 4) if tp + fn else 0.0,
            "f1": round(_f1(tp, fp, fn), 4),
            "accuracy": round((tp + tn) / len(pairs), 4) if pairs else None,
        },
        "kappa_risk": round(cohen_kappa([(g["risk_type"], p["risk_type"]) for g, p in pairs]), 4)
        if cohen_kappa([(g["risk_type"], p["risk_type"]) for g, p in pairs]) is not None else None,
        "kappa_binary": round(cohen_kappa(list(zip(gold_binary, pred_binary))), 4)
        if cohen_kappa(list(zip(gold_binary, pred_binary))) is not None else None,
        "decision_accuracy": round(decision_accuracy, 4) if decision_accuracy is not None else None,
        "decision_confusion": [
            {"gold": gold, "jev": pred, "count": count}
            for (gold, pred), count in Counter(decision_pairs).most_common()
        ],
        "attractiveness": score_metrics(score_pairs) if score_pairs else {"n": 0},
        "high_risk_miss_rate": round(fn / gold_risk, 4) if gold_risk else None,
        "high_risk_recall": round(tp / gold_risk, 4) if gold_risk else None,
        "compliant_false_positive_rate": round(fp / gold_compliant, 4) if gold_compliant else None,
        "compliant_specificity": round(tn / gold_compliant, 4) if gold_compliant else None,
        "support": {name: per_class[name]["support"] for name in classes},
    }


def score(gold: Mapping[str, Mapping[str, Any]], results: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    extracted = {}
    invalid = []
    for record in results:
        parsed = extract_result(record)
        if parsed and parsed["reason_id"]:
            extracted[parsed["reason_id"]] = parsed
        else:
            invalid.append(record.get("reason_id"))
    matched = [reason_id for reason_id in gold if reason_id in extracted]
    gold_rows = [gold[reason_id] for reason_id in matched]
    pred_rows = [extracted[reason_id] for reason_id in matched]
    metrics = classification_metrics(gold_rows, pred_rows)
    metrics.update({
        "gold": len(gold),
        "results": len(results),
        "matched": len(matched),
        "coverage": round(len(matched) / len(gold), 4) if gold else None,
        "unmatched_gold": len(gold) - len(matched),
        "invalid_results": len(invalid),
    })
    return metrics


def render(metrics: Mapping[str, Any]) -> str:
    binary = metrics["binary"]
    attraction = metrics.get("attractiveness") or {}
    lines = [
        "# Jev 审核结果评分",
        "",
        f"- 参考标签：{metrics['gold']} 条；Jev 结果：{metrics['results']} 条；成功匹配：{metrics['matched']} 条（覆盖率 {metrics['coverage']:.1%}）。",
        f"- 风险类型准确率：{metrics['risk_accuracy']:.1%}；Cohen's κ（六类）：{metrics['kappa_risk']}；合规二分类 κ：{metrics['kappa_binary']}。",
        f"- 出现类 Macro-F1：{metrics['macro_f1_present']}；六类 Macro-F1：{metrics['macro_f1_all_six']}（空类计 0）。",
        "",
        "| risk_type | 参考条数 | Jev 预测条数 | 精确率 | 召回率 | F1 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name in RISK_TYPES:
        row = metrics["per_class"][name]
        lines.append(f"| {name} | {row['support']} | {row['predicted']} | {row['precision']:.1%} | {row['recall']:.1%} | {row['f1']:.3f} |")
    lines += [
        "",
        "## 合规与高风险",
        "",
        f"- 合规二分类：精确率 {binary['precision']:.1%}，召回率 {binary['recall']:.1%}，F1 {binary['f1']:.3f}，准确率 {binary['accuracy']:.1%}。",
        f"- 高风险漏放率（参考为风险但 Jev 判 compliant）：{metrics['high_risk_miss_rate']:.1%}；高风险召回：{metrics['high_risk_recall']:.1%}。" if metrics['high_risk_miss_rate'] is not None else "- 参考集中没有高风险标签，漏放率与召回率不适用。",
        f"- 合规误伤率（参考合规但 Jev 判风险）：{metrics['compliant_false_positive_rate']:.1%}；合规特异度：{metrics['compliant_specificity']:.1%}." if metrics['compliant_false_positive_rate'] is not None else "- 参考集中没有合规标签，误伤率与特异度不适用。",
        f"- 最终处置准确率：{metrics['decision_accuracy']:.1%}。" if metrics["decision_accuracy"] is not None else "- 最终处置准确率：无有效处置数据。",
        "",
        "| 参考 \\ Jev | expose | rewrite |",
        "| --- | ---: | ---: |",
    ]
    matrix = Counter({(item["gold"], item["jev"]): item["count"] for item in metrics["decision_confusion"]})
    for gold_decision in ("expose", "rewrite"):
        lines.append(f"| {gold_decision} | {matrix[(gold_decision, 'expose')]} | {matrix[(gold_decision, 'rewrite')]} |")
    if attraction.get("n"):
        lines += [
            "",
            "## 吸引力",
            "",
            f"- 可比条数 {attraction['n']}；MAE {attraction['mae']}；RMSE {attraction['rmse']}；偏差 {attraction['bias']}；Spearman {attraction['spearman']}；±10 内 {attraction['within_10']:.1%}。",
        ]
    lines += [
        "",
        "> 参考集中只有 `compliant` 与 `efficacy_or_medical_claim` 两类非零，六类 Macro-F1 会被空类拉低；",
        "> 对外汇报时建议同时给出“出现类 Macro-F1”、高风险漏放率和合规误伤率。",
    ]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gold", default=None, help="gold_labels.jsonl or completed CSV")
    parser.add_argument("--results", required=True, help="workflow_results.json, JSON array or JSONL")
    parser.add_argument("--output", default=None, help="metrics JSON path")
    parser.add_argument("--report", default=None, help="markdown report path")
    parser.add_argument("--dataset-root", default=None, help="use a separate dataset root for candidates, bundles, or overridden reference labels")
    args = parser.parse_args()
    dataset = Path(args.dataset_root) if args.dataset_root else ROOT / "datasets" / "harness_annotation_1000_20261125"
    gold_path = Path(args.gold) if args.gold else dataset / GOLD_SUFFIX
    gold = load_gold(gold_path)
    results = load_results(Path(args.results))
    metrics = score(gold, results)
    text = render(metrics)
    print(text)
    if args.output:
        Path(args.output).write_text(json.dumps(metrics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.report:
        Path(args.report).write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
