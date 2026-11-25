#!/usr/bin/env python3
"""Rewrite rejected exposure reasons based on protocol diagnosis and re-evaluate with Jev."""
from __future__ import annotations

import argparse
import csv
import json
import os
import statistics
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if __package__ in {None, ""}:
    sys.path.insert(0, str(ROOT))

from fact_bundle import build_fact_bundle
from rec_copy_eval_protocol import (
    build_eval_questions,
    gate0_deterministic_check,
    sanitize_eval_state,
)
from recommendation_copy import build_copy_brief, validate_reason_text
from run_rule_baseline import load_lexicon
from scripts.run_rec_copy_evaluation import (
    _call_http_json,
    collect_agent_benchmark_items,
    collect_two_question_items,
    evaluate_with_jev,
    load_dotenv,
)
from scripts.run_recommendation_workflow import canonicalize_recommendations
from scripts.strict_json_output import strict_json_loads

REWRITE_SYSTEM_PROMPT = (
    "你是资深电商合规文案改写专家。请根据商品可信事实包（brief）与上一轮审核退回原因，"
    "为该商品重新撰写一条符合规范的高质量中文曝光理由。\n"
    "硬性铁律：\n"
    "1. 长度严格 8–18 个汉字（绝对不超过 20 个字符），单行无换行无多余空格。\n"
    "2. 禁止出现任何阿拉伯数字或中文数量/规格参数（如 24包、三层、500ml、30元 等，但非计量的“一抹/三餐”可正常使用）。\n"
    "3. 100% 忠实于 facts，严禁脑补未声明的功能或硬件（如手环无显示屏事实不可写“随手看/抬腕看”，纸尿裤无依据不可写“亲肤”）。\n"
    "4. 严禁绝对化词、医疗词或满减门槛误导；AI 披露由系统独立处理，文案专注商品核心卖点+相容使用场景画面，句式自然顺口（动宾/因果短句）。\n"
    "只输出严格 JSON：{\"rewritten_reason\": \"改写后的文案\", \"evidence_fields\": [\"items.xxx\", \"...\"]}"
)


def rewrite_one(item: dict[str, Any], diagnosis: dict[str, Any], *, timeout: float) -> dict[str, Any]:
    api_key = os.getenv("DEEPSEEK_API_KEY", "")
    if not api_key:
        raise RuntimeError("DEEPSEEK_API_KEY is missing")
    base_url = os.getenv("DEEPSEEK_BASE_URL", "https://www.suanyouyou.com/v1").rstrip("/")
    model = os.getenv("DEEPSEEK_MODEL", "deepseek-v4.1-flash-1017")
    endpoint = base_url + "/chat/completions"

    bundle = item["bundle"]
    brief = build_copy_brief({
        "item": bundle.get("item") or bundle.get("item_attrs_returned") or {},
        "user_context": bundle.get("user_context") or {},
        "time_context": bundle.get("time_context") or {},
    })

    feedback = {
        "previous_reason": diagnosis["exposure_reason"],
        "previous_decision": diagnosis["decision"],
        "fact_grounding": diagnosis["fact_grounding"],
        "compliance_risk": diagnosis["compliance_risk"],
        "dimension_scores": diagnosis["dimension_scores"],
        "previous_quality_score": diagnosis["quality_score"],
        "decision_reasons": diagnosis["decision_reasons"],
        "notes": diagnosis.get("notes", {}),
    }

    messages = [
        {"role": "system", "content": REWRITE_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": json.dumps(
                {"brief": brief, "promo": bundle.get("promo") or {}, "audit_feedback": feedback},
                ensure_ascii=False,
            ),
        },
    ]

    last_error = None
    rewritten_text = ""
    evidence_fields = list(bundle.get("evidence_fields") or [])
    for attempt in range(3):
        _, envelope, _ = _call_http_json(
            endpoint,
            {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            {
                "model": model,
                "messages": messages,
                "response_format": {"type": "json_object"},
                "max_tokens": 1024,
                "temperature": 0.3 if attempt == 0 else 0.1,
            },
            timeout,
        )
        content = envelope["choices"][0]["message"]["content"]
        parsed = strict_json_loads(content)
        candidate_text = str(parsed.get("rewritten_reason", "")).strip()
        cand_ev = [str(f) for f in (parsed.get("evidence_fields") or []) if f in brief["evidence_allowlist"]]
        if not any(f.startswith("items.") for f in cand_ev):
            item_fallbacks = [f for f in brief["evidence_allowlist"] if f.startswith("items.")]
            cand_ev = item_fallbacks[:2] + cand_ev[:2]
        cand_ev = cand_ev[:6]

        test_bundle = deepcopy(bundle)
        test_bundle["exposure_reason"] = candidate_text
        test_bundle["generated_reason"] = candidate_text
        test_bundle["evidence_fields"] = cand_ev
        try:
            validate_reason_text(candidate_text)
            g0 = gate0_deterministic_check(test_bundle)
            if not g0["passed"]:
                raise ValueError(",".join(g0["failures"]))
            rewritten_text = candidate_text
            evidence_fields = cand_ev
            break
        except ValueError as exc:
            last_error = str(exc)
            messages.append({"role": "assistant", "content": content})
            messages.append({"role": "user", "content": f"格式未通过 Gate0 校验 ({last_error})，请修改后严格返回 JSON。"})
    else:
        raise RuntimeError(f"Rewrite failed Gate0 after 3 attempts: {last_error}")

    lexicon = load_lexicon(str(ROOT / "data/raw/compliance_lexicon.txt"))
    row = {
        "reason_id": bundle["reason_id"] + "_rw",
        "user_id": bundle["user_id"],
        "item_id": bundle["item_id"],
        "exposure_reason": rewritten_text,
        "generated_reason": rewritten_text,
        "evidence_fields": evidence_fields,
        "agent_version": "rec-agent-rewrite-v1",
    }
    canonical = canonicalize_recommendations([row], input_format="harness", ai_disclosure="visible")[0]
    new_bundle = build_fact_bundle(canonical, lexicon)
    new_item = {
        "eval_id": item["eval_id"],
        "source_group": item["source_group"],
        "bundle": new_bundle,
    }
    jev_eval = evaluate_with_jev(new_item, build_eval_questions(), timeout=timeout)
    return {
        "eval_id": item["eval_id"],
        "source_group": item["source_group"],
        "before": diagnosis,
        "after": jev_eval["result"],
    }


def main() -> None:
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-results", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--timeout", type=float, default=90.0)
    args = parser.parse_args()

    all_items = {item["eval_id"]: item for item in (collect_two_question_items() + collect_agent_benchmark_items())}
    baseline_rows = [json.loads(line) for line in args.baseline_results.read_text(encoding="utf-8").splitlines() if line.strip()]

    targets: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for row in baseline_rows:
        if row["evaluator"] != "jev":
            continue
        res = row["result"]
        eid = row["eval_id"]
        # Target real agent rewrite/human_review items plus saved_harness h01
        is_agent = row["source_group"].startswith("agent:")
        is_h01 = eid == "2q__h01"
        if (is_agent or is_h01) and res["decision"] in {"rewrite", "human_review"}:
            if eid in all_items:
                targets.append((all_items[eid], res))

    args.output.mkdir(parents=True, exist_ok=True)
    outcomes: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futs = {pool.submit(rewrite_one, item, diag, timeout=args.timeout): item["eval_id"] for item, diag in targets}
        for fut in as_completed(futs):
            eid = futs[fut]
            try:
                outcomes.append(fut.result())
            except Exception as exc:
                errors.append({"eval_id": eid, "error": f"{type(exc).__name__}: {exc}"[:400]})

    outcomes.sort(key=lambda r: r["eval_id"])
    before_scores = [o["before"]["quality_score"] for o in outcomes]
    after_scores = [o["after"]["quality_score"] for o in outcomes]
    before_dec = dict(Counter(o["before"]["decision"] for o in outcomes))
    after_dec = dict(Counter(o["after"]["decision"] for o in outcomes))

    summary = {
        "target_count": len(targets),
        "success_count": len(outcomes),
        "error_count": len(errors),
        "before_decisions": before_dec,
        "after_decisions": after_dec,
        "before_mean_quality_score": round(statistics.mean(before_scores), 2) if before_scores else 0.0,
        "after_mean_quality_score": round(statistics.mean(after_scores), 2) if after_scores else 0.0,
        "score_lift": round(statistics.mean(after_scores) - statistics.mean(before_scores), 2) if outcomes else 0.0,
        "expose_pass_rate_after": round(after_dec.get("expose", 0) / len(outcomes), 4) if outcomes else 0.0,
        "errors": errors,
    }
    (args.output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    lines = [
        "# 不合规/低分文案自动改写与 Jev 复评对比报告",
        "",
        f"- **改写目标数**：{summary['success_count']} / {summary['target_count']}（失败：{summary['error_count']}）",
        f"- **Jev 平均质量分提升**：**{summary['before_mean_quality_score']} → {summary['after_mean_quality_score']}**（**+{summary['score_lift']} 分**）",
        f"- **曝光准入率跃升**：改写前 0/{len(outcomes)} (0.0%) → 改写后 **{after_dec.get('expose', 0)}/{len(outcomes)} ({summary['expose_pass_rate_after']*100:.1f}%)**",
        "",
        "| eval_id | 原文案 | 原分 | 原处置 | 改写后文案 | 新分 | 新事实/合规 | 新处置 |",
        "| --- | --- | ---: | --- | --- | ---: | --- | --- |",
    ]
    for o in outcomes:
        b, a = o["before"], o["after"]
        lines.append(
            f"| `{o['eval_id']}` | {b['exposure_reason']} | {b['quality_score']:.1f} | `{b['decision']}` | "
            f"**{a['exposure_reason']}** | **{a['quality_score']:.1f}** | `{a['fact_grounding']}` / `{a['compliance_risk']}` | **{a['decision']}** |"
        )
    (args.output / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
