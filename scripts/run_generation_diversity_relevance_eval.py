#!/usr/bin/env python3
"""Run automated generation-side diversity, exploration, and user-relevance evaluation.

Compares cohorts cleanly across two tracks without mixing datasets:
- Track 1 (200-user full cohorts & corpus reference):
  - `rule_template_baseline_200`: deterministic fixed template baseline from `generate_full_candidates.py`
  - `agent_fallback_200` (optional, if `fact_bundle_agent_full.jsonl` exists locally)
  - `corpus_reference_300`: checked-in 12-pattern reference corpus (`corpus/exposure_reasons_300.jsonl`)
- Track 2 (Frozen held-out Agent Harness policies on the same 8 tasks, if `runs/agent-benchmark-v1/` exists):
  - `matched_holdout_fixed`, `matched_holdout_adaptive`, `matched_holdout_budgeted`
  - plus `dev_adaptive`, `dev_budgeted`, `holdout_budgeted`
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if __package__ in {None, ""}:
    sys.path.insert(0, str(ROOT))

from canonical_data import load_canonical_items, load_canonical_users
from generate_full_candidates import build_full_dataset
from rec_copy_diversity_eval import (
    ANGLE_KEYS,
    ANGLE_LABELS,
    evaluate_cohort_diversity_and_relevance,
    load_positive_feedback_index,
)


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def load_agent_traces(pattern: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for trace_path_str in sorted(glob.glob(str(ROOT / pattern))):
        trace_path = Path(trace_path_str)
        trace = json.loads(trace_path.read_text(encoding="utf-8"))
        task_id = trace_path.parent.name
        final = trace.get("final") or {}
        uid = final.get("user_id") or trace.get("user_id") or ""
        for idx, rec in enumerate(final.get("recommendations") or [], 1):
            if not isinstance(rec, dict):
                continue
            reason = str(rec.get("exposure_reason") or rec.get("generated_reason") or "").strip()
            if not reason:
                continue
            records.append({
                "reason_id": f"{task_id}_{idx:02d}",
                "task_id": task_id,
                "user_id": uid,
                "item_id": rec.get("item_id"),
                "exposure_reason": reason,
                "evidence_fields": rec.get("evidence_fields") or [],
            })
    return records


def _pct(val: float | None) -> str:
    return "-" if val is None else f"{val * 100:.1f}%"


def _num(val: float | int | None, digits: int = 3) -> str:
    if val is None:
        return "-"
    if isinstance(val, int):
        return str(val)
    return f"{val:.{digits}f}"


def render_chart(cohorts: list[dict[str, Any]], output_path: Path) -> bool:
    """Render side-by-side comparison figures for docs/reports."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception:
        return False

    # Configure CJK-safe sans-serif fallback on macOS/Linux without failing if absent.
    plt.rcParams["font.sans-serif"] = ["PingFang SC", "Hiragino Sans GB", "Arial Unicode MS", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False
    plt.rcParams.update({
        "font.size": 9,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "figure.facecolor": "white",
        "savefig.facecolor": "white",
    })

    matched = [c for c in cohorts if c["cohort"].startswith("matched_holdout_")]
    batch = [c for c in cohorts if c["cohort"] in ("rule_template_baseline_200", "agent_fallback_200", "corpus_reference_300")]
    selected = matched if matched else batch
    if not selected:
        return False

    fig, axes = plt.subplots(2, 2, figsize=(11.5, 7.2), layout="constrained")
    label_map = {
        "rule_template_baseline_200": "规则模板 (200)",
        "agent_fallback_200": "Agent兜底 (200)",
        "corpus_reference_300": "12句型语料 (300)",
        "matched_holdout_fixed": "Fixed (留出8)",
        "matched_holdout_adaptive": "Adaptive (留出8)",
        "matched_holdout_budgeted": "Budgeted (留出8)",
        "dev_budgeted": "Dev Budgeted",
        "holdout_budgeted": "Holdout Budgeted",
    }

    plot_rows = batch + matched if (batch and matched) else selected
    names = [label_map.get(c["cohort"], c["cohort"]) for c in plot_rows]
    colors = ["#97a1b9" if ("baseline" in c["cohort"] or "fixed" in c["cohort"]) else ("#8d7be8" if "adaptive" in c["cohort"] or "fallback" in c["cohort"] else ("#f59e0b" if "corpus" in c["cohort"] else "#48ae9a")) for c in plot_rows]

    specs = [
        ("Distinct-2 词汇多样性", [c["content_diversity"]["distinct_2"] for c in plot_rows], 1.0),
        ("表达视角归一化熵", [c["expression_angles"]["angle_normalized_entropy"] for c in plot_rows], 1.0),
        ("首4字不重复率 (%)", [c["content_diversity"]["opening_prefix_unique_ratio"] * 100 for c in plot_rows], 112.0),
        ("模板套话命中率 (%) [越低越好]", [c["content_diversity"]["cliche_template_rate"] * 100 for c in plot_rows], 112.0),
    ]
    for ax, (title, vals, ylim) in zip(axes.flat, specs):
        bars = ax.bar(range(len(names)), vals, color=colors, width=0.58)
        ax.set_xticks(range(len(names)))
        ax.set_xticklabels(names, rotation=20, ha="right", fontsize=8)
        ax.set_ylim(0, ylim)
        ax.set_title(title, fontweight="bold")
        for bar, v in zip(bars, vals):
            fmt = f"{v:.1f}%" if "%" in title else f"{v:.3f}"
            ax.annotate(fmt, (bar.get_x() + bar.get_width() / 2, v), xytext=(0, 3), textcoords="offset points", ha="center", fontsize=8)

    fig.suptitle("生成侧内容多样性、表达视角与模板化对比", fontsize=12, fontweight="bold")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=170)
    plt.close(fig)
    return True


def build_markdown_report(cohorts: list[dict[str, Any]]) -> str:
    lines = [
        "# 生成侧多样性、随机探索与个性化相关性评测报告",
        "",
        "依据 `rec_copy_diversity_eval.py` 对本地各生成批次执行确定性指标核验（严格区分合成基线、参考语料与真实留出 Harness 轨迹，不混同样本分母）。",
        "",
        "## 1. 内容多样化与表达视角汇总",
        "",
        "| 批次 (Cohort) | 文案数 | 唯一文案率 | Distinct-1 | Distinct-2 | 首4字不重复率 | 两两Bigram重复 | 模板套话率 | 视角覆盖数 | 视角归一化熵 | 多视角占比 | 用户证据占比 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for c in cohorts:
        cd = c["content_diversity"]
        ea = c["expression_angles"]
        lines.append(
            f"| `{c['cohort']}` | {c['rec_count']} | {_pct(cd['unique_reason_ratio'])} | "
            f"{_num(cd['distinct_1'], 3)} | {_num(cd['distinct_2'], 3)} | {_pct(cd['opening_prefix_unique_ratio'])} | "
            f"{_num(cd['mean_pairwise_jaccard_bigram'], 4)} | {_pct(cd['cliche_template_rate'])} | "
            f"{ea['active_angle_count']}/{ea['total_angle_types']} | {_num(ea['angle_normalized_entropy'], 3)} | "
            f"{_pct(ea['multi_angle_rate'])} | {_pct(ea['user_evidence_usage_rate'])} |"
        )

    rel_cohorts = [c for c in cohorts if c["personalization"]["known_user_rec_count"] > 0]
    lines.extend([
        "",
        "## 2. 随机探索与个性化相关性汇总",
        "",
        "| 批次 (Cohort) | 已知用户推荐数 | 商品去重数 (库覆盖率) | 一级类目覆盖 (熵bits) | 跨类探索率 | 相容探索占比 | 列表内类目多样性(ILD) | 相对Fixed新颖率 | 类目偏好命中 | 场景标签命中 | 意图/反馈信号命中 (分母) | 用户相关性均分 | 个性化线索文案占比 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for c in rel_cohorts:
        ex = c["exploration"]
        pe = c["personalization"]
        sig = f"{_pct(pe['feedback_or_cart_alignment_rate'])} ({pe['signal_eligible_count']})" if pe["signal_eligible_count"] else "-"
        lines.append(
            f"| `{c['cohort']}` | {pe['known_user_rec_count']} | {ex['unique_item_count']} ({_pct(ex['catalog_item_coverage_rate'])}) | "
            f"{ex['category_l1_covered']} ({_num(ex['category_l1_entropy_bits'], 2)}) | {_pct(ex['cross_category_exploration_rate'])} | "
            f"{_pct(ex['compatible_exploration_among_cross_rate'])} | {_num(ex['intra_list_category_diversity'], 3)} | "
            f"{_pct(ex['novelty_vs_baseline_rate'])} | {_pct(pe['category_pref_match_rate'])} | "
            f"{_pct(pe['scene_tag_match_rate'])} | {sig} | {_num(pe['mean_user_relevance_score'], 2)} | {_pct(pe['personalized_copy_rate'])} |"
        )

    lines.extend([
        "",
        "## 3. 表达视角命中明细",
        "",
        "| 批次 (Cohort) | " + " | ".join(ANGLE_LABELS[k] for k in ANGLE_KEYS) + " |",
        "| --- | " + " | ".join("---:" for _ in ANGLE_KEYS) + " |",
    ])
    for c in cohorts:
        rates = c["expression_angles"]["rates"]
        lines.append(
            f"| `{c['cohort']}` | " + " | ".join(_pct(rates[k]) for k in ANGLE_KEYS) + " |"
        )
    lines.append("")
    return "\n".join(lines)


def write_csv_summary(cohorts: list[dict[str, Any]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "cohort",
        "rec_count",
        "task_count",
        "mean_char_length",
        "gate0_pass_rate",
        "unique_reason_ratio",
        "distinct_1",
        "distinct_2",
        "distinct_3",
        "opening_prefix_unique_ratio",
        "first_clause_unique_ratio",
        "mean_pairwise_jaccard_bigram",
        "cliche_template_rate",
        "active_angle_count",
        "angle_normalized_entropy",
        "multi_angle_rate",
        "user_evidence_usage_rate",
        "unique_item_count",
        "catalog_item_coverage_rate",
        "category_l1_covered",
        "category_l1_entropy_bits",
        "cross_category_exploration_rate",
        "compatible_exploration_among_cross_rate",
        "intra_list_category_diversity",
        "novelty_vs_baseline_rate",
        "known_user_rec_count",
        "category_pref_match_rate",
        "scene_tag_match_rate",
        "signal_eligible_count",
        "feedback_or_cart_alignment_rate",
        "mean_user_relevance_score",
        "personalized_copy_rate",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for c in cohorts:
            cd, ea, ex, pe = c["content_diversity"], c["expression_angles"], c["exploration"], c["personalization"]
            writer.writerow({
                "cohort": c["cohort"],
                "rec_count": c["rec_count"],
                "task_count": c["task_count"],
                "mean_char_length": c["mean_char_length"],
                "gate0_pass_rate": c["gate0_pass_rate"],
                "unique_reason_ratio": cd["unique_reason_ratio"],
                "distinct_1": cd["distinct_1"],
                "distinct_2": cd["distinct_2"],
                "distinct_3": cd["distinct_3"],
                "opening_prefix_unique_ratio": cd["opening_prefix_unique_ratio"],
                "first_clause_unique_ratio": cd["first_clause_unique_ratio"],
                "mean_pairwise_jaccard_bigram": cd["mean_pairwise_jaccard_bigram"],
                "cliche_template_rate": cd["cliche_template_rate"],
                "active_angle_count": ea["active_angle_count"],
                "angle_normalized_entropy": ea["angle_normalized_entropy"],
                "multi_angle_rate": ea["multi_angle_rate"],
                "user_evidence_usage_rate": ea["user_evidence_usage_rate"],
                "unique_item_count": ex["unique_item_count"],
                "catalog_item_coverage_rate": ex["catalog_item_coverage_rate"],
                "category_l1_covered": ex["category_l1_covered"],
                "category_l1_entropy_bits": ex["category_l1_entropy_bits"],
                "cross_category_exploration_rate": ex["cross_category_exploration_rate"],
                "compatible_exploration_among_cross_rate": ex["compatible_exploration_among_cross_rate"],
                "intra_list_category_diversity": ex["intra_list_category_diversity"],
                "novelty_vs_baseline_rate": ex["novelty_vs_baseline_rate"],
                "known_user_rec_count": pe["known_user_rec_count"],
                "category_pref_match_rate": pe["category_pref_match_rate"],
                "scene_tag_match_rate": pe["scene_tag_match_rate"],
                "signal_eligible_count": pe["signal_eligible_count"],
                "feedback_or_cart_alignment_rate": pe["feedback_or_cart_alignment_rate"],
                "mean_user_relevance_score": pe["mean_user_relevance_score"],
                "personalized_copy_rate": pe["personalized_copy_rate"],
            })


def run_evaluation(
    *,
    output_dir: Path,
    include_local_runs: bool = True,
    export_docs: bool = False,
) -> dict[str, Any]:
    users = load_canonical_users()
    items = load_canonical_items()
    fb_index = load_positive_feedback_index()

    cohorts: list[dict[str, Any]] = []
    all_item_rows: list[dict[str, Any]] = []

    # 1. Canonical deterministic 200-user rule/template baseline
    full_candidates, _ = build_full_dataset()
    natural_rule = [row for row in full_candidates if row.get("source") == "natural"]
    rule_pairs = {(str(r["user_id"]), str(r["item_id"])) for r in natural_rule}
    cohorts.append(
        evaluate_cohort_diversity_and_relevance(
            natural_rule,
            cohort_name="rule_template_baseline_200",
            users=users,
            items=items,
            positive_feedback_index=fb_index,
        )
    )

    # 2. Local 200-row Agent fallback (if present locally)
    agent_full_path = ROOT / "reason_candidates_agent_natural.jsonl"
    if include_local_runs and agent_full_path.is_file():
        agent_rows = load_jsonl(agent_full_path)
        cohorts.append(
            evaluate_cohort_diversity_and_relevance(
                agent_rows,
                cohort_name="agent_fallback_200",
                users=users,
                items=items,
                baseline_pairs=rule_pairs,
                positive_feedback_index=fb_index,
            )
        )

    # 3. Checked-in 300-row 12-pattern reference corpus (copy/angle metrics only)
    corpus_path = ROOT / "corpus" / "exposure_reasons_300.jsonl"
    if corpus_path.is_file():
        corpus_rows = load_jsonl(corpus_path)
        cohorts.append(
            evaluate_cohort_diversity_and_relevance(
                corpus_rows,
                cohort_name="corpus_reference_300",
                users=users,
                items=items,
                positive_feedback_index=fb_index,
                check_user_item_relevance=False,
            )
        )

    # 4. Local matched-v2 and dev/holdout DeepSeek Harness runs (if present locally)
    if include_local_runs and (ROOT / "runs" / "agent-benchmark-v1" / "matched-v2").is_dir():
        fixed_recs = load_agent_traces("runs/agent-benchmark-v1/matched-v2/holdout-fixed/holdout_*/trace.json")
        fixed_pairs = {(str(r["user_id"]), str(r["item_id"])) for r in fixed_recs}
        for name, pat, base_pairs in [
            ("matched_holdout_fixed", "runs/agent-benchmark-v1/matched-v2/holdout-fixed/holdout_*/trace.json", None),
            ("matched_holdout_adaptive", "runs/agent-benchmark-v1/matched-v2/holdout-adaptive/holdout_*/trace.json", fixed_pairs),
            ("matched_holdout_budgeted", "runs/agent-benchmark-v1/matched-v2/holdout-budgeted/holdout_*/trace.json", fixed_pairs),
            ("dev_adaptive", "runs/agent-benchmark-v1/dev-adaptive/dev_*/trace.json", None),
            ("dev_budgeted", "runs/agent-benchmark-v1/dev-budgeted/dev_*/trace.json", None),
            ("holdout_budgeted", "runs/agent-benchmark-v1/holdout-budgeted/holdout_*/trace.json", fixed_pairs),
        ]:
            recs = load_agent_traces(pat)
            if recs:
                cohorts.append(
                    evaluate_cohort_diversity_and_relevance(
                        recs,
                        cohort_name=name,
                        users=users,
                        items=items,
                        baseline_pairs=base_pairs,
                        positive_feedback_index=fb_index,
                    )
                )

    summary_cohorts = []
    for c in cohorts:
        all_item_rows.extend(c.get("items", []))
        clean = {k: v for k, v in c.items() if k != "items"}
        summary_cohorts.append(clean)

    summary = {"cohorts": summary_cohorts}

    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (output_dir / "per_item_details.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in all_item_rows),
        encoding="utf-8",
    )
    write_csv_summary(summary_cohorts, output_dir / "cohort_metrics.csv")
    report_md = build_markdown_report(summary_cohorts)
    (output_dir / "report.md").write_text(report_md, encoding="utf-8")
    render_chart(summary_cohorts, output_dir / "diversity_relevance_comparison.png")

    if export_docs:
        assets_dir = ROOT / "docs" / "assets" / "generation-diversity"
        assets_dir.mkdir(parents=True, exist_ok=True)
        (assets_dir / "summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        render_chart(summary_cohorts, assets_dir / "diversity-relevance-comparison.png")

    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=ROOT / "runs" / "generation-diversity-relevance-20261125",
    )
    parser.add_argument("--no-local-runs", action="store_true")
    parser.add_argument("--export-docs", action="store_true")
    args = parser.parse_args()
    summary = run_evaluation(
        output_dir=args.output_dir,
        include_local_runs=not args.no_local_runs,
        export_docs=args.export_docs,
    )
    print(json.dumps({
        "output_dir": str(args.output_dir),
        "cohorts": [
            {
                "cohort": c["cohort"],
                "rec_count": c["rec_count"],
                "unique_reason_ratio": c["content_diversity"]["unique_reason_ratio"],
                "distinct_2": c["content_diversity"]["distinct_2"],
                "angle_normalized_entropy": c["expression_angles"]["angle_normalized_entropy"],
                "cliche_template_rate": c["content_diversity"]["cliche_template_rate"],
                "cross_category_exploration_rate": c["exploration"]["cross_category_exploration_rate"],
                "intra_list_category_diversity": c["exploration"]["intra_list_category_diversity"],
                "mean_user_relevance_score": c["personalization"]["mean_user_relevance_score"],
            }
            for c in summary["cohorts"]
        ],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
