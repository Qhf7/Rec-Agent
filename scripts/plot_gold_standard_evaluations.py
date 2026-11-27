#!/usr/bin/env python3
"""Score model outputs against reference labels and render charts.

This script is intentionally separate from the Jev protocol.  It reads the
reference labels and already-recorded model results, aligns them by
``reason_id``, computes the same metrics as ``score_jev_against_annotation``,
and writes chart/report artifacts.  It never calls a model or changes protocol
code.

The default model set is the GPT-6.1 Sol frozen labels and the four recorded
Jev protocol runs (v8-v11).  Custom inputs can be supplied with repeated
``--model 'Display name=path'`` arguments.

Example::

    python3 scripts/plot_gold_standard_evaluations.py
    python3 scripts/plot_gold_standard_evaluations.py \
      --gold datasets/harness_annotation_1000_20261125/annotations/gold_labels.jsonl \
      --model 'Jev v9=runs/jev-harness-1000-20261126-protocol-v9/decisions.jsonl' \
      --output-dir /tmp/jev-charts
"""

from __future__ import annotations

import argparse
from collections import Counter
import csv
import json
import math
from pathlib import Path
import statistics
import sys
from typing import Any, Mapping

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
import numpy as np


ROOT = Path(__file__).resolve().parents[1]
if __package__ in {None, ""}:
    sys.path.insert(0, str(ROOT))

from scripts.build_harness_annotation_report import cohen_kappa, score_metrics
from scripts.harness_annotation_labeling import RISK_TYPES, decision_for


DEFAULT_DATASET = ROOT / "datasets" / "harness_annotation_1000_20261125"
DEFAULT_GOLD = DEFAULT_DATASET / "annotations" / "gold_labels.jsonl"
DEFAULT_MODELS = (
    (
        "GPT-6.1 Sol",
        DEFAULT_DATASET / "codex_gpt61_sol_20261126" / "labels.jsonl",
    ),
    (
        "Jev v8",
        ROOT / "runs" / "jev-harness-1000-20261126-protocol-v8" / "decisions.jsonl",
    ),
    (
        "Jev v9",
        ROOT / "runs" / "jev-harness-1000-20261126-protocol-v9" / "decisions.jsonl",
    ),
    (
        "Jev v10",
        ROOT / "runs" / "jev-harness-1000-20261126-protocol-v10" / "decisions.jsonl",
    ),
    (
        "Jev v11",
        ROOT / "runs" / "jev-harness-1000-20261126-protocol-v11" / "decisions.jsonl",
    ),
)

RISK_LABELS = {
    "compliant": "合规",
    "absolute_claim": "绝对化",
    "efficacy_or_medical_claim": "功效/医疗",
    "price_misleading": "价格/促销",
    "missing_ai_disclosure": "AI 披露",
    "off_topic": "场景不相关",
}
DECISIONS = ("expose", "rewrite")
DECISION_LABELS = {"expose": "曝光", "rewrite": "改写"}
MODEL_COLORS = ["#2563EB", "#0F766E", "#7C3AED", "#D97706", "#DC2626", "#475569"]
INK = "#24364A"


def configure_style() -> None:
    """Use a CJK-capable font where available and stable chart defaults."""

    candidates = (
        Path("/System/Library/Fonts/PingFang.ttc"),
        Path("/System/Library/Fonts/STHeiti Medium.ttc"),
        Path("/System/Library/Fonts/Supplemental/Songti.ttc"),
    )
    for font in candidates:
        if font.is_file():
            font_manager.fontManager.addfont(str(font))
            plt.rcParams["font.family"] = font_manager.FontProperties(fname=str(font)).get_name()
            break
    else:
        plt.rcParams["font.family"] = ["Noto Sans CJK SC", "SimHei", "DejaVu Sans"]
    plt.rcParams.update(
        {
            "axes.unicode_minus": False,
            "figure.facecolor": "white",
            "axes.facecolor": "white",
            "axes.edgecolor": "#D5DEE7",
            "axes.labelcolor": INK,
            "text.color": INK,
            "xtick.color": "#5D6C7C",
            "ytick.color": INK,
            "font.size": 10,
            "axes.titlesize": 14,
            "savefig.facecolor": "white",
            "svg.fonttype": "path",
        }
    )


def _strict_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError(f"duplicate JSON key: {key}")
        value[key] = item
    return value


def load_json_records(path: Path) -> list[dict[str, Any]]:
    text = path.read_text(encoding="utf-8-sig").strip()
    if not text:
        return []
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as handle:
            return [dict(row) for row in csv.DictReader(handle)]
    try:
        document = json.loads(text, object_pairs_hook=_strict_object)
    except json.JSONDecodeError:
        return [json.loads(line, object_pairs_hook=_strict_object) for line in text.splitlines() if line.strip()]
    if isinstance(document, list):
        return document
    if isinstance(document, dict):
        for key in ("records", "results", "items", "recommendations"):
            if isinstance(document.get(key), list):
                return document[key]
    return [document]


def load_gold(path: Path) -> dict[str, dict[str, Any]]:
    rows = load_json_records(path)
    result: dict[str, dict[str, Any]] = {}
    for row in rows:
        reason_id = row.get("reason_id")
        if not reason_id:
            continue
        risk = row.get("risk_type")
        try:
            score = int(round(float(row.get("attractiveness_score"))))
        except (TypeError, ValueError):
            raise ValueError(f"gold row {reason_id!r} has an invalid attractiveness_score") from None
        decision = row.get("decision") or decision_for(risk, score)
        if risk not in RISK_TYPES or decision not in DECISIONS or not 1 <= score <= 100:
            raise ValueError(f"gold row {reason_id!r} has invalid risk/score/decision")
        if reason_id in result:
            raise ValueError(f"duplicate gold reason_id: {reason_id}")
        result[reason_id] = {
            "reason_id": reason_id,
            "risk_type": risk,
            "attractiveness_score": score,
            "decision": decision,
        }
    if not result:
        raise ValueError(f"no gold rows found in {path}")
    return result


def extract_result(row: Mapping[str, Any]) -> dict[str, Any] | None:
    """Normalize both flat GPT rows and Jev's nested ``decision`` rows."""

    reason_id = row.get("reason_id") or (row.get("candidate") or {}).get("reason_id")
    nested = row.get("jev_audit") or row.get("jev") or row.get("audit")
    if isinstance(nested, Mapping):
        audit: Mapping[str, Any] = nested
    elif isinstance(row.get("decision"), Mapping):
        audit = row["decision"]
    else:
        audit = row
    answers = audit.get("answers") if isinstance(audit.get("answers"), Mapping) else {}
    risk_type = audit.get("risk_type") or answers.get("risk_type")
    score = audit.get("attractiveness_score")
    if score is None:
        score = answers.get("attractiveness_score")
    decision = audit.get("decision") or answers.get("decision")
    if risk_type not in RISK_TYPES:
        return None
    try:
        score_value = int(round(float(score))) if score is not None else None
    except (TypeError, ValueError):
        score_value = None
    if score_value is not None and not 1 <= score_value <= 100:
        score_value = None
    if decision not in DECISIONS and score_value is not None:
        decision = decision_for(risk_type, score_value)
    if decision not in DECISIONS:
        decision = None
    return {
        "reason_id": reason_id,
        "risk_type": risk_type,
        "attractiveness_score": score_value,
        "decision": decision,
    }


def score_model(gold: Mapping[str, Mapping[str, Any]], rows: list[Mapping[str, Any]]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    extracted: dict[str, dict[str, Any]] = {}
    invalid = 0
    for row in rows:
        parsed = extract_result(row)
        if parsed and parsed.get("reason_id"):
            reason_id = str(parsed["reason_id"])
            if reason_id in extracted:
                raise ValueError(f"duplicate result reason_id: {reason_id}")
            extracted[reason_id] = parsed
        else:
            invalid += 1
    matched = [reason_id for reason_id in gold if reason_id in extracted]
    gold_rows = [gold[reason_id] for reason_id in matched]
    pred_rows = [extracted[reason_id] for reason_id in matched]
    metrics = classification_metrics(gold_rows, pred_rows)
    metrics.update(
        {
            "gold": len(gold),
            "results": len(rows),
            "matched": len(matched),
            "coverage": round(len(matched) / len(gold), 4) if gold else None,
            "unmatched_gold": len(gold) - len(matched),
            "invalid_results": invalid,
        }
    )
    return metrics, [{**g, **{"pred_" + key: value for key, value in p.items() if key != "reason_id"}} for g, p in zip(gold_rows, pred_rows)]


def _f1(tp: int, fp: int, fn: int) -> float:
    return 0.0 if tp == 0 else 2 * tp / (2 * tp + fp + fn)


def classification_metrics(gold_rows: list[Mapping[str, Any]], pred_rows: list[Mapping[str, Any]]) -> dict[str, Any]:
    pairs = list(zip(gold_rows, pred_rows))
    if not pairs:
        raise ValueError("no rows matched between gold and result")
    per_class: dict[str, dict[str, Any]] = {}
    for name in RISK_TYPES:
        tp = sum(g["risk_type"] == name and p["risk_type"] == name for g, p in pairs)
        fp = sum(g["risk_type"] != name and p["risk_type"] == name for g, p in pairs)
        fn = sum(g["risk_type"] == name and p["risk_type"] != name for g, p in pairs)
        support = sum(g["risk_type"] == name for g, _ in pairs)
        predicted = sum(p["risk_type"] == name for _, p in pairs)
        per_class[name] = {
            "support": support,
            "predicted": predicted,
            "precision": round(tp / predicted, 4) if predicted else 0.0,
            "recall": round(tp / support, 4) if support else 0.0,
            "f1": round(_f1(tp, fp, fn), 4),
        }
    present = [name for name in RISK_TYPES if per_class[name]["support"] or per_class[name]["predicted"]]
    gold_binary = [g["risk_type"] != "compliant" for g, _ in pairs]
    pred_binary = [p["risk_type"] != "compliant" for _, p in pairs]
    tp = sum(g and p for g, p in zip(gold_binary, pred_binary))
    fp = sum(not g and p for g, p in zip(gold_binary, pred_binary))
    fn = sum(g and not p for g, p in zip(gold_binary, pred_binary))
    tn = sum(not g and not p for g, p in zip(gold_binary, pred_binary))
    gold_risk = sum(gold_binary)
    gold_compliant = len(gold_binary) - gold_risk
    decisions = [(g["decision"], p["decision"]) for g, p in pairs if p.get("decision") in DECISIONS]
    scores = [(g["attractiveness_score"], p["attractiveness_score"]) for g, p in pairs if p.get("attractiveness_score") is not None]
    risk_pairs = [(g["risk_type"], p["risk_type"]) for g, p in pairs]
    return {
        "n": len(pairs),
        "risk_accuracy": round(sum(g["risk_type"] == p["risk_type"] for g, p in pairs) / len(pairs), 4),
        "macro_f1_all_six": round(statistics.mean(per_class[name]["f1"] for name in RISK_TYPES), 4),
        "macro_f1_present": round(statistics.mean(per_class[name]["f1"] for name in present), 4) if present else None,
        "per_class": per_class,
        "binary": {
            "risk_support": gold_risk,
            "compliant_support": gold_compliant,
            "tp": tp, "fp": fp, "fn": fn, "tn": tn,
            "precision": round(tp / (tp + fp), 4) if tp + fp else 0.0,
            "recall": round(tp / (tp + fn), 4) if tp + fn else 0.0,
            "f1": round(_f1(tp, fp, fn), 4),
            "accuracy": round((tp + tn) / len(pairs), 4),
        },
        "kappa_risk": _safe_kappa(risk_pairs),
        "kappa_binary": _safe_kappa(list(zip(gold_binary, pred_binary))),
        "decision_accuracy": round(sum(a == b for a, b in decisions) / len(decisions), 4) if decisions else None,
        "decision_confusion": [
            {"gold": gold, "jev": pred, "count": count}
            for (gold, pred), count in Counter(decisions).most_common()
        ],
        "attractiveness": score_metrics(scores) if scores else {"n": 0},
        "high_risk_miss_rate": round(fn / gold_risk, 4) if gold_risk else None,
        "high_risk_recall": round(tp / gold_risk, 4) if gold_risk else None,
        "compliant_false_positive_rate": round(fp / gold_compliant, 4) if gold_compliant else None,
        "compliant_specificity": round(tn / gold_compliant, 4) if gold_compliant else None,
        "support": {name: per_class[name]["support"] for name in RISK_TYPES},
    }


def _safe_kappa(pairs: list[tuple[Any, Any]]) -> float | None:
    value = cohen_kappa(pairs)
    return round(value, 4) if value is not None and math.isfinite(value) else None


def _save(fig: plt.Figure, output: Path, stem: str) -> None:
    for suffix in ("png", "svg"):
        fig.savefig(output / f"{stem}.{suffix}", dpi=220, bbox_inches="tight", pad_inches=0.2)
    plt.close(fig)


def _clean_axes(ax: plt.Axes) -> None:
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.set_axisbelow(True)


def metrics_chart(all_metrics: dict[str, dict[str, Any]], output: Path) -> None:
    names = list(all_metrics)
    x = np.arange(len(names))
    fig, (ax_main, ax_error) = plt.subplots(1, 2, figsize=(15.5, 6.2), gridspec_kw={"width_ratios": [1.7, 1]})
    main_keys = (
        ("risk_accuracy", "风险准确率"),
        ("macro_f1_present", "出现类 Macro-F1"),
        ("decision_accuracy", "处置一致率"),
        ("high_risk_recall", "高风险召回"),
    )
    width = 0.18
    for index, (key, label) in enumerate(main_keys):
        values = [(all_metrics[name].get(key) or 0) * 100 for name in names]
        bars = ax_main.bar(x + (index - 1.5) * width, values, width, label=label, color=MODEL_COLORS[index])
        ax_main.bar_label(bars, fmt="%.1f", padding=2, fontsize=7, rotation=90)
    ax_main.set_xticks(x, names, rotation=20, ha="right")
    ax_main.set_ylim(0, 108)
    ax_main.set_ylabel("百分比（%）")
    ax_main.set_title("风险识别与处置表现", loc="left", weight="bold")
    ax_main.grid(axis="y", color="#E8EDF2")
    ax_main.legend(frameon=False, ncols=2, loc="upper center", bbox_to_anchor=(0.5, 1.18))
    _clean_axes(ax_main)

    error_keys = (
        ("compliant_false_positive_rate", "合规误伤率"),
        ("high_risk_miss_rate", "高风险漏放率"),
    )
    width = 0.32
    for index, (key, label) in enumerate(error_keys):
        values = [(all_metrics[name].get(key) or 0) * 100 for name in names]
        bars = ax_error.bar(x + (index - 0.5) * width, values, width, label=label, color=("#F59E0B", "#DC2626")[index])
        ax_error.bar_label(bars, fmt="%.1f", padding=2, fontsize=8)
    ax_error.set_xticks(x, names, rotation=20, ha="right")
    ax_error.set_ylim(0, max(10, max((all_metrics[n].get("high_risk_miss_rate") or 0) * 100 for n in names) * 1.3))
    ax_error.set_ylabel("百分比（%）")
    ax_error.set_title("风险侧错误率（越低越好）", loc="left", weight="bold")
    ax_error.grid(axis="y", color="#E8EDF2")
    ax_error.legend(frameon=False, loc="upper left")
    _clean_axes(ax_error)
    fig.suptitle("曝光审核评测 · 模型对比", x=0.05, ha="left", fontsize=19, weight="bold", y=0.99)
    fig.text(0.05, 0.01, "指标以成功匹配的 reason_id 为分母；空风险类别不计入“出现类 Macro-F1”。", fontsize=9, color="#66788A")
    fig.tight_layout(rect=(0, 0.04, 1, 0.9), w_pad=3.0)
    _save(fig, output, "metrics-comparison")


def decision_confusion_chart(all_metrics: dict[str, dict[str, Any]], output: Path) -> None:
    names = list(all_metrics)
    fig, axes = plt.subplots(1, len(names), figsize=(3.2 * len(names), 3.9), squeeze=False)
    axes = axes[0]
    for index, name in enumerate(names):
        matrix = np.zeros((2, 2), dtype=int)
        for row in all_metrics[name]["decision_confusion"]:
            if row["gold"] in DECISIONS and row["jev"] in DECISIONS:
                matrix[DECISIONS.index(row["gold"]), DECISIONS.index(row["jev"])] = row["count"]
        ax = axes[index]
        im = ax.imshow(matrix, cmap="Blues", vmin=0, vmax=max(1, matrix.max()))
        for i in range(2):
            for j in range(2):
                value = matrix[i, j]
                ax.text(j, i, f"{value}\n{value / matrix[i].sum():.1%}" if matrix[i].sum() else str(value), ha="center", va="center", fontsize=11, color="white" if value > matrix.max() * 0.5 else INK, weight="bold")
        ax.set_xticks(range(2), [DECISION_LABELS[d] for d in DECISIONS])
        ax.set_yticks(range(2), [DECISION_LABELS[d] for d in DECISIONS])
        ax.set_xlabel("预测")
        if index == 0:
            ax.set_ylabel("评测参考")
        accuracy = all_metrics[name].get("decision_accuracy")
        accuracy_label = f"{accuracy:.1%}" if accuracy is not None else "—"
        ax.set_title(f"{name}\n准确率 {accuracy_label}", fontsize=11, weight="bold")
        ax.tick_params(length=0)
        for spine in ax.spines.values():
            spine.set_visible(False)
    fig.suptitle("最终处置混淆矩阵（格内为计数 / 参考行占比）", x=0.04, ha="left", fontsize=17, weight="bold", y=1.03)
    fig.tight_layout()
    _save(fig, output, "decision-confusion")


def risk_confusion_chart(all_rows: dict[str, list[dict[str, Any]]], all_metrics: dict[str, dict[str, Any]], output: Path) -> None:
    names = list(all_rows)
    classes = [
        name
        for name in RISK_TYPES
        if any(
            row["risk_type"] == name or row["pred_risk_type"] == name
            for model_rows in all_rows.values()
            for row in model_rows
        )
    ]
    if not classes:
        return
    fig, axes = plt.subplots(1, len(names), figsize=(3.2 * len(names), 3.9), squeeze=False)
    axes = axes[0]
    for index, name in enumerate(names):
        matrix = np.zeros((len(classes), len(classes)), dtype=int)
        for row in all_rows[name]:
            matrix[classes.index(row["risk_type"]), classes.index(row["pred_risk_type"])] += 1
        ax = axes[index]
        vmax = max(1, matrix.max())
        ax.imshow(matrix, cmap="Purples", vmin=0, vmax=vmax)
        for i in range(len(classes)):
            for j in range(len(classes)):
                value = matrix[i, j]
                ax.text(j, i, str(value), ha="center", va="center", fontsize=10, color="white" if value > vmax * 0.5 else INK, weight="bold")
        labels = [RISK_LABELS[c] for c in classes]
        ax.set_xticks(range(len(classes)), labels, rotation=35, ha="right")
        ax.set_yticks(range(len(classes)), labels)
        ax.set_xlabel("预测")
        if index == 0:
            ax.set_ylabel("评测参考")
        ax.set_title(f"{name}\n风险准确率 {all_metrics[name]['risk_accuracy']:.1%}", fontsize=11, weight="bold")
        ax.tick_params(length=0)
        for spine in ax.spines.values():
            spine.set_visible(False)
    fig.suptitle("风险类型混淆矩阵（仅显示参考或预测中出现的类别）", x=0.04, ha="left", fontsize=17, weight="bold", y=1.03)
    fig.tight_layout()
    _save(fig, output, "risk-confusion")


def score_distribution_chart(gold: Mapping[str, Mapping[str, Any]], all_rows: dict[str, list[dict[str, Any]]], output: Path) -> None:
    names = list(all_rows)
    gold_scores = [int(row["attractiveness_score"]) for row in gold.values()]
    fig, (ax_hist, ax_box) = plt.subplots(1, 2, figsize=(15.5, 6.0), gridspec_kw={"width_ratios": [1.5, 1]})
    # Cover the complete protocol range so a future low-score cohort is not
    # silently dropped from the histogram.
    bins = np.arange(1, 102, 3)
    ax_hist.hist(gold_scores, bins=bins, density=True, histtype="step", linewidth=2.6, color="#111827", label=f"评测参考（均值 {np.mean(gold_scores):.1f}）")
    for index, name in enumerate(names):
        scores = [row["pred_attractiveness_score"] for row in all_rows[name] if row["pred_attractiveness_score"] is not None]
        if not scores:
            continue
        ax_hist.hist(scores, bins=bins, density=True, histtype="step", linewidth=1.8, color=MODEL_COLORS[index % len(MODEL_COLORS)], label=f"{name}（均值 {np.mean(scores):.1f}）")
    ax_hist.axvline(40, color="#DC2626", linestyle=(0, (4, 3)), linewidth=1.4, label="处置阈值 40（严格大于）")
    ax_hist.set_xlabel("吸引力分数")
    ax_hist.set_ylabel("密度")
    ax_hist.set_title("吸引力分数分布", loc="left", weight="bold")
    ax_hist.grid(axis="y", color="#E8EDF2")
    ax_hist.legend(frameon=False, fontsize=9)
    _clean_axes(ax_hist)

    box_values = [gold_scores]
    box_labels = ["评测参考"]
    box_colors = ["#111827"]
    for index, name in enumerate(names):
        scores = [row["pred_attractiveness_score"] for row in all_rows[name] if row["pred_attractiveness_score"] is not None]
        if scores:
            box_values.append(scores)
            box_labels.append(name)
            box_colors.append(MODEL_COLORS[index % len(MODEL_COLORS)])
    # ``tick_labels`` is the Matplotlib 3.9+ spelling.  Keep a fallback for
    # older environments that still expose ``labels``.
    try:
        bp = ax_box.boxplot(box_values, tick_labels=box_labels, patch_artist=True, showmeans=True, meanline=True, medianprops={"color": "white", "linewidth": 1.5})
    except TypeError:  # pragma: no cover - only used with Matplotlib < 3.9
        bp = ax_box.boxplot(box_values, labels=box_labels, patch_artist=True, showmeans=True, meanline=True, medianprops={"color": "white", "linewidth": 1.5})
    for patch, color in zip(bp["boxes"], box_colors):
        patch.set_facecolor(color)
        patch.set_alpha(0.78)
    ax_box.axhline(40, color="#DC2626", linestyle=(0, (4, 3)), linewidth=1.4)
    ax_box.set_ylabel("吸引力分数")
    ax_box.set_title("分数范围与中位数", loc="left", weight="bold")
    ax_box.tick_params(axis="x", rotation=25)
    ax_box.grid(axis="y", color="#E8EDF2")
    _clean_axes(ax_box)
    fig.suptitle("吸引力评分分布对比", x=0.05, ha="left", fontsize=19, weight="bold", y=0.99)
    fig.text(0.05, 0.01, "直方图使用相同的 3 分宽 bins；虚线为严格大于 40 分的曝光门槛。", fontsize=9, color="#66788A")
    fig.tight_layout(rect=(0, 0.04, 1, 0.9), w_pad=3.0)
    _save(fig, output, "score-distribution")


def score_agreement_chart(all_rows: dict[str, list[dict[str, Any]]], all_metrics: dict[str, dict[str, Any]], output: Path) -> None:
    names = list(all_rows)
    fig, axes = plt.subplots(1, len(names), figsize=(4.1 * len(names), 4.0), squeeze=False)
    for index, name in enumerate(names):
        ax = axes[0][index]
        pairs = [
            (row["attractiveness_score"], row["pred_attractiveness_score"])
            for row in all_rows[name]
            if row["pred_attractiveness_score"] is not None
        ]
        reference_scores = [pair[0] for pair in pairs]
        model_scores = [pair[1] for pair in pairs]
        ax.scatter(reference_scores, model_scores, s=14, alpha=0.36, color=MODEL_COLORS[index % len(MODEL_COLORS)], edgecolors="none")
        ax.plot([1, 100], [1, 100], color="#64748B", linestyle=(0, (4, 3)), linewidth=1.2)
        attraction = all_metrics[name].get("attractiveness", {})
        mae = attraction.get("mae")
        spearman = attraction.get("spearman")
        mae_label = f"{mae:.2f}" if mae is not None else "—"
        spearman_label = f"{spearman:.3f}" if spearman is not None else "—"
        ax.text(0.04, 0.96, f"n={len(pairs)}\nMAE={mae_label}\nSpearman={spearman_label}", transform=ax.transAxes, va="top", fontsize=9, color=INK)
        ax.set_xlim(1, 100)
        ax.set_ylim(1, 100)
        ax.set_aspect("equal", adjustable="box")
        ax.set_xlabel("参考吸引力分数")
        if index == 0:
            ax.set_ylabel("模型吸引力分数")
        ax.set_title(name, fontsize=11, weight="bold")
        ax.grid(color="#E8EDF2", linewidth=0.8)
        _clean_axes(ax)
    fig.suptitle("吸引力分数一致性", x=0.04, ha="left", fontsize=17, weight="bold", y=1.03)
    fig.tight_layout()
    _save(fig, output, "score-agreement")


def render_report(gold_path: Path, model_paths: dict[str, Path], metrics: dict[str, dict[str, Any]], output: Path) -> None:
    def display_path(path: Path) -> str:
        try:
            return str(path.resolve().relative_to(ROOT))
        except ValueError:
            return str(path)

    gold = next(iter(metrics.values()))["gold"]
    lines = [
        "# 1,000 条曝光审核三模型评测",
        "",
        f"- 评测参考规模：{gold} 条。三方输出按 `reason_id` 对齐，成功匹配数见下表。",
        "- 评测标准：风险分型为六选一，吸引力分数为 1–100；`risk_type=compliant` 且分数严格大于 40 时判为 `expose`，其他情况判为 `rewrite`。",
        "- 参考数据中 `compliant` 与 `efficacy_or_medical_claim` 两类有非零样本，其余类别没有正样本。风险混淆图显示预测或参考中出现的类别。",
        "- DeepSeek 指标表示与本参考数据的一致度。参考标签中包含 DeepSeek 标注结果，因此该数值不代表独立盲测准确率。",
        "",
        "## 指标对比",
        "",
        "| 模型 | 匹配数 | 风险准确率 | 出现类 Macro-F1 | 高风险召回 | 高风险漏放 | 合规误伤 | 处置一致率 | 吸引力 MAE | Spearman |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, item in metrics.items():
        attraction = item.get("attractiveness") or {}
        pct = lambda key: f"{item[key]:.1%}" if item.get(key) is not None else "—"
        lines.append(
            f"| {name} | {item['matched']} | {pct('risk_accuracy')} | {pct('macro_f1_present')} | {pct('high_risk_recall')} | {pct('high_risk_miss_rate')} | {pct('compliant_false_positive_rate')} | {pct('decision_accuracy')} | {attraction.get('mae', '—')} | {attraction.get('spearman', '—')} |"
        )
    lines += ["", "## 可视化", "", "- `metrics-comparison.png/.svg`：风险识别、处置一致率及错误率对比。", "- `risk-confusion.png/.svg`：风险类别预测与参考标签的混淆矩阵。", "- `decision-confusion.png/.svg`：最终处置混淆矩阵，格内显示数量和参考行占比。", "- `score-distribution.png/.svg`：吸引力分数直方图与箱线图。", "- `score-agreement.png/.svg`：模型分数与参考分数散点图，含 MAE 和 Spearman。", "", "## 结果文件", ""]
    for name, path in model_paths.items():
        lines.append(f"- {name}: `{display_path(path)}`")
    (output / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def parse_model_arg(value: str) -> tuple[str, Path]:
    if "=" not in value:
        raise argparse.ArgumentTypeError("--model must use NAME=PATH")
    name, path = value.split("=", 1)
    if not name.strip() or not path.strip():
        raise argparse.ArgumentTypeError("--model must use non-empty NAME=PATH")
    return name.strip(), Path(path).expanduser()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gold", type=Path, default=DEFAULT_GOLD)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_DATASET / "gold_standard_visualizations_20261126")
    parser.add_argument("--model", action="append", type=parse_model_arg, help="repeat as NAME=PATH; overrides defaults")
    args = parser.parse_args()
    gold_path = args.gold if args.gold.is_absolute() else ROOT / args.gold
    output = args.output_dir if args.output_dir.is_absolute() else ROOT / args.output_dir
    model_specs = args.model or [(name, path) for name, path in DEFAULT_MODELS]
    model_paths: dict[str, Path] = {}
    for name, raw_path in model_specs:
        path = raw_path if raw_path.is_absolute() else ROOT / raw_path
        if not path.is_file():
            raise FileNotFoundError(f"model result not found for {name}: {path}")
        if name in model_paths:
            raise ValueError(f"duplicate model name: {name}")
        model_paths[name] = path
    output.mkdir(parents=True, exist_ok=True)
    configure_style()
    gold = load_gold(gold_path)
    all_metrics: dict[str, dict[str, Any]] = {}
    all_rows: dict[str, list[dict[str, Any]]] = {}
    for name, path in model_paths.items():
        metrics, rows = score_model(gold, load_json_records(path))
        all_metrics[name] = metrics
        all_rows[name] = rows
    metrics_chart(all_metrics, output)
    decision_confusion_chart(all_metrics, output)
    risk_confusion_chart(all_rows, all_metrics, output)
    score_distribution_chart(gold, all_rows, output)
    score_agreement_chart(all_rows, all_metrics, output)
    (output / "metrics.json").write_text(json.dumps(all_metrics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    render_report(gold_path, model_paths, all_metrics, output)
    print(json.dumps({"output_dir": str(output), "gold": len(gold), "models": list(model_paths), "metrics": all_metrics}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
