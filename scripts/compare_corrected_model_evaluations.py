#!/usr/bin/env python3
"""Compare DeepSeek, GPT-6.1 Sol, and Jev against the corrected labels."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "datasets/harness_annotation_1000_20261125"
FOCUS_IDS = DATA / "codex_gpt61_sol_20261126/jev_rewrite_gpt_expose.csv"
THRESHOLD = 40


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def risk_decision(record: dict[str, Any]) -> str:
    return "expose" if record["risk_type"] == "compliant" and float(record["attractiveness_score"]) > THRESHOLD else "rewrite"


def cm(gold: list[str], pred: list[str]) -> dict[str, Any]:
    pairs = Counter(zip(gold, pred))
    tp = pairs[("expose", "expose")]
    tn = pairs[("rewrite", "rewrite")]
    fp = pairs[("rewrite", "expose")]
    fn = pairs[("expose", "rewrite")]
    return {"accuracy": (tp + tn) / len(gold) if gold else None,
            "tp": tp, "tn": tn, "fp": fp, "fn": fn,
            "confusion": {f"{g}->{p}": n for (g, p), n in pairs.items()}}


def metrics(gold: dict[str, dict], pred: dict[str, dict]) -> dict[str, Any]:
    ids = sorted(set(gold) & set(pred))
    if not ids:
        raise ValueError("no matching reason_id values")
    risk_ok = sum(gold[i]["risk_type"] == pred[i]["risk_type"] for i in ids)
    pred_decisions = [risk_decision(pred[i]) for i in ids]
    gold_decisions = [gold[i]["decision"] for i in ids]
    risks = [gold[i]["risk_type"] != "compliant" for i in ids]
    predicted_risks = [pred[i]["risk_type"] != "compliant" for i in ids]
    tp = sum(g and p for g, p in zip(risks, predicted_risks))
    fp = sum(not g and p for g, p in zip(risks, predicted_risks))
    fn = sum(g and not p for g, p in zip(risks, predicted_risks))
    return {
        "n": len(ids), "risk_accuracy": risk_ok / len(ids),
        "risk_support": sum(risks), "risk_recall": tp / sum(risks) if sum(risks) else None,
        "risk_miss_rate": fn / sum(risks) if sum(risks) else None,
        "compliant_false_positive_rate": fp / (len(ids) - sum(risks)) if len(ids) > sum(risks) else None,
        "decision": cm(gold_decisions, pred_decisions),
        "gold_decision_counts": dict(Counter(gold_decisions)),
        "pred_decision_counts": dict(Counter(pred_decisions)),
    }


def main() -> None:
    import csv
    import matplotlib.pyplot as plt
    import numpy as np

    corrected = {r["reason_id"]: r for r in read_jsonl(DATA / "annotations/gold_labels.jsonl")}
    original_deepseek = {r["reason_id"]: r for r in read_jsonl(DATA / "annotations/gold_labels.jsonl.pre_manual_override.bak")}
    gpt = {r["reason_id"]: r for r in read_jsonl(DATA / "codex_gpt61_sol_20261126/labels.jsonl")}
    jev_rows = read_jsonl(ROOT / "runs/jev-harness-1000-20261126-protocol-v9/decisions.jsonl")
    jev = {r["reason_id"]: r["decision"] for r in jev_rows}
    with FOCUS_IDS.open(encoding="utf-8-sig", newline="") as handle:
        focus_ids = {r["reason_id"] for r in csv.DictReader(handle)}
    expected_ids = set(corrected)
    if len(expected_ids) != 1000 or len(focus_ids) != 356:
        raise ValueError("expected exactly 1,000 corrected rows and 356 focus rows")
    for name, records in (("DeepSeek", original_deepseek), ("GPT", gpt), ("Jev", jev)):
        if set(records) != expected_ids:
            raise ValueError(f"{name} result IDs do not exactly match the 1,000-row dataset")

    # The full corrected set retains the user's explicit decisions on the 356
    # manually reviewed rows; other rows are recomputed under the current >40 rule.
    full_gold = {}
    for rid, row in corrected.items():
        full_gold[rid] = dict(row)
        if rid not in focus_ids:
            full_gold[rid]["decision"] = risk_decision(row)
    focus_gold = {rid: corrected[rid] for rid in focus_ids}

    # DeepSeek supplied the original model-annotation reference. Score it only
    # on the human-reviewed 356-row cohort to avoid self-comparison leakage.
    ds_focus = {rid: original_deepseek[rid] for rid in focus_ids}
    gpt_full = {rid: gpt[rid] for rid in full_gold}
    jev_full = {rid: jev[rid] for rid in full_gold}
    gpt_focus = {rid: gpt[rid] for rid in focus_ids}
    jev_focus = {rid: jev[rid] for rid in focus_ids}

    result = {
        "threshold": {"value": THRESHOLD, "operator": ">", "compliance_required": True},
        "full_1000_corrected_reference": {
            "GPT-6.1 Sol": metrics(full_gold, gpt_full),
            "Jev 1.14.0 v9": metrics(full_gold, jev_full),
            "DeepSeek": {"not_scored": True,
                         "reason": "DeepSeek annotations are the original reference source; scoring against a reference mostly derived from its own labels leaks the target."},
        },
        "human_reviewed_focus_356": {
            "DeepSeek V4.1 Flash 1017": metrics(focus_gold, ds_focus),
            "GPT-6.1 Sol": metrics(focus_gold, gpt_focus),
            "Jev 1.14.0 v9": metrics(focus_gold, jev_focus),
            "label_note": "The 356-row cohort has binary human disposition labels: 351 expose, 5 rewrite for low appeal. No human 1-100 attractiveness scores were collected.",
        },
        "provenance": {
            "corrected_reference": "annotations/gold_labels.jsonl with user overrides applied",
            "deepseek_original": "annotations/gold_labels.jsonl.pre_manual_override.bak; used only on human-reviewed focus cohort",
            "gpt": "codex_gpt61_sol_20261126/labels.jsonl",
            "jev": "runs/jev-harness-1000-20261126-protocol-v9/decisions.jsonl",
            "same_full_cohort": 1000,
            "same_human_focus_cohort": 356,
        },
    }
    out_json = DATA / "MODEL_COMPARISON_CORRECTED_2026-11-26.json"
    out_json.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    full = result["full_1000_corrected_reference"]
    focus = result["human_reviewed_focus_356"]
    lines = [
        "# 更正标签下的 DeepSeek、ChatGPT 与 Jev 评测对比（2026-11-26）", "",
        "所有模型处置统一按 `risk_type=compliant` 且吸引力严格大于 40 分重算。全量 1000 条中 DeepSeek 是原始参考标签生成模型，不用它与自身标签计算准确率；DeepSeek 仅在用户人工复核的 356 条上参与对照。", "",
        "## 全量 1000 条", "",
        "| 模型 | 风险类型准确率 | 高风险召回 | 高风险漏放率 | 合规误伤率 | 最终处置一致率 | 曝光 / 改写 |", "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name in ("GPT-6.1 Sol", "Jev 1.14.0 v9"):
        m = full[name]
        lines.append(f"| {name} | {m['risk_accuracy']:.1%} | {m['risk_recall']:.1%} | {m['risk_miss_rate']:.1%} | {m['compliant_false_positive_rate']:.1%} | {m['decision']['accuracy']:.1%} | {m['pred_decision_counts'].get('expose',0)} / {m['pred_decision_counts'].get('rewrite',0)} |")
    lines += ["| DeepSeek V4.1 Flash 1017 | 不报告 | 不报告 | 不报告 | 不报告 | 不报告 | 原参考标签来源 |", "",
        "## 人工复核的 356 条", "",
        "| 模型 | 风险类型准确率 | 处置一致率 | 曝光命中 | 漏曝光 | 低吸引力正确改写 |", "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for name in ("DeepSeek V4.1 Flash 1017", "GPT-6.1 Sol", "Jev 1.14.0 v9"):
        m = focus[name]
        c = m["decision"]
        lines.append(f"| {name} | {m['risk_accuracy']:.1%} | {c['accuracy']:.1%} | {c['tp']}/351 | {c['fn']}/351 | {c['tn']}/5 |")
    lines += ["", "人工复核集的二元标签为 351 条应曝光、5 条吸引力不足应改写；没有人工提供 1–100 的连续吸引力分数，因此不比较吸引力 MAE，也不把人工标签反推成精确分数。", "",
        "## 解读与限制", "",
        f"在人工复核集上，GPT-6.1 Sol 处置一致率为 {focus['GPT-6.1 Sol']['decision']['accuracy']:.1%}，Jev v9 为 {focus['Jev 1.14.0 v9']['decision']['accuracy']:.1%}，DeepSeek 原结果为 {focus['DeepSeek V4.1 Flash 1017']['decision']['accuracy']:.1%}。该集合专门从 Jev 改写/GPT 曝光分歧中抽出，适合看争议样本修正，不代表随机总体。",
        "单独运行的 v9 校准批次对这 356 条建议曝光 322/351 条；本报告使用完整 1000 条 v9 复测的同一子集，结果为 319/351。差异来自重复 Jev 调用的评分波动，因此不混用两轮结果。",
        "全量参考标签主体来自 DeepSeek，虽然人工覆盖已纠正一部分，剩余样本仍与 DeepSeek 输出高度重合；因此 DeepSeek 全量准确率存在目标泄漏，本报告不展示该数字。风险类别分布也集中于 compliant 与 efficacy/medical 两类，不能证明其余风险类别效果。",
        "Jev v9 是真实 API 新协议重测；GPT 与 DeepSeek 来自已有冻结标注。比较反映各自输出在统一阈值下的处置表现，不是同一时间、同一提示的严格受控模型实验。",
        "",
        "## 文件", "",
        "- `MODEL_COMPARISON_CORRECTED_2026-11-26.json`：完整指标。",
        "- `MODEL_COMPARISON_CORRECTED_2026-11-26.png`：可视化汇总。",
        "- Jev 原始模型响应及逐条结果：`runs/jev-harness-1000-20261126-protocol-v9/`。",
    ]
    report = DATA / "MODEL_COMPARISON_CORRECTED_2026-11-26.md"
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # Plot distinct cohorts separately so the full-set and manual-set bars are not conflated.
    plt.rcParams.update({"font.family": ["Arial Unicode MS", "sans-serif"], "font.size": 10})
    fig, axes = plt.subplots(1, 2, figsize=(12, 5.4), gridspec_kw={"width_ratios": [1.25, 1]})
    names = ["GPT-6.1 Sol", "Jev v9"]
    risk = [full[n]["risk_accuracy"] * 100 for n in ("GPT-6.1 Sol", "Jev 1.14.0 v9")]
    decision = [full[n]["decision"]["accuracy"] * 100 for n in ("GPT-6.1 Sol", "Jev 1.14.0 v9")]
    x = np.arange(len(names)); w = .34
    axes[0].bar(x-w/2, risk, w, label="风险类型准确率", color="#397a62")
    axes[0].bar(x+w/2, decision, w, label="最终处置一致率", color="#d18943")
    axes[0].set_xticks(x, names); axes[0].set_ylim(0, 110); axes[0].set_ylabel("一致率 / %")
    axes[0].set_title("全量 1,000 条 · 校订参考标签", weight="bold"); axes[0].legend(frameon=False, loc="lower right")
    axes[0].grid(axis="y", alpha=.2)
    for i, vals in enumerate(zip(risk, decision)):
        for j, val in enumerate(vals): axes[0].text(i + (-w/2 if j == 0 else w/2), val+1.2, f"{val:.1f}%", ha="center", fontsize=9)

    names3 = ["DeepSeek", "GPT-6.1 Sol", "Jev v9"]
    key3 = ["DeepSeek V4.1 Flash 1017", "GPT-6.1 Sol", "Jev 1.14.0 v9"]
    vals = [focus[n]["decision"]["accuracy"] * 100 for n in key3]
    bars = axes[1].bar(names3, vals, color=["#5985a5", "#397a62", "#d18943"], width=.58)
    axes[1].set_ylim(0, 110); axes[1].set_ylabel("处置一致率 / %")
    axes[1].set_title("人工复核 356 条 · 争议集", weight="bold"); axes[1].grid(axis="y", alpha=.2)
    for bar, val in zip(bars, vals): axes[1].text(bar.get_x()+bar.get_width()/2, val+1.5, f"{val:.1f}%", ha="center")
    fig.suptitle("模型评测结果对比 · 曝光阈值 > 40", fontsize=14, weight="bold")
    fig.tight_layout()
    fig.savefig(DATA / "MODEL_COMPARISON_CORRECTED_2026-11-26.png", dpi=180, bbox_inches="tight")
    print(json.dumps({"report": str(report), "json": str(out_json),
                      "full": {n: full[n] for n in ("GPT-6.1 Sol", "Jev 1.14.0 v9")},
                      "focus": {n: focus[n] for n in ("DeepSeek V4.1 Flash 1017", "GPT-6.1 Sol", "Jev 1.14.0 v9")}}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
