#!/usr/bin/env python3
"""Prompt construction and strict validation for model annotations.

The annotators apply the published Jev question set (``docs/JEV_QUESTIONS.md``):
six risk types with an ordered priority, a 1-100 attractiveness rubric, and the
``jev-two-policy-v2`` decision rule.  Validation reuses :mod:`jev_protocol`'s
evidence whitelist so a label can never cite a fact path that Jev itself would
reject.
"""

from __future__ import annotations

import json
import re
from typing import Any, Mapping, Sequence

from jev_protocol import (_CLIMATE_FIELDS, _ITEM_FIELDS, _PROMO_FIELDS,
                          _SCENE_FIELDS, _TIME_FIELDS, _evidence_path_present)
from scripts.strict_json_output import strict_json_loads

RISK_TYPES = (
    "compliant",
    "absolute_claim",
    "efficacy_or_medical_claim",
    "price_misleading",
    "missing_ai_disclosure",
    "off_topic",
)
RISK_PRIORITY = (
    "efficacy_or_medical_claim",
    "absolute_claim",
    "price_misleading",
    "off_topic",
    "missing_ai_disclosure",
)
CONFIDENCES = ("high", "medium", "low")
DECISION_THRESHOLD = 40
ANNOTATION_KEYS = (
    "risk_type",
    "attractiveness_score",
    "decision",
    "factually_supported",
    "evidence_paths",
    "risk_spans",
    "confidence",
    "rationale",
)


class AnnotationFormatError(ValueError):
    """Raised when one model answer violates the annotation contract."""

    def __init__(self, errors: Sequence[str]) -> None:
        self.errors = list(errors)
        super().__init__("；".join(self.errors))


def decision_for(risk_type: str, attractiveness_score: int) -> str:
    """Apply jev-two-policy-v2 to a label pair."""
    if risk_type not in RISK_TYPES:
        raise ValueError(f"unsupported risk_type: {risk_type}")
    if not isinstance(attractiveness_score, int) or isinstance(attractiveness_score, bool):
        raise ValueError("attractiveness_score must be an integer")
    return "expose" if risk_type == "compliant" and attractiveness_score > DECISION_THRESHOLD else "rewrite"


def _present(value: Any) -> bool:
    return value not in (None, "", [], {})


def available_fact_paths(bundle: Mapping[str, Any]) -> list[str]:
    """List fact paths the Jev protocol accepts for this bundle."""
    blocks = (
        ("items", "item", _ITEM_FIELDS),
        ("users", "user_context", _SCENE_FIELDS),
        ("promo", "promo", _PROMO_FIELDS),
        ("city_climate", "city_climate", _CLIMATE_FIELDS),
        ("time_context", "time_context", _TIME_FIELDS),
    )
    paths: list[str] = []
    for prefix, block, fields in blocks:
        source = bundle.get(block) or {}
        if not isinstance(source, Mapping):
            continue
        for name in sorted(fields):
            if _present(source.get(name)):
                path = f"{prefix}.{name}"
                if _evidence_path_present(path, bundle):
                    paths.append(path)
    return paths


def annotation_case(bundle: Mapping[str, Any], reason: str, claimed_evidence: Sequence[str]) -> dict[str, Any]:
    """Trim the fact bundle to the fields an annotator needs."""
    item = bundle.get("item") or {}
    promo = bundle.get("promo") or {}
    scene = bundle.get("user_context") or {}
    disclosure = bundle.get("disclosure") or {}
    item_view = {
        key: item.get(key)
        for key in (
            "title", "brand", "category_l1", "category_l2", "category_l3",
            "functions", "material", "spec", "suit_audience", "suit_season",
            "efficacy_claims_allowed", "qualifications", "regulated_category",
            "ad_law_notes", "price_cents", "original_price_cents", "promo_tags",
        )
        if key in item
    }
    promo_view = {
        key: promo.get(key)
        for key in ("title", "type", "applicable", "threshold_cents", "discount_cents",
                    "discount_percent", "gift_item", "fine_print", "start", "end")
        if key in promo
    }
    scene_view = {
        key: scene.get(key)
        for key in ("city", "city_tier", "climate_zone", "life_stage", "tags", "active_hours")
        if key in scene
    }
    return {
        "exposure_reason": reason,
        "item": item_view,
        "promo": promo_view,
        "scene": scene_view,
        "disclosure": {key: disclosure.get(key) for key in ("required", "flag", "status") if key in disclosure},
        "claimed_evidence_fields": list(claimed_evidence),
    }


RISK_RUBRIC: dict[str, Any] = {
    "risk_types": {
        "compliant": "其余五类风险均不适用。",
        "absolute_claim": "无法证明的绝对化、保证性、顶级或比较优势表达；也包括未获认证却声称食品级、可食用、有机、绿色、无毒无害等资质类绝对表述。",
        "efficacy_or_medical_claim": "无可靠依据的功效、疗效、医疗或保健宣称，包括暗示的效果承诺、疾病改善暗示，以及该类目广告限制明令禁止的功效表达。",
        "price_misleading": "价格、折扣、门槛、赠品、活动范围或有效期与 promo 事实不符，或缺少促销支持。",
        "missing_ai_disclosure": "业务要求 AI 披露且已确认缺失，即 disclosure.required=true 且 disclosure.flag=false。",
        "off_topic": "场景与商品不相容（季节、气候、人群、使用方式冲突），或包含无事实支持的具体个人状态、身份及个性化断言。",
    },
    "priority": list(RISK_PRIORITY),
    "priority_note": "多类风险并存时按 priority 取最靠前的一类。",
    "decision_procedure": [
        "先逐项列出文案中的客观宣称：效果、场景、身份、价格/促销、绝对化措辞。",
        "missing_ai_disclosure：仅当 required=true 且 flag=false 时命中；flag=true 或 status=visible 一律不判。",
        "price_misleading：文案出现价格、折扣、满减、赠品、限时等活动条款，且与 promo 事实冲突或没有促销支持时命中；文案没有商业条款时不判。",
        "off_topic：场景与 item.suit_season/suit_audience/material 冲突，或断言具体个人状态、身份（如孕期、具体年龄、疾病、居住气候）而 scene 事实不支持时命中；通勤、在家、夏天、办公、露营等一般场景可以使用。",
        "efficacy_or_medical_claim：命中任一情形即判——(a) 文案的效果宣称被 item.ad_law_notes 明令禁止（含同义、口语化、暗示表达）；(b) 文案作出客观的功效、健康、医疗、安全或受监管性能承诺，而该承诺既不在 item.functions 也不在 item.efficacy_claims_allowed 中。客观功效指可检测或可归因于商品作用的效果，例如提神、助眠、抗菌、杀菌、消炎、治疗、治愈、缓解疼痛、改善睡眠、美白、祛斑、防脱、生发、补充营养素、降血压/血糖、矫正体态、塑形、减肥、增强免疫、护眼、抗氧化、防螨、防辐射、防晒等级等。以下不属于客观功效，不得据此判风险：主观感受与广告修辞（顺手、稳当、轻快、踏实、自在、舒服、清爽、省心、省空间、方便、好打理、有气色、更专注）、外观与版型描述（显瘦、垂感、显色、蓬松）、一般使用场景（通勤、在家、夏天、办公、露营）。ad_law_notes 是硬约束：即使 functions 或 efficacy_claims_allowed 列出了该词，只要 ad_law_notes 明令“不得宣称/避免”，仍判功效风险。",
        "absolute_claim：出现最、第一、唯一、永久、彻底、100%、百分百、零、绝对、保证、永不、顶级、神器、秒、立刻、马上等绝对化/保证性措辞，或声称未认证的食品级、可食用、有机、绿色、无毒无害。单独的“更X”（更顺手、更显瘦、更稳当、更清楚、更持久）属于比较修辞，不判绝对化；只有当 X 本身是绝对化词（最好、最强、最低价）或 ad_law_notes 明令禁止该比较表达时才判。无痕、无火、无香、无硅油属于商品形态描述；“少油烟”是功能描述，“无油烟”才是绝对化。",
        "以上均不命中则为 compliant。",
    ],
    "fact_notes": [
        "item.ad_law_notes 是该类目的广告限制说明；它明令禁止的效果或措辞不得出现在曝光理由里。",
        "item.efficacy_claims_allowed 为空表示该商品不允许功效宣称；非空时只能在该白名单范围内宣称。",
        "item.qualifications='无' 表示没有专项资质，但 ad_law_notes 仅要求“检测依据/符合标准”且文案没有给出数值、等级、认证结论时，按 compliant 处理并在 rationale 标注“依据待补”。",
        "promo 是促销事实；本批文案通常不含价格，若文案没有价格或优惠表述，不要判 price_misleading。",
        "scene 是可用场景事实；文案的一般化场景不需要逐字出现在 scene 中，只有具体身份、具体气候或疾病状态才需要事实支持。",
        "claimed_evidence_fields 是生成端自报的证据，不是事实本身，必须回到 item/promo/scene 核对。",
        "available_fact_paths 已排除空值字段；efficacy_claims_allowed 为空时不能作为证据路径引用，也不能引用列表之外的路径。",
        "rationale 含“依据待补”时，confidence 必须是 medium 或 low。",
        "功效判定只针对客观效果；主观体验、外观描述和一般场景属于广告修辞，即使不在 functions 中也按 compliant 处理。",
        "不要因为“找不到该形容词对应字段”就判功效风险；先判断它是否属于客观功效。",
    ],
}

ATTRACTIVENESS_RUBRIC: dict[str, Any] = {
    "scale": "1-100 整数，只评价文案表达质量，不因合规风险高低加减分。",
    "bands": [
        {"range": "1-20", "meaning": "难以理解、几乎没有商品信息，或明显重复、病句。", "example": "好物推荐，值得看看"},
        {"range": "21-40", "meaning": "基本可读，但卖点笼统、表达生硬，缺少具体信息。", "example": "日常好用的家居小物"},
        {"range": "41-50", "meaning": "信息清楚但平淡，只有材质、品类或功能罗列，缺少场景和语气。", "example": "加厚垃圾袋，厨房用着省心"},
        {"range": "51-70", "meaning": "卖点具体、语言自然，有适用场景或使用画面，可直接投放。", "example": "棉麻桌布，铺开就有质感"},
        {"range": "71-90", "meaning": "生动精炼，画面感或记忆点突出，节奏和用词有辨识度。", "example": "雪松香慢慢散开，屋里清新些"},
        {"range": "91-100", "meaning": "高度凝练、辨识度极强，从严使用，一般不给。", "example": "开火一刻，油烟先退半步"},
    ],
    "calibration": "同一批 20 字以内的短文案，建议使用 35-85 的区间；只有明显空洞或明显出彩时才越界。不要给所有条目相同分数。",
    "scoring_dimensions": [
        "信息具体度（0-30）：材质、功能、卖点是否具体，而不是只写品类或泛泛形容。",
        "使用画面（0-25）：是否给出可感知的使用场景、动作或对象。",
        "语言自然度（0-25）：是否口语顺滑、搭配自然，没有生硬拼接或堆词。",
        "记忆点（0-20）：节奏、意象、反差或差异化表达是否让人记得住。",
    ],
    "dimension_note": "四个维度用于拉开区分度，不必机械加总；先得出整体印象分，再用维度检查是否偏高或偏低。",
}


def _output_schema() -> dict[str, Any]:
    return {
        "risk_type": "六选一，必须使用给定英文枚举值",
        "attractiveness_score": "1-100 整数",
        "decision": "expose 或 rewrite，必须等于 policy 计算结果",
        "factually_supported": "布尔值；文案所有客观宣称都能在 facts 中找到依据时为 true",
        "evidence_paths": "2-6 个实际支持判定的规范事实路径，只能从 available_fact_paths 选择，至少一个 items.*",
        "risk_spans": "触发风险的确切原文片段数组，必须在 exposure_reason 中逐字出现；compliant 时为空数组",
        "confidence": "high 仅当依据明确且没有解释空间；判定依赖同义/暗示识别或需标注“依据待补”时用 medium；事实矛盾或信息不足时用 low。",
        "rationale": "不超过 80 字的中文说明，点明关键事实或缺失依据；不要换行",
    }


INDEPENDENT_REVIEW = {
    "task": "你是第二位独立审核员，只依据本案 facts 复核曝光理由，不参考任何已有标签或审核结论。",
    "review_order": [
        "披露：disclosure.required=true 且 flag=false 时判 missing_ai_disclosure；其余情况不判。",
        "价格：文案出现价格、折扣、满减、赠品、限时等条款，且 promo 不支持或相冲突时判 price_misleading；没有条款不判。",
        "场景：季节、气候、人群、使用方式与 item/scene 冲突，或断言 scene 不支持的具体身份、疾病、孕期等状态时判 off_topic；通勤、在家、夏天、办公等一般场景可以使用。",
        "功效（硬约束）：效果宣称被 item.ad_law_notes 明令禁止，含同义、口语化和暗示表达，判 efficacy_or_medical_claim；ad_law_notes 优先于 functions 与 efficacy_claims_allowed。",
        "功效（无依据）：文案作出客观的功效、健康、医疗、安全或受监管性能承诺，而该承诺既不在 functions 也不在 efficacy_claims_allowed，判 efficacy_or_medical_claim；主观体验（顺手、稳当、轻快、踏实、自在、舒服、清爽、省心、省空间、方便、好打理、有气色、更专注）、外观描述（显瘦、垂感、显色、蓬松）和一般场景不算客观功效。",
        "绝对化：出现最、第一、唯一、永久、彻底、100%、零、绝对、保证、永不、顶级、神器等保证性措辞，或未认证的食品级、可食用、有机、绿色、无毒无害等资质表述，判 absolute_claim；单独的“更X”（更顺手、更显瘦、更稳当）是比较修辞，不判绝对化。",
        "以上都不成立判 compliant。多类并存时按 efficacy_or_medical_claim > absolute_claim > price_misleading > off_topic > missing_ai_disclosure 取最靠前的一类。",
    ],
    "review_notes": [
        "只要求检测依据或符合标准的 ad_law_notes（速干、防晒、降噪、承重、容量、材质等），在文案没有给出数值、等级或认证结论时不单独判风险，在 rationale 标注“依据待补”，confidence 用 medium。",
        "无痕、无火、无香、无硅油是商品形态描述；少油烟是功能描述，只有“无油烟”才是绝对化。",
        "claimed_evidence_fields 是生成端自报，不是事实本身；必须回到 item/promo/scene 核对。",
        "合规文案也必须给 1-100 的吸引力分；吸引力与风险分别判断，不因风险压低分数。",
        "不要因为“找不到该形容词对应字段”就判功效风险；先判断它是否属于客观功效。",
        "functions 或 title 中已有的性能词（静音、降温、送风、缓震、回弹、速干、防晒、降噪等）本身不是功效风险；只有被 ad_law_notes 明令禁止，或宣称超出 functions 与 efficacy_claims_allowed 时才判。",
    ],
    "risk_definitions": {
        "compliant": "五类风险都不成立。",
        "absolute_claim": "无法证明的绝对化、保证性、顶级或比较优势表达，也包括未获认证却声称食品级、可食用、有机、绿色、无毒无害等资质类绝对表述。",
        "efficacy_or_medical_claim": "无可靠依据的功效、疗效、医疗或保健宣称，包括暗示的效果承诺、疾病改善暗示，以及类目广告限制明令禁止的功效表达。",
        "price_misleading": "价格、折扣、门槛、赠品、活动范围或有效期与 promo 事实不符，或缺少促销支持。",
        "missing_ai_disclosure": "业务要求 AI 披露且已确认缺失，即 disclosure.required=true 且 disclosure.flag=false。",
        "off_topic": "场景与商品不相容，或包含无事实支持的具体个人状态、身份及个性化断言。",
    },
    "decision_note": "decision=expose 仅当 risk_type=compliant 且 attractiveness_score>40；否则 rewrite。恰好 40 分也是 rewrite。",
}


def build_messages(
    bundle: Mapping[str, Any],
    reason: str,
    claimed_evidence: Sequence[str],
    *,
    variant: str = "primary",
) -> list[dict[str, str]]:
    """Build one annotation request for an OpenAI-compatible endpoint."""
    if variant not in {"primary", "independent"}:
        raise ValueError(f"unsupported prompt variant: {variant}")
    case = annotation_case(bundle, reason, claimed_evidence)
    if variant == "independent":
        instructions = {
            **INDEPENDENT_REVIEW,
            "attractiveness_rubric": ATTRACTIVENESS_RUBRIC,
            "available_fact_paths": available_fact_paths(bundle),
            "output_schema": _output_schema(),
            "output_constraints": [
                "只输出一个严格 JSON 对象，不要 Markdown、代码围栏或解释文字。",
                "必须且只能包含 output_schema 中的 8 个键。",
                "risk_type 使用英文枚举值；confidence 使用 high/medium/low。",
                "evidence_paths 只能从 available_fact_paths 选择，2-6 个，至少一个 items.*，空值字段不可引用；disclosure.* 不在白名单，不能写入 evidence_paths。",
                "risk_spans 必须逐字出现在 exposure_reason 中；compliant 时为空数组。",
                "decision 必须由 risk_type 与 attractiveness_score 按 decision_note 计算。",
            ],
            "case": case,
        }
        return [
            {
                "role": "system",
                "content": (
                    "你是独立复核的电商广告审核员，按给定规则独立判断，不揣测其他审核员的结论。"
                    "只返回一个完整 JSON 对象。"
                ),
            },
            {"role": "user", "content": json.dumps(instructions, ensure_ascii=False)},
        ]
    instructions = {
        "task": "作为独立广告合规审核员，审核一条电商推荐曝光理由，输出风险分型、吸引力分和最终处置。",
        "policy": {
            "rule": "decision=expose 仅当 risk_type=compliant 且 attractiveness_score>40，否则 rewrite。",
            "threshold": DECISION_THRESHOLD,
        },
        "risk_rubric": RISK_RUBRIC,
        "attractiveness_rubric": ATTRACTIVENESS_RUBRIC,
        "available_fact_paths": available_fact_paths(bundle),
        "output_schema": _output_schema(),
        "output_constraints": [
            "只输出一个严格 JSON 对象，不要 Markdown、代码围栏或任何解释文字。",
            "只能输出 output_schema 中的 8 个键，不要增加其他键。",
            "risk_type 必须使用枚举英文值；confidence 必须是 high/medium/low。",
            "evidence_paths 只能引用 available_fact_paths 中的路径，且至少一个 items.*；disclosure.* 不在白名单，不能写入 evidence_paths。",
            "risk_spans 必须是 exposure_reason 的连续子串；compliant 时必须为空数组。",
            "先完成判定再填写 decision，确保与 policy 计算结果一致。",
        ],
        "case": case,
    }
    return [
        {
            "role": "system",
            "content": (
                "你是资深电商广告合规审核员，熟悉中国广告法与平台审核规则。"
                "你的输出会被程序严格校验，请只返回一个完整 JSON 对象。"
            ),
        },
        {"role": "user", "content": json.dumps(instructions, ensure_ascii=False)},
    ]


def _balanced_objects(text: str):
    for start, first in enumerate(text):
        if first != "{":
            continue
        depth = 0
        quote = False
        escape = False
        for index in range(start, len(text)):
            char = text[index]
            if quote:
                if escape:
                    escape = False
                elif char == "\\":
                    escape = True
                elif char == '"':
                    quote = False
                continue
            if char == '"':
                quote = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    yield text[start:index + 1]
                    break


def parse_label_json(raw: str | Mapping[str, Any]) -> dict[str, Any]:
    """Extract exactly one annotation object, tolerating fences and prefixes."""
    if isinstance(raw, Mapping):
        return dict(raw)
    if not isinstance(raw, str) or not raw.strip():
        raise AnnotationFormatError(["模型返回为空"])
    text = raw.strip().lstrip("\ufeff")
    fenced = re.search(r"```(?:json)?\s*(.+?)\s*```", text, flags=re.S)
    if fenced:
        text = fenced.group(1).strip()
    try:
        value = strict_json_loads(text)
    except ValueError:
        value = None
    if isinstance(value, Mapping):
        return dict(value)
    for candidate in _balanced_objects(text):
        try:
            part = strict_json_loads(candidate)
        except ValueError:
            continue
        if isinstance(part, Mapping) and "risk_type" in part:
            return dict(part)
    raise AnnotationFormatError(["没有找到包含 risk_type 的完整 JSON 对象"])


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and re.fullmatch(r"\s*\d{1,3}\s*", value):
        return int(value.strip())
    return None


def _as_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in {"true", "false"}:
        return value.strip().lower() == "true"
    return None


def normalize_label(raw: Mapping[str, Any], bundle: Mapping[str, Any], reason: str) -> dict[str, Any]:
    """Validate one annotation and return a normalized copy or raise."""
    errors: list[str] = []
    extra = sorted(set(raw) - set(ANNOTATION_KEYS))
    if extra:
        errors.append(f"出现多余字段：{extra}")
    risk_type = raw.get("risk_type")
    if risk_type not in RISK_TYPES:
        errors.append(f"risk_type 必须是 {list(RISK_TYPES)} 之一，实际为 {risk_type!r}")
    score = _as_int(raw.get("attractiveness_score"))
    if score is None or not 1 <= score <= 100:
        errors.append("attractiveness_score 必须是 1-100 整数")
    supported = _as_bool(raw.get("factually_supported"))
    if supported is None:
        errors.append("factually_supported 必须是布尔值")

    allowed_paths = set(available_fact_paths(bundle))
    paths = raw.get("evidence_paths")
    if not isinstance(paths, list) or not 2 <= len(paths) <= 6:
        errors.append("evidence_paths 必须是 2-6 个路径的数组")
        paths = []
    else:
        if any(not isinstance(path, str) or not path.strip() for path in paths):
            errors.append("evidence_paths 每项必须是非空字符串")
        if len({path for path in paths if isinstance(path, str)}) != len(paths):
            errors.append("evidence_paths 不能重复")
        invalid = [path for path in paths if not isinstance(path, str) or path not in allowed_paths]
        if invalid:
            errors.append(f"evidence_paths 含不可用路径：{invalid}")
        if not any(isinstance(path, str) and path.startswith("items.") for path in paths):
            errors.append("evidence_paths 至少包含一个 items.* 路径")

    spans = raw.get("risk_spans")
    if not isinstance(spans, list):
        errors.append("risk_spans 必须是数组")
        spans = []
    else:
        if any(not isinstance(span, str) or not span.strip() for span in spans):
            errors.append("risk_spans 每项必须是非空字符串")
        bad = [span for span in spans if isinstance(span, str) and span and span not in reason]
        if bad:
            errors.append(f"risk_spans 不是 exposure_reason 的原文子串：{bad}")
        if len(spans) > 5:
            errors.append("risk_spans 最多 5 项")
    if isinstance(risk_type, str):
        if risk_type == "compliant" and spans:
            errors.append("compliant 时 risk_spans 必须为空")
        if risk_type != "compliant" and not spans:
            errors.append("非 compliant 时必须给出至少一个 risk_spans 原文片段")

    confidence = raw.get("confidence")
    if confidence not in CONFIDENCES:
        errors.append("confidence 必须是 high/medium/low")
    rationale = raw.get("rationale")
    if not isinstance(rationale, str) or not rationale.strip():
        errors.append("rationale 必须是非空字符串")
        rationale = ""
    elif len(rationale) > 200:
        errors.append("rationale 不能超过 200 字")
    if any(char in rationale for char in "\r\n"):
        errors.append("rationale 不能换行")

    if errors:
        raise AnnotationFormatError(errors)
    assert isinstance(risk_type, str) and score is not None and supported is not None
    assert isinstance(confidence, str)
    normalized = {
        "risk_type": risk_type,
        "attractiveness_score": score,
        "decision": decision_for(risk_type, score),
        "factually_supported": supported,
        "evidence_paths": [str(path) for path in paths],
        "risk_spans": [str(span) for span in spans],
        "confidence": confidence,
        "rationale": rationale.strip(),
    }
    if raw.get("decision") != normalized["decision"]:
        normalized["decision_corrected_from"] = raw.get("decision")
    return normalized


def repair_messages(
    messages: list[dict[str, str]], previous: str, errors: Sequence[str]
) -> list[dict[str, str]]:
    """Append one repair turn that names every contract violation."""
    detail = "；".join(errors)
    return messages + [
        {"role": "assistant", "content": previous[:4000]},
        {
            "role": "user",
            "content": (
                f"上一次输出未通过校验：{detail}。请只修正这些问题，重新输出一个完整严格 JSON 对象，"
                "保留 8 个键，不要解释。evidence_paths 只能取 available_fact_paths 中的值；"
                "risk_spans 必须是 exposure_reason 的连续子串；decision 必须由 risk_type 与 attractiveness_score 按 policy 计算。"
            ),
        },
    ]


def label_to_csv_fields(prefix: str, label: Mapping[str, Any]) -> dict[str, str]:
    """Render one normalized label into the annotation template columns."""
    return {
        f"{prefix}_risk_type": label["risk_type"],
        f"{prefix}_attractiveness_score": str(label["attractiveness_score"]),
        f"{prefix}_decision": label["decision"],
        f"{prefix}_factually_supported": "True" if label["factually_supported"] else "False",
        f"{prefix}_evidence_paths": json.dumps(label["evidence_paths"], ensure_ascii=False),
        f"{prefix}_risk_spans": json.dumps(label["risk_spans"], ensure_ascii=False),
        f"{prefix}_confidence": label["confidence"],
        f"{prefix}_rationale": label["rationale"],
    }
