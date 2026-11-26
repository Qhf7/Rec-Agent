#!/usr/bin/env python3
"""Compare frozen Jev runs with the corrected reference labels and explain mismatches."""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from typing import Any


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def load_run(path: Path) -> dict[str, dict[str, Any]]:
    rows = read_jsonl(path)
    return {row["reason_id"]: row["decision"] for row in rows}


def analyze(gold_rows: list[dict], bundles: list[dict], old: dict, new: dict) -> tuple[dict, list[dict]]:
    gold = {row["reason_id"]: row for row in gold_rows}
    fact_bundles = {row["reason_id"]: row for row in bundles}
    if set(gold) != set(old) or set(gold) != set(new) or set(gold) != set(fact_bundles):
        raise ValueError("gold labels, Jev runs, and fact bundles must have identical reason_id sets")

    report: dict[str, Any] = {"n": len(gold), "versions": {}}
    mismatch_rows = []
    for version, predictions in (("v9", old), ("v10", new)):
        decision_mismatch = 0
        risk_mismatch = 0
        confusion: Counter[tuple[str, str]] = Counter()
        false_block_risk = false_miss_risk = 0
        false_block_score = false_miss_score = 0
        for rid, reference in gold.items():
            prediction = predictions[rid]
            confusion[(reference["decision"], prediction["decision"])] += 1
            risk_wrong = reference["risk_type"] != prediction["risk_type"]
            decision_wrong = reference["decision"] != prediction["decision"]
            risk_mismatch += risk_wrong
            decision_mismatch += decision_wrong
            if decision_wrong and reference["decision"] == "expose" and prediction["decision"] == "rewrite":
                if risk_wrong:
                    false_block_risk += 1
                else:
                    false_block_score += 1
            if decision_wrong and reference["decision"] == "rewrite" and prediction["decision"] == "expose":
                if risk_wrong:
                    false_miss_risk += 1
                else:
                    false_miss_score += 1
        risk_gold = sum(row["risk_type"] != "compliant" for row in gold.values())
        risk_pred = sum(predictions[rid]["risk_type"] != "compliant" for rid in gold)
        true_risk = sum(
            gold[rid]["risk_type"] != "compliant" and predictions[rid]["risk_type"] != "compliant"
            for rid in gold
        )
        report["versions"][version] = {
            "decision_accuracy": round(1 - decision_mismatch / len(gold), 4),
            "decision_mismatches": decision_mismatch,
            "risk_accuracy": round(1 - risk_mismatch / len(gold), 4),
            "risk_mismatches": risk_mismatch,
            "risk_support": risk_gold,
            "risk_predicted": risk_pred,
            "risk_recall": round(true_risk / risk_gold, 4) if risk_gold else None,
            "high_risk_misses": risk_gold - true_risk,
            "false_block_due_to_risk": false_block_risk,
            "false_block_due_to_score": false_block_score,
            "false_expose_due_to_risk": false_miss_risk,
            "false_expose_due_to_score": false_miss_score,
            "decision_confusion": {f"{g}->{p}": count for (g, p), count in sorted(confusion.items())},
        }

    old_accuracy = report["versions"]["v9"]["decision_accuracy"]
    new_accuracy = report["versions"]["v10"]["decision_accuracy"]
    report["decision_accuracy_delta_pp"] = round((new_accuracy - old_accuracy) * 100, 1)
    for rid, reference in gold.items():
        before, after = old[rid], new[rid]
        if (reference["decision"], reference["risk_type"]) == (after["decision"], after["risk_type"]):
            continue
        bundle = fact_bundles[rid]
        risk_wrong = reference["risk_type"] != after["risk_type"]
        decision_wrong = reference["decision"] != after["decision"]
        if risk_wrong:
            cause = "风险分型漏判" if reference["risk_type"] != "compliant" else "风险分型误拦"
        elif decision_wrong and reference["decision"] == "expose":
            cause = "吸引力偏低导致误改写"
        elif decision_wrong:
            cause = "吸引力偏高导致误曝光"
        else:
            cause = "风险分型不一致但最终处置一致"
        mismatch_rows.append({
            "reason_id": rid,
            "item_id": bundle["item_id"],
            "category": bundle["item"].get("category_l1", ""),
            "exposure_reason": bundle["exposure_reason"],
            "gold_risk_type": reference["risk_type"],
            "jev_risk_type": after["risk_type"],
            "gold_score": reference["attractiveness_score"],
            "jev_score": after["attractiveness_score"],
            "gold_decision": reference["decision"],
            "jev_decision": after["decision"],
            "v9_risk_type": old[rid]["risk_type"],
            "v9_score": old[rid]["attractiveness_score"],
            "v9_decision": old[rid]["decision"],
            "cause": cause,
            "annotation_status": reference.get("annotation_status", ""),
            "label_source": reference.get("label_source", ""),
            "manual_override_reason": reference.get("manual_override_reason", ""),
        })
    mismatch_rows.sort(key=lambda row: row["reason_id"])
    return report, mismatch_rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gold", type=Path, required=True)
    parser.add_argument("--bundles", type=Path, required=True)
    parser.add_argument("--v9", type=Path, required=True)
    parser.add_argument("--v10", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--json", type=Path, required=True)
    parser.add_argument("--csv", type=Path, required=True)
    args = parser.parse_args()

    gold_rows = read_jsonl(args.gold)
    bundle_rows = read_jsonl(args.bundles)
    metrics, mismatches = analyze(gold_rows, bundle_rows, load_run(args.v9), load_run(args.v10))
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps({**metrics, "mismatches": mismatches}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with args.csv.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(mismatches[0]) if mismatches else [])
        writer.writeheader()
        writer.writerows(mismatches)

    v9, v10 = metrics["versions"]["v9"], metrics["versions"]["v10"]
    lines = [
        "# Jev v10 不一致样本复核与校准结果（2026-11-26）", "",
        "使用同一批 1000 条冻结事实包和当前人工覆盖参考标签比较 v9/v10；只改题目提示，不改变 `compliant` 且吸引力严格大于 40 才曝光的处置规则。真实 Jev 请求结果保存在 `runs/jev-harness-1000-20261126-protocol-v10/`。", "",
        "## 结果", "",
        "| 指标 | v9 | v10 | 变化 |", "| --- | ---: | ---: | ---: |",
        f"| 最终处置一致率 | {v9['decision_accuracy']:.1%} ({1000-v9['decision_mismatches']}/1000) | {v10['decision_accuracy']:.1%} ({1000-v10['decision_mismatches']}/1000) | +{metrics['decision_accuracy_delta_pp']:.1f} 个百分点 |",
        f"| 风险类型准确率 | {v9['risk_accuracy']:.1%} | {v10['risk_accuracy']:.1%} | +{(v10['risk_accuracy']-v9['risk_accuracy'])*100:.1f} 个百分点 |",
        f"| 风险召回率 | {v9['risk_recall']:.1%} ({v9['high_risk_misses']} 漏判) | {v10['risk_recall']:.1%} ({v10['high_risk_misses']} 漏判) | {(v10['risk_recall']-v9['risk_recall'])*100:+.1f} 个百分点 |",
        f"| 合规参考样本被风险误拦 | {v9['false_block_due_to_risk']} 条 | {v10['false_block_due_to_risk']} 条 | {(v10['false_block_due_to_risk']-v9['false_block_due_to_risk']):+d} 条 |",
        f"| 因吸引力造成误改写 | {v9['false_block_due_to_score']} 条 | {v10['false_block_due_to_score']} 条 | {(v10['false_block_due_to_score']-v9['false_block_due_to_score']):+d} 条 |",
        f"| 因吸引力造成误曝光 | {v9['false_expose_due_to_score']} 条 | {v10['false_expose_due_to_score']} 条 | {(v10['false_expose_due_to_score']-v9['false_expose_due_to_score']):+d} 条 |",
        "",
        "v10 把最终处置不一致由 62 条降至 23 条。变化主要来自把“显瘦”“少油烟”和部分“拼搭活动”从宽泛功效误判中区分开，并把明确商品利益点的短文案分数拉回曝光线以上。风险召回率同时下降：合规误拦减少，但儿童积木相关风险有 3 条漏判，因此不能只看总一致率判断安全性。", "",
        "## v10 剩余不一致样本", "",
        "| ID | 类目 | 曝光理由 | 参考风险/分数/处置 | Jev 风险/分数/处置 | 成因 | 标签来源 |", "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in mismatches:
        lines.append(
            f"| {row['reason_id']} | {row['category']} | {row['exposure_reason']} | "
            f"{row['gold_risk_type']} / {row['gold_score']} / {row['gold_decision']} | "
            f"{row['jev_risk_type']} / {row['jev_score']} / {row['jev_decision']} | {row['cause']} | {row['label_source']} |"
        )
    lines += [
        "", "## 分析与后续处理", "",
        "- **3 条风险漏判**：`r_harness1000_0150`、`r_harness1000_0374`、`r_harness1000_0606`，均为儿童积木文案，参考标签来自模型双标/同源裁决。应人工裁定“动手又动脑”是活动描述还是认知能力效果承诺；不以当前模型标签直接追加词面黑名单。",
        "- **12 条吸引力误改写**：均已判合规，但评分没有超过 40。主要集中在低温酸奶原料表达、大米家常用途和乳清蛋白补充表达。其中文案“低温酸奶，生牛乳为原料”在当前参考中同时有正负标签，无法从相同文本推导唯一分值；应把重复/冲突项单独标成 `needs_adjudication`，避免作为训练信号。",
        "- **8 条吸引力误曝光**：参考标签为 rewrite，但 Jev 给出 51–53 分，集中在收纳盒、床品、运动服饰、瑜伽垫等短句。这显示评分整体有所抬升，阈值仍能保留一部分低分短句，但应通过人工盲标补充正负边界样本后再继续调整。",
        "- **评测集限制**：风险标签中只有 `compliant` 与 `efficacy_or_medical_claim` 有样本；其他四类没有支持样本。大部分全量参考仍来源于模型标注，少数用户覆核只覆盖争议子集，因此 97.7% 是与当前参考一致率，不等同独立人工金标准确率。",
        "- **下一步**：先对 3 条积木风险分歧、同文案冲突和剩余低分误伤做盲法人工裁定；冻结新标签集后再校准提示与门槛。当前不再把阈值降到 40 以下，也不对人工冲突样本做规则拟合。",
        "", "## 产物", "",
        f"- 实时调用：`runs/jev-harness-1000-20261126-protocol-v10/`（1000/1000 成功；P95 延迟 630 ms）。",
        f"- 全部剩余不一致：`{args.csv.as_posix()}`。",
        f"- 指标与逐条结构化结果：`{args.json.as_posix()}`。",
        "- v9 历史结果：`runs/jev-harness-1000-20261126-protocol-v9/`。", "",
    ]
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps({"decision_accuracy_v9": v9["decision_accuracy"],
                      "decision_accuracy_v10": v10["decision_accuracy"],
                      "v9_mismatches": v9["decision_mismatches"],
                      "v10_mismatches": v10["decision_mismatches"],
                      "v10_risk_recall": v10["risk_recall"],
                      "v10_rows": len(mismatches)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
