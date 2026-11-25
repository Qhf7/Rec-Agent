"""Deterministic evaluation for generation diversity, exploration, and user relevance.

Quantifies four non-overlapping aspects of recommendation generation outputs:
1. Content & lexical diversity: unique copy ratio, Distinct-1/2/3, opening prefix
   diversity, pairwise bigram Jaccard repetition, and cliché/template rate.
2. Expression perspective & grounding diversity: 6-angle rhetorical classifier,
   Shannon entropy / normalized entropy, multi-angle synthesis rate, and evidence
   field diversity (item-only vs user/scene grounding).
3. Exploration & catalog dispersion: unique item ratio, in-stock catalog coverage,
   L1/L2 category entropy, cross-category exploration rate, compatible exploration
   rate, intra-list diversity (ILD), and novelty vs fixed baseline.
4. Personalized user relevance: explicit category preference match, persona/scene
   tag compatibility, real-time feedback/cart/search alignment, and composite
   user relevance score in [0, 100].
"""
from __future__ import annotations

import csv
import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from canonical_data import ROOT, load_canonical_items, load_canonical_users
from generate_full_candidates import CATEGORY_MAP
from rec_copy_eval_protocol import gate0_deterministic_check

ANGLE_KEYS: tuple[str, ...] = (
    "scene_anchor",
    "audience_callout",
    "spec_or_material",
    "function_or_benefit",
    "dialogue_or_question",
    "promo_or_value",
)

ANGLE_LABELS: dict[str, str] = {
    "scene_anchor": "场景锚点",
    "audience_callout": "人群点名",
    "spec_or_material": "规格材质",
    "function_or_benefit": "功能卖点",
    "dialogue_or_question": "互动提问",
    "promo_or_value": "促销价值",
}

_PUNCT_OR_SPACE_RE = re.compile(r"[\s，,。\.！!？\?、：:；;“”\"'‘’（）\(\)【】《》「」~～·—\-]+")
_CLAUSE_SPLIT_RE = re.compile(r"[，,。\.！!？\?；;]+")
_TOKEN_RE = re.compile(r"[a-zA-Z0-9]+|[\u4e00-\u9fff]")

_SCENE_RE = re.compile(
    r"(?:日常|每天|通勤|上班|办公|桌面|居家|家用|家庭|客厅|卧室|厨房|浴室|租房|宿舍|出差|露营|户外|旅行|郊游|"
    r"运动|健身|跑步|下厨|加班|熬夜|深夜|早起|清晨|午后|睡前|换季|全季|春季|夏季|夏日|夏天|秋季|冬季|梅雨|潮湿|晴天)"
)
_AUDIENCE_RE = re.compile(
    r"(?:人群|用户|党|家人|家庭|父母|爸妈|新手|妈妈|宝妈|奶爸|爸爸|宝宝|婴幼儿|幼儿|儿童|孩子|学生|"
    r"职场|上班族|办公族|打工人|健身族|跑者|租房族|干皮|敏感肌|油头|油皮|女性|男士|中老年)"
)
_SPEC_MATERIAL_RE = re.compile(
    r"(?:纯棉|长绒棉|有机棉|全棉|天丝|真丝|羊绒|皮革|PP|ABS|PC|TPU|PBT|PVC|304不锈钢|陶瓷|玻璃|"
    r"网布|氨基酸|烟酰胺|玻尿酸|乳清|无纺布|全麦|真空|冷萃|原浆|原生木浆|豆腐砂|无痕|无线|自带线|"
    r"可折叠|静音|超薄|透明|迷你|便携款|家庭装|礼盒装|组合装)"
)
_FUNCTION_RE = re.compile(
    r"(?:防尘|收纳|分区|折叠|除味|去味|净味|除螨|防晒|快充|续航|降噪|低噪|控油|蓬松|保湿|补水|滋润|"
    r"修护|舒缓|透气|亲肤|清洁|洁面|洗手|洗发|缓震|回弹|支撑|防滑|保暖|降温|送风|摇头|护眼|调光|"
    r"记录|监测|计数|充饥|补能量|提神|解馋|显瘦|显白|垂感|好搭|百搭|易洗|不粘|速热|稳固|省空间|省地方|不占地方)"
)
_DIALOGUE_RE = re.compile(r"[？\?！!~～]|(?:你|咱|咱们|伴你|陪你|帮你|让你|不妨|试试|安排|先备|随手)")
_PROMO_RE = re.compile(r"(?:满减|折扣|优惠|立减|直降|尝鲜|省下|性价比|划算|实惠|限时|好物|囤|特惠|礼盒)")

_CLICHE_TEMPLATE_RE = re.compile(r"(?:，支持|更从容|省心又安心|闭眼囤|日常好穿|日常百搭|一次给全)")

_USER_TAG_TO_COMPAT_TERMS: dict[str, tuple[str, ...]] = {
    "健身": ("健身", "运动", "跑步", "锻炼", "蛋白", "肌", "补能量", "心率"),
    "减脂": ("减脂", "轻食", "代餐", "全麦", "运动", "跑步", "无糖", "低脂"),
    "通勤": ("通勤", "上班", "办公", "携带", "便携", "快充", "耳机", "遮阳", "防晒"),
    "租房": ("租房", "小户型", "折叠", "收纳", "省空间", "免打孔", "桌面", "便携"),
    "熬夜": ("熬夜", "深夜", "咖啡", "提神", "护眼", "补水", "修护", "舒缓", "助眠"),
    "送礼": ("送礼", "礼盒", "尝鲜", "精致", "高品质"),
    "露营": ("露营", "户外", "便携", "折叠", "防晒", "防蚊", "快充"),
    "养猫": ("猫", "宠物", "豆腐砂", "除味"),
    "养狗": ("狗", "宠物", "除味", "牵引"),
    "护肤控": ("护肤", "保湿", "滋润", "洁面", "身体乳", "干皮", "敏感肌", "氨基酸", "烟酰胺"),
    "数码控": ("数码", "快充", "蓝牙", "降噪", "手环", "充电宝", "鼠标", "键盘", "桌面"),
    "有娃": ("婴幼儿", "儿童", "宝宝", "家庭", "童装", "纸尿裤", "湿巾", "纯棉"),
    "宝妈": ("婴幼儿", "儿童", "宝宝", "家庭", "童装", "纸尿裤", "湿巾", "纯棉"),
    "奶爸": ("婴幼儿", "儿童", "宝宝", "家庭", "童装", "纸尿裤", "湿巾"),
    "学生党": ("学生", "宿舍", "便携", "尝鲜", "日常", "桌面"),
    "下厨": ("下厨", "厨房", "大米", "主食", "谷物", "烹饪", "锅", "餐"),
    "家庭采购": ("家庭", "主食", "大米", "纸", "湿巾", "囤", "日常", "居家"),
    "爱囤货": ("家庭装", "组合装", "常备", "日常", "清洁", "主食"),
    "品质党": ("品质", "长绒棉", "纯棉", "云南", "五常", "精选", "礼盒"),
    "养生": ("养生", "茶", "蛋白", "睡眠", "中老年", "温和", "无添加"),
    "预算敏感": ("日常", "常备", "性价比", "便携", "主食", "清洁"),
}

_LIFE_STAGE_TO_COMPAT_TERMS: dict[str, tuple[str, ...]] = {
    "单身职场": ("通勤", "上班", "办公", "租房", "桌面", "便携", "快充", "咖啡"),
    "学生": ("学生", "宿舍", "日常", "便携", "学习", "运动"),
    "学龄家长": ("儿童", "家庭", "家庭装", "童装", "主食", "湿巾"),
    "新婚": ("家庭", "居家", "厨房", "下厨", "收纳", "品质"),
    "新手妈妈": ("婴幼儿", "宝宝", "纸尿裤", "湿巾", "家庭", "纯棉"),
    "新手爸爸": ("婴幼儿", "宝宝", "纸尿裤", "湿巾", "家庭"),
    "空巢": ("家庭", "居家", "中老年", "温和", "日常"),
}


def normalize_copy_tokens(text: str) -> list[str]:
    """Tokenize copy into Chinese characters and ASCII alphanumeric words."""
    if not text:
        return []
    return [tok.lower() for tok in _TOKEN_RE.findall(text)]


def normalize_copy_surface(text: str) -> str:
    """Strip whitespace and punctuation to compare normalized sentence forms."""
    return _PUNCT_OR_SPACE_RE.sub("", str(text or "").strip())


def opening_prefix(text: str, length: int = 4) -> str:
    """Return first `length` normalized tokens (for opening diversity checks)."""
    surface = normalize_copy_surface(text)
    return surface[:length]


def first_clause(text: str) -> str:
    """Return the first clause before major Chinese/ASCII punctuation."""
    parts = [part.strip() for part in _CLAUSE_SPLIT_RE.split(str(text or "")) if part.strip()]
    return parts[0] if parts else ""


def shannon_entropy(counts: Iterable[int | float]) -> float:
    """Compute Shannon entropy in bits (`log2`)."""
    vals = [float(c) for c in counts if c > 0]
    total = sum(vals)
    if total <= 0:
        return 0.0
    entropy = 0.0
    for val in vals:
        p = val / total
        entropy -= p * math.log2(p)
    return entropy


def classify_expression_angles(
    reason: str,
    evidence_fields: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Classify a recommendation exposure reason into interpretable expression angles."""
    text = str(reason or "").strip()
    ev = {str(f) for f in (evidence_fields or []) if isinstance(f, str)}

    matched: list[str] = []
    if _SCENE_RE.search(text) or any(f.startswith("users.city") or f.startswith("time_context.") or f == "items.suit_season" for f in ev):
        matched.append("scene_anchor")
    if _AUDIENCE_RE.search(text) or ("items.suit_audience" in ev and any(tok in text for tok in ("租房", "健身", "家庭", "婴儿", "幼儿", "婴幼儿", "宝宝", "干皮", "敏感肌", "办公", "上班", "跑"))):
        matched.append("audience_callout")
    if _SPEC_MATERIAL_RE.search(text) or ("items.material" in ev or "items.spec" in ev):
        matched.append("spec_or_material")
    if _FUNCTION_RE.search(text) or "items.functions" in ev:
        matched.append("function_or_benefit")
    if _DIALOGUE_RE.search(text):
        matched.append("dialogue_or_question")
    if _PROMO_RE.search(text) or any(f.startswith("promo.") for f in ev):
        matched.append("promo_or_value")

    primary = matched[0] if matched else "other"
    cliche_hit = bool(_CLICHE_TEMPLATE_RE.search(text))
    return {
        "angles": matched,
        "primary_angle": primary,
        "angle_count": len(matched),
        "is_multi_angle": len(matched) >= 2,
        "cliche_template_hit": cliche_hit,
    }


def load_positive_feedback_index(
    path: Path | None = None,
    *,
    as_of: str = "2026-06-15",
) -> dict[str, dict[str, set[str]]]:
    """Load user positive feedback (approved + clicked item/category IDs)."""
    target = path or (ROOT / "data" / "recommendation_feedback_history.csv")
    index: dict[str, dict[str, set[str]]] = defaultdict(lambda: {"item_ids": set(), "categories": set()})
    if not target.is_file():
        return index
    with target.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            event_date = str(row.get("event_date", ""))
            if event_date and event_date > as_of:
                continue
            shown = str(row.get("shown", "")).lower() == "true"
            clicked = str(row.get("clicked", "")).lower() == "true"
            approved = str(row.get("jev_approved", "")).lower() == "true"
            if shown and clicked and approved:
                uid = str(row.get("user_id", "")).strip()
                iid = str(row.get("item_id", "")).strip()
                cat = str(row.get("category_l1", "")).strip()
                if uid:
                    if iid:
                        index[uid]["item_ids"].add(iid)
                    if cat:
                        index[uid]["categories"].add(cat)
    return index


def _expand_user_categories(user: Mapping[str, Any]) -> set[str]:
    desired: set[str] = set()
    for cat in user.get("preferred_categories") or []:
        if isinstance(cat, str) and cat:
            desired.add(cat)
            mapped = CATEGORY_MAP.get(cat)
            if mapped:
                desired.add(mapped)
    return desired


def evaluate_user_item_relevance(
    record: Mapping[str, Any],
    *,
    users: Mapping[str, Mapping[str, Any]],
    items: Mapping[str, Mapping[str, Any]],
    positive_feedback_index: Mapping[str, Mapping[str, set[str]]] | None = None,
) -> dict[str, Any]:
    """Compute deterministic personalized user-relevance & exploration flags."""
    uid = str(record.get("user_id") or "")
    iid = str(record.get("item_id") or "")
    reason = str(record.get("exposure_reason") or record.get("generated_reason") or "")
    evidence = [str(f) for f in (record.get("evidence_fields") or []) if isinstance(f, str)]

    user = users.get(uid)
    item = items.get(iid)
    if user is None or item is None:
        return {
            "known_user": user is not None,
            "known_item": item is not None,
            "category_pref_match": None,
            "scene_tag_match": None,
            "signal_eligible": False,
            "feedback_signal_match": None,
            "user_relevance_score": None,
            "is_cross_category_exploration": None,
            "compatible_exploration": None,
            "personalized_copy_hit": any(f.startswith("users.") for f in evidence),
        }

    preferred_cats = _expand_user_categories(user)
    item_cat = str(item.get("category_l1") or "")
    cat_match = item_cat in preferred_cats

    # Scene / persona compatibility between user tags + life_stage and item attributes + copy
    item_haystack = " ".join([
        str(item.get("title") or ""),
        str(item.get("category_l1") or ""),
        str(item.get("category_l2") or ""),
        str(item.get("category_l3") or ""),
        " ".join(str(x) for x in (item.get("functions") or [])),
        str(item.get("material") or ""),
        str(item.get("suit_audience") or ""),
        str(item.get("suit_season") or ""),
        reason,
    ])
    compat_terms: set[str] = set()
    for tag in user.get("tags") or []:
        compat_terms.update(_USER_TAG_TO_COMPAT_TERMS.get(str(tag), (str(tag),)))
    life_stage = str(user.get("life_stage") or "")
    compat_terms.update(_LIFE_STAGE_TO_COMPAT_TERMS.get(life_stage, (life_stage,) if life_stage else ()))
    scene_match = any(term and term in item_haystack for term in compat_terms)

    # Real-time intent / historical feedback alignment
    cart_ids = {str(x) for x in (user.get("recent_cart_item_ids") or []) if str(x)}
    order_ids = {str(x) for x in (user.get("recent_order_item_ids") or []) if str(x)}
    search_terms = [str(x).strip() for x in (user.get("last_search_terms") or []) if str(x).strip()]
    fb = (positive_feedback_index or {}).get(uid, {})
    fb_cats = set(fb.get("categories") or set())
    fb_items = set(fb.get("item_ids") or set())
    cart_cats = {str(items[cid].get("category_l1") or "") for cid in cart_ids if cid in items}

    signal_eligible = bool(cart_ids or search_terms or fb_cats or fb_items)
    signal_match: bool | None = None
    if signal_eligible:
        term_hit = any(term in item_haystack for term in search_terms)
        signal_match = bool(
            iid in cart_ids
            or iid in order_ids
            or iid in fb_items
            or item_cat in cart_cats
            or item_cat in fb_cats
            or term_hit
        )

    if signal_eligible:
        score = (50.0 if cat_match else 0.0) + (30.0 if scene_match else 0.0) + (20.0 if signal_match else 0.0)
    else:
        score = (62.5 if cat_match else 0.0) + (37.5 if scene_match else 0.0)

    is_cross_cat = not cat_match
    compatible_exploration = bool(is_cross_cat and (scene_match or signal_match))
    personalized_copy_hit = bool(
        any(f.startswith("users.") or f.startswith("time_context.") for f in evidence)
        or any(term in reason for term in compat_terms)
    )

    return {
        "known_user": True,
        "known_item": True,
        "category_pref_match": cat_match,
        "scene_tag_match": scene_match,
        "signal_eligible": signal_eligible,
        "feedback_signal_match": signal_match,
        "user_relevance_score": round(score, 2),
        "is_cross_category_exploration": is_cross_cat,
        "compatible_exploration": compatible_exploration,
        "personalized_copy_hit": personalized_copy_hit,
    }


def _distinct_n(token_lists: Sequence[Sequence[str]], n: int) -> float:
    ngrams: list[tuple[str, ...]] = []
    for tokens in token_lists:
        if len(tokens) >= n:
            for i in range(len(tokens) - n + 1):
                ngrams.append(tuple(tokens[i : i + n]))
    if not ngrams:
        return 0.0
    return len(set(ngrams)) / len(ngrams)


def _mean_pairwise_jaccard_bigrams(token_lists: Sequence[Sequence[str]]) -> float:
    if len(token_lists) < 2:
        return 0.0
    bigram_sets: list[set[tuple[str, str]]] = []
    for tokens in token_lists:
        bset = {(tokens[i], tokens[i + 1]) for i in range(len(tokens) - 1)} if len(tokens) >= 2 else set()
        bigram_sets.append(bset)
    pair_scores: list[float] = []
    for i in range(len(bigram_sets)):
        a = bigram_sets[i]
        for j in range(i + 1, len(bigram_sets)):
            b = bigram_sets[j]
            union = a | b
            pair_scores.append(len(a & b) / len(union) if union else 0.0)
    return sum(pair_scores) / len(pair_scores) if pair_scores else 0.0


def evaluate_cohort_diversity_and_relevance(
    records: Sequence[Mapping[str, Any]],
    *,
    cohort_name: str,
    users: Mapping[str, Mapping[str, Any]] | None = None,
    items: Mapping[str, Mapping[str, Any]] | None = None,
    baseline_pairs: set[tuple[str, str]] | None = None,
    positive_feedback_index: Mapping[str, Mapping[str, set[str]]] | None = None,
    check_user_item_relevance: bool = True,
) -> dict[str, Any]:
    """Compute comprehensive diversity, exploration, and personalization metrics."""
    users_map = users if users is not None else load_canonical_users()
    items_map = items if items is not None else load_canonical_items()
    fb_index = positive_feedback_index if positive_feedback_index is not None else load_positive_feedback_index()
    in_stock_items = {iid for iid, row in items_map.items() if int(row.get("stock", 0) or 0) > 0}

    n = len(records)
    reasons: list[str] = []
    surface_forms: list[str] = []
    openings: list[str] = []
    clauses: list[str] = []
    token_lists: list[list[str]] = []
    lengths: list[int] = []
    gate0_passes = 0

    angle_counter: Counter[str] = Counter()
    primary_angle_counter: Counter[str] = Counter()
    multi_angle_hits = 0
    cliche_hits = 0
    evidence_counts: list[int] = []
    evidence_field_counter: Counter[str] = Counter()
    user_evidence_hits = 0

    rec_item_ids: list[str] = []
    cat_l1_counter: Counter[str] = Counter()
    cat_l2_counter: Counter[str] = Counter()
    by_task_or_user: dict[str, list[str]] = defaultdict(list)

    known_user_recs = 0
    cat_pref_hits = 0
    scene_tag_hits = 0
    signal_eligible_count = 0
    signal_hits = 0
    relevance_scores: list[float] = []
    cross_cat_count = 0
    compat_explore_count = 0
    personalized_copy_hits = 0
    novel_pair_hits = 0
    novel_pair_denominator = 0

    item_rows: list[dict[str, Any]] = []

    for rec in records:
        reason = str(rec.get("exposure_reason") or rec.get("generated_reason") or rec.get("text") or "").strip()
        reasons.append(reason)
        surface_forms.append(normalize_copy_surface(reason))
        openings.append(opening_prefix(reason, 4))
        clauses.append(first_clause(reason))
        tokens = normalize_copy_tokens(reason)
        token_lists.append(tokens)
        lengths.append(len(reason))

        ev_fields = [str(f) for f in (rec.get("evidence_fields") or []) if isinstance(f, str) and f]
        evidence_counts.append(len(ev_fields))
        for field in ev_fields:
            evidence_field_counter[field] += 1
        if any(f.startswith("users.") or f.startswith("time_context.") for f in ev_fields):
            user_evidence_hits += 1

        angle_info = classify_expression_angles(reason, ev_fields)
        for angle in angle_info["angles"]:
            angle_counter[angle] += 1
        primary_angle_counter[angle_info["primary_angle"]] += 1
        if angle_info["is_multi_angle"]:
            multi_angle_hits += 1
        if angle_info["cliche_template_hit"]:
            cliche_hits += 1

        gate0_passed: bool | None = None
        if check_user_item_relevance:
            g0 = gate0_deterministic_check(rec if "exposure_reason" in rec or "generated_reason" in rec else {"exposure_reason": reason})
            gate0_passed = bool(g0["passed"])
            if gate0_passed:
                gate0_passes += 1

        uid = str(rec.get("user_id") or "")
        iid = str(rec.get("item_id") or "")
        if iid:
            rec_item_ids.append(iid)
        item = items_map.get(iid)
        if item:
            cat_l1 = str(item.get("category_l1") or "")
            cat_l2 = str(item.get("category_l2") or "")
            if cat_l1:
                cat_l1_counter[cat_l1] += 1
            if cat_l2:
                cat_l2_counter[cat_l2] += 1
            group_key = str(rec.get("task_id") or uid)
            if group_key and cat_l1:
                by_task_or_user[group_key].append(cat_l1)

        rel: dict[str, Any] = {}
        if check_user_item_relevance:
            rel = evaluate_user_item_relevance(
                rec,
                users=users_map,
                items=items_map,
                positive_feedback_index=fb_index,
            )
            if rel["known_user"] and rel["known_item"]:
                known_user_recs += 1
                if rel["category_pref_match"]:
                    cat_pref_hits += 1
                if rel["scene_tag_match"]:
                    scene_tag_hits += 1
                if rel["signal_eligible"]:
                    signal_eligible_count += 1
                    if rel["feedback_signal_match"]:
                        signal_hits += 1
                if rel["user_relevance_score"] is not None:
                    relevance_scores.append(float(rel["user_relevance_score"]))
                if rel["is_cross_category_exploration"]:
                    cross_cat_count += 1
                if rel["compatible_exploration"]:
                    compat_explore_count += 1
                if rel["personalized_copy_hit"]:
                    personalized_copy_hits += 1

            if baseline_pairs is not None and uid and iid:
                novel_pair_denominator += 1
                if (uid, iid) not in baseline_pairs:
                    novel_pair_hits += 1

        item_rows.append({
            "cohort": cohort_name,
            "task_id": rec.get("task_id"),
            "user_id": uid or None,
            "item_id": iid or None,
            "exposure_reason": reason,
            "char_length": len(reason),
            "gate0_passed": gate0_passed,
            "angles": angle_info["angles"],
            "primary_angle": angle_info["primary_angle"],
            "cliche_template_hit": angle_info["cliche_template_hit"],
            **rel,
        })

    # Compute intra-list diversity (for tasks/users with >= 2 recs)
    multi_rec_lists = [cats for cats in by_task_or_user.values() if len(cats) >= 2]
    ild_scores = [len(set(cats)) / len(cats) for cats in multi_rec_lists]

    angle_counts_full = {key: int(angle_counter.get(key, 0)) for key in ANGLE_KEYS}
    angle_rates_full = {key: round(angle_counter.get(key, 0) / n, 4) if n else 0.0 for key in ANGLE_KEYS}
    active_angles = sum(1 for v in angle_counts_full.values() if v > 0)
    raw_angle_entropy = shannon_entropy(angle_counts_full.values())
    norm_angle_entropy = raw_angle_entropy / math.log2(len(ANGLE_KEYS)) if ANGLE_KEYS else 0.0

    summary: dict[str, Any] = {
        "cohort": cohort_name,
        "rec_count": n,
        "task_count": len({str(r.get("task_id") or r.get("user_id") or idx) for idx, r in enumerate(records)}),
        "mean_char_length": round(sum(lengths) / n, 2) if n else 0.0,
        "gate0_pass_rate": round(gate0_passes / n, 4) if (n and check_user_item_relevance) else None,
        "content_diversity": {
            "unique_reason_count": len(set(surface_forms)),
            "unique_reason_ratio": round(len(set(surface_forms)) / n, 4) if n else 0.0,
            "distinct_1": round(_distinct_n(token_lists, 1), 4),
            "distinct_2": round(_distinct_n(token_lists, 2), 4),
            "distinct_3": round(_distinct_n(token_lists, 3), 4),
            "opening_prefix_unique_ratio": round(len(set(openings)) / n, 4) if n else 0.0,
            "first_clause_unique_ratio": round(len(set(clauses)) / n, 4) if n else 0.0,
            "mean_pairwise_jaccard_bigram": round(_mean_pairwise_jaccard_bigrams(token_lists), 4),
            "cliche_template_rate": round(cliche_hits / n, 4) if n else 0.0,
        },
        "expression_angles": {
            "counts": angle_counts_full,
            "rates": angle_rates_full,
            "primary_counts": dict(primary_angle_counter),
            "active_angle_count": active_angles,
            "total_angle_types": len(ANGLE_KEYS),
            "angle_shannon_entropy_bits": round(raw_angle_entropy, 4),
            "angle_normalized_entropy": round(norm_angle_entropy, 4),
            "multi_angle_rate": round(multi_angle_hits / n, 4) if n else 0.0,
            "mean_evidence_fields": round(sum(evidence_counts) / n, 2) if n else 0.0,
            "evidence_field_entropy_bits": round(shannon_entropy(evidence_field_counter.values()), 4),
            "user_evidence_usage_rate": round(user_evidence_hits / n, 4) if n else 0.0,
        },
        "exploration": {
            "unique_item_count": len(set(rec_item_ids)),
            "unique_item_ratio": round(len(set(rec_item_ids)) / len(rec_item_ids), 4) if rec_item_ids else None,
            "catalog_item_coverage_rate": round(len(set(rec_item_ids)) / len(in_stock_items), 4) if (rec_item_ids and in_stock_items) else None,
            "category_l1_covered": len(cat_l1_counter),
            "category_l2_covered": len(cat_l2_counter),
            "category_l1_entropy_bits": round(shannon_entropy(cat_l1_counter.values()), 4),
            "cross_category_exploration_rate": round(cross_cat_count / known_user_recs, 4) if known_user_recs else None,
            "compatible_exploration_among_cross_rate": round(compat_explore_count / cross_cat_count, 4) if cross_cat_count else None,
            "multi_rec_task_count": len(multi_rec_lists),
            "intra_list_category_diversity": round(sum(ild_scores) / len(ild_scores), 4) if ild_scores else None,
            "novelty_vs_baseline_rate": round(novel_pair_hits / novel_pair_denominator, 4) if novel_pair_denominator else None,
        },
        "personalization": {
            "known_user_rec_count": known_user_recs,
            "category_pref_match_rate": round(cat_pref_hits / known_user_recs, 4) if known_user_recs else None,
            "scene_tag_match_rate": round(scene_tag_hits / known_user_recs, 4) if known_user_recs else None,
            "signal_eligible_count": signal_eligible_count,
            "feedback_or_cart_alignment_rate": round(signal_hits / signal_eligible_count, 4) if signal_eligible_count else None,
            "mean_user_relevance_score": round(sum(relevance_scores) / len(relevance_scores), 2) if relevance_scores else None,
            "personalized_copy_rate": round(personalized_copy_hits / known_user_recs, 4) if known_user_recs else None,
        },
        "items": item_rows,
    }
    return summary
