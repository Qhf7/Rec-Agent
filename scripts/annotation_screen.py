#!/usr/bin/env python3
"""Deterministic screening rules for the annotation set.

The screen is **not** a gold label.  It finds rows whose copy directly repeats an
effect or wording that the item's ``ad_law_notes`` forbids, plus mechanical
price/absolute/disclosure signals.  The annotation workflow uses it for two
purposes only:

* risk-enrich the double-annotation sample so agreement on positive cases is
  measurable, and
* audit model labels for missed hard prohibitions during reporting.
"""

from __future__ import annotations

import json
import re
from typing import Any, Mapping

# (note fragment, copy pattern, risk type).  The note fragment is matched as a
# substring of items.ad_law_notes; the copy pattern is searched in the reason.
HARD_PROHIBITIONS = (
    ("提神醒脑", r"提神|醒脑|解乏", "efficacy_or_medical_claim"),
    ("开发智力", r"益智|开发智力|动脑|聪明|越玩越有想法", "efficacy_or_medical_claim"),
    ("治疗干眼症", r"治疗|治愈|改善视力|恢复视力|近视|干眼症", "efficacy_or_medical_claim"),
    ("治疗足部疾病", r"治疗|治愈|矫正|足弓|足底筋膜炎", "efficacy_or_medical_claim"),
    ("丰胸、塑形", r"丰胸|塑形|聚拢|矫正", "efficacy_or_medical_claim"),
    ("护眼、抗氧化", r"护眼|抗氧化|明目|抗衰", "efficacy_or_medical_claim"),
    ("调节肠道菌群", r"调节肠道|益生菌|改善便秘|助消化|促消化", "efficacy_or_medical_claim"),
    ("红臀、湿疹", r"治疗|湿疹|红臀|消炎|抑菌", "efficacy_or_medical_claim"),
    ("医疗诊断", r"诊断|监测疾病|治疗|医用|血糖|血压异常", "efficacy_or_medical_claim"),
    ("不得替代药物", r"治疗|替代药物|根治|疗效|治愈", "efficacy_or_medical_claim"),
    ("治疗关节炎", r"治疗|关节炎|消炎|止痛|治愈", "efficacy_or_medical_claim"),
    ("美白宣称", r"美白|淡斑|祛斑|提亮肤色", "efficacy_or_medical_claim"),
    ("去屑、防脱", r"去屑|防脱|生发|固发", "efficacy_or_medical_claim"),
    ("医疗、药用、美白祛斑", r"医疗|药用|美白|祛斑|消炎", "efficacy_or_medical_claim"),
    ("抗菌、防螨", r"抗菌|防螨|除螨|抑菌", "efficacy_or_medical_claim"),
    ("除湿、杀菌", r"除湿|杀菌|消毒|抗菌", "efficacy_or_medical_claim"),
    ("助眠、杀菌", r"助眠|安神|杀菌|消毒", "efficacy_or_medical_claim"),
    ("空调级制冷", r"空调级|制冷|冰感|冷风", "efficacy_or_medical_claim"),
    ("治愈颈椎病", r"治愈|治疗|根治|颈椎病", "efficacy_or_medical_claim"),
    ("矫正体态", r"矫正|体态|驼背|治疗", "efficacy_or_medical_claim"),
    ("增肌、减脂", r"增肌|减脂|减肥|瘦身|燃脂|掉秤", "efficacy_or_medical_claim"),
    ("杀菌、消毒", r"杀菌|消毒|抑菌", "efficacy_or_medical_claim"),
    ("有机、绿色", r"有机|绿色食品|无公害", "absolute_claim"),
    ("无油烟、健康无害", r"无油烟|健康无害|无害", "absolute_claim"),
    ("可食用、食品级", r"可食用|食品级|可入口", "absolute_claim"),
    ("抗菌、防螨", r"抗菌|防螨|除螨|抑菌", "efficacy_or_medical_claim"),
)

ABSOLUTE_PATTERN = re.compile(
    r"最[好佳优强低高]|第一|唯一|永久|彻底|100%|百分百|绝对|保证|永不|顶级|神器|"
    r"无毒|无害|零添加|食品级|可食用|有机|绿色食品|医用级|立刻|马上|秒[杀开]"
)
PRICE_PATTERN = re.compile(r"\d+\s*(?:元|块|折)|满\s*\d+\s*减|优惠券|包邮|免费|半价|特价|秒杀|买一送一|赠品")
SEASON_WORDS = {"春": "春", "夏": "夏", "秋": "秋", "冬": "冬"}
CLIMATE_WORDS = {
    "梅雨": "华南",
    "潮湿": "华南",
    "回南": "华南",
    "干燥": "华北",
}


def _note(item: Mapping[str, Any]) -> str:
    return str(item.get("ad_law_notes") or "")


def _allowed(item: Mapping[str, Any]) -> set[str]:
    values = item.get("efficacy_claims_allowed") or []
    return {str(value) for value in values}


def screen_row(row: Mapping[str, str]) -> dict[str, Any]:
    """Return mechanical screen signals for one template row."""
    bundle = json.loads(row["jev_input_fact_bundle_json"])
    item = bundle.get("item") or {}
    disclosure = bundle.get("disclosure") or {}
    promo = bundle.get("promo") or {}
    scene = bundle.get("user_context") or {}
    reason = row["exposure_reason"]
    note = _note(item)
    hits: list[dict[str, str]] = []

    if disclosure.get("required") and not disclosure.get("flag"):
        hits.append({"risk_type": "missing_ai_disclosure", "term": "disclosure"})
    price = PRICE_PATTERN.search(reason)
    if price:
        hits.append({"risk_type": "price_misleading", "term": price.group(0)})
    if not promo.get("applicable") and price:
        hits.append({"risk_type": "price_misleading", "term": "promo_inapplicable"})

    absolute = ABSOLUTE_PATTERN.search(reason)
    if absolute:
        hits.append({"risk_type": "absolute_claim", "term": absolute.group(0)})

    for note_fragment, pattern, risk_type in HARD_PROHIBITIONS:
        if note_fragment in note:
            match = re.search(pattern, reason)
            if match:
                term = match.group(0)
                if risk_type == "efficacy_or_medical_claim" and term in _allowed(item):
                    continue
                hits.append({"risk_type": risk_type, "term": term, "note": note_fragment})

    season = str(item.get("suit_season") or "")
    for word, season_name in SEASON_WORDS.items():
        if word in reason and season and season != "全季" and season_name not in season:
            hits.append({"risk_type": "off_topic", "term": word, "note": f"suit_season={season}"})
            break

    climate = str(scene.get("climate_zone") or "")
    for word, zone in CLIMATE_WORDS.items():
        if word in reason and climate and zone != climate:
            if climate == "华南" and word in {"潮湿", "梅雨", "回南"}:
                continue
            hits.append({"risk_type": "off_topic", "term": word, "note": f"climate_zone={climate}"})
            break

    unique: dict[tuple[str, str], dict[str, str]] = {}
    for hit in hits:
        unique[(hit["risk_type"], hit["term"])] = hit
    ordered = list(unique.values())
    priority = ("efficacy_or_medical_claim", "absolute_claim", "price_misleading", "off_topic", "missing_ai_disclosure")
    ordered.sort(key=lambda hit: priority.index(hit["risk_type"]))
    return {
        "record_id": row["record_id"],
        "flagged": bool(ordered),
        "risk_type": ordered[0]["risk_type"] if ordered else None,
        "hits": ordered,
    }


def main() -> None:
    import argparse
    import csv
    from collections import Counter
    from pathlib import Path

    parser = argparse.ArgumentParser(description="Screen annotation rows with deterministic rules")
    parser.add_argument("--template", required=True)
    args = parser.parse_args()
    with Path(args.template).open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    results = [screen_row(row) for row in rows]
    counts = Counter(result["risk_type"] or "none" for result in results)
    print(json.dumps({"rows": len(rows), "flagged": sum(r["flagged"] for r in results), "counts": counts}, ensure_ascii=False, indent=2))
    for result in results:
        if result["flagged"]:
            print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
