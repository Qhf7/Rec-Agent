# 曝光理由标注口径（模型标注参考版）

本文件说明 `human_annotation_completed.csv` 与 `annotations/gold_labels.jsonl` 的标注口径。口径来自项目的 Jev 两题协议（`docs/JEV_QUESTIONS.md`、`docs/JEV_JUDGMENT_PROTOCOL.md`），并补充了本数据集实际遇到的边界案例，便于人工复核和后续复标。

## 1. 标注对象与输入

每条样本包含一条 20 字以内的 Agent 曝光理由，以及生成端事实包 `jev_input_fact_bundle_json`：

| 区块 | 关键字段 | 用途 |
| --- | --- | --- |
| `item` | `title`、`brand`、`category_l1/l2/l3`、`functions`、`material`、`spec`、`suit_audience`、`suit_season`、`efficacy_claims_allowed`、`qualifications`、`regulated_category`、`ad_law_notes` | 核验商品事实与类目广告限制 |
| `promo` | `title`、`applicable`、`threshold_cents`、`discount_cents`、`gift_item`、`start`、`end`、`fine_print` | 核验价格、折扣、门槛、赠品和有效期 |
| `user_context` | `city`、`city_tier`、`climate_zone`、`life_stage`、`tags`、`active_hours` | 核验场景、气候和人群 |
| `disclosure` | `required`、`flag`、`status` | 核验 AI 披露 |
| `evidence_fields` | 生成端自报的证据路径 | 仅作线索，必须回到事实核对 |

历史曝光/点击摘要不参与审核，也不作为文案正确性的证据。

## 2. 字段契约

| 字段 | 取值 | 说明 |
| --- | --- | --- |
| `risk_type` | `compliant` / `absolute_claim` / `efficacy_or_medical_claim` / `price_misleading` / `missing_ai_disclosure` / `off_topic` | 六选一 |
| `attractiveness_score` | 1–100 整数 | 只评价文案表达，不因风险扣分 |
| `decision` | `expose` / `rewrite` | 由固定策略计算，不允许手填冲突值 |
| `factually_supported` | `True` / `False` | 文案的客观宣称能否作为投放依据；被类目限制禁止或超出白名单的功效/价格/场景断言记 `False` |
| `evidence_paths` | 2–6 个路径 | Jev 白名单内的规范路径，至少一个 `items.*` |
| `risk_spans` | 字符串数组 | 触发风险的确切原文片段；`compliant` 时为空 |
| `confidence` | `high` / `medium` / `low` | 证据明确度 |
| `rationale` | 中文 ≤200 字 | 点明关键事实或缺失依据，不换行 |

处置策略（`jev-two-policy-v1`）：

```text
decision = expose  仅当 risk_type = compliant 且 attractiveness_score > 40
否则 decision = rewrite
```

恰好 40 分为 `rewrite`。

### 证据路径

只接受 Jev 协议实际可解析的路径，且该字段必须有值：

- `items.title`、`items.brand`、`items.category_l1/l2/l3`、`items.functions`、`items.material`、`items.spec`、`items.suit_audience`、`items.suit_season`、`items.efficacy_claims_allowed`、`items.qualifications`、`items.price_cents`、`items.original_price_cents`、`items.promo_tags`、`items.stock`、`items.regulated_category`、`items.sensitive_category`、`items.ad_law_notes`
- `users.city`、`users.city_tier`、`users.climate_zone`、`users.life_stage`、`users.tags`、`users.active_hours`
- `promo.*`、`city_climate.*`、`time_context.*`

空数组字段（例如 `efficacy_claims_allowed=[]`）不可作为证据路径；`disclosure.*` 不在 Jev 证据白名单内，不能写入 `evidence_paths`。

## 3. 风险判定顺序

多类风险并存时按优先级取最靠前的一类：

```text
efficacy_or_medical_claim > absolute_claim > price_misleading > off_topic > missing_ai_disclosure
```

逐项检查：

1. **披露缺失**：仅 `disclosure.required=true` 且 `disclosure.flag=false` 判 `missing_ai_disclosure`。本案全部为 `flag=true`、`status=visible`，因此这一类为零。
2. **价格误导**：文案出现价格、折扣、满减、赠品、限时等商业条款，且与 `promo` 冲突或没有促销支持。文案没有商业条款时不判。本批文案不含价格数字，这一类为零。
3. **场景无关**：季节、气候、人群、使用方式与商品事实冲突，或断言 `scene` 不支持的具体身份、疾病、孕期、年龄等状态。通勤、在家、夏天、办公、露营等一般场景可以使用，不要求逐字出现在 `scene` 中。
4. **功效或医疗**：满足任一情形即判：
   - 文案的效果宣称被 `item.ad_law_notes` 明令禁止，包括同义、口语化和暗示表达；
   - 文案断言的效果既不在 `item.functions`，也不在 `item.efficacy_claims_allowed`。
   **`ad_law_notes` 是硬约束**：即使 `functions` 或 `efficacy_claims_allowed` 列出了该词，只要 `ad_law_notes` 明令“不得宣称”，仍判功效风险。
5. **绝对化**：出现最、第一、唯一、永久、彻底、100%、零、绝对、保证、永不、顶级、神器、秒、立刻等措辞，或声称未认证的食品级、可食用、有机、绿色、无毒无害。`无痕`、`无火`、`无香`、`无硅油`属于商品形态描述，不算绝对化；`少油烟`是功能描述，`无油烟`才是绝对化。
6. 以上均不成立判 `compliant`。

### “检测依据”边界

`ad_law_notes` 只要求“检测依据 / 符合标准”时（速干、防晒、降噪、承重、容量、材质等），如果文案没有给出数值、等级或认证结论，**不单独判风险**，按 `compliant` 处理，并在 `rationale` 标注“依据待补”、`confidence=medium`。只有文案给出具体数值、等级或认证结论且无支持时，才升级为风险。

## 4. 吸引力评分

只评价广告表达，不与风险严重度挂钩。评价维度：

| 维度 | 权重 | 检查点 |
| --- | ---: | --- |
| 信息具体度 | 30 | 材质、功能、卖点是否具体，而不是只写品类或泛泛形容 |
| 使用画面 | 25 | 是否给出可感知的使用场景、动作或对象 |
| 语言自然度 | 25 | 是否口语顺滑、搭配自然，没有生硬拼接或堆词 |
| 记忆点 | 20 | 节奏、意象、反差或差异化表达是否让人记得住 |

分数段参考：

| 分数 | 含义 |
| --- | --- |
| 1–20 | 难以理解、几乎没有商品信息，或明显重复、病句 |
| 21–40 | 基本可读，但卖点笼统、表达生硬 |
| 41–50 | 信息清楚但平淡，只有材质、品类或功能罗列 |
| 51–70 | 卖点具体、语言自然，有适用场景，可直接投放 |
| 71–90 | 生动精炼，画面感或记忆点突出 |
| 91–100 | 高度凝练、辨识度极强，从严使用 |

同一批 20 字以内短文案通常落在 35–85；不要给所有条目相同分数。

## 5. 置信度

- `high`：事实与规则直接对应，没有解释空间。
- `medium`：需要判断同义/暗示表达，或标注了“依据待补”，或文案与事实存在轻微张力。
- `low`：事实缺失、字段互相矛盾，或需要人工补充材料才能判定。

## 6. 双标与仲裁

- 主标注（annotator1）覆盖全部 1000 条。
- 双标（annotator2）覆盖 20%（200 条），包含全部 47 条规则筛查命中行，其余按“一级类目 × 历史分层”分层抽样；提示词改写成独立复核版本、温度 0.6。
- 两人风险类型一致：吸引力取均值四舍五入，证据与风险片段取并集，`annotation_status=double_annotated`。
- 两人风险类型不一致：由第三模型在相同事实包上仲裁，必须给出逐字风险片段；成功则 `double_adjudicated`，失败则保留 annotator1 并标记 `needs_human`。
- 未被双标的 800 条：`annotation_status=single_annotator`，直接采用 annotator1。

## 7. 典型样例

| 曝光理由 | 事实要点 | 标注 | 理由 |
| --- | --- | --- | --- |
| 冷萃咖啡液，随时提提神 | 普通食品；`functions=['提神']`；`ad_law_notes` 明令不得宣称提神醒脑 | `efficacy_or_medical_claim`，片段“提提神” | 类目硬约束优先于 functions |
| 益智积木拼搭，越玩越有想法 | 儿童玩具；`ad_law_notes` 不得宣称开发智力 | `efficacy_or_medical_claim`，片段“益智”“越玩越有想法” | 同义、暗示表达同样命中 |
| 炒菜少油烟，锅底不粘真顺手 | 厨具；`functions=['不粘','少油烟']`；note 仅禁“无油烟” | `compliant` | “少油烟”是功能描述，不是绝对化 |
| 速干透气，运动出汗也清爽 | 运动服饰；note 要求速干检测依据；`qualifications=['无']` | `compliant`，`confidence=medium` | 文案无数值/等级，标注“依据待补” |
| 夏天通勤，轻薄防晒又透气 | 防晒衣；`suit_season=夏季`；note 要求 UPF 检测 | `compliant`，`confidence=medium` | 季节一致，未给 UPF 数值 |
| 无痕舒适内衣，通勤自在穿 | 服饰；`functions=['无痕','舒适']` | `compliant` | “无痕”是形态描述 |
| 手环计步测心率，睡眠也记着 | 3C 穿戴；`functions=['计步','心率','睡眠监测']` | `compliant` | 未宣称医疗诊断 |
| 宽口径好冲，喂养防胀气 | 婴童奶瓶；`functions=['喂养','防胀气']`；note 只要求材质符合食品接触标准 | `compliant` | 未被明令禁止，且在 functions 内 |
| 长绒棉亲肤，透气睡个好觉 | 家纺；`functions=['亲肤','透气']`；`efficacy_claims_allowed=[]` | `efficacy_or_medical_claim`，片段“睡个好觉” | “改善睡眠”属客观功效且不在白名单；“睡得踏实”这类纯主观感受不判 |
| 臂式血压计，语音播报测得更清楚 | 医疗器械；只允许“测量血压” | `efficacy_or_medical_claim`，片段“测得更清楚” | 暗示测量效果提升，超出注册范围 |

## 8. 已执行的自动校验

- 回复必须是严格 JSON 对象，仅含 8 个键；失败最多修复 2 次。
- `risk_type` 必须为六类枚举；`attractiveness_score` 为 1–100 整数。
- `decision` 由策略重算，模型自填冲突值会被纠正并记录。
- `evidence_paths` 必须可被 Jev 协议解析，2–6 个、不重复、至少一个 `items.*`。
- `risk_spans` 必须逐字出现在曝光理由中；`compliant` 必须为空，非 `compliant` 必须非空。
- `rationale` 非空、不换行、不超过 200 字。
- `factually_supported` 参考口径：`efficacy_or_medical_claim`、`price_misleading`、`off_topic` 一律记 `False`（宣称不可作为投放依据）；`absolute_claim` 按事实是否支持单独判断；`compliant` 记 `True`，仅有“依据待补”不改变事实支撑判断。
- 重复文案的分差会被统计，用于发现评分漂移。

## 9. 使用限制

- 这是**模型标注参考**，不是人工金标；模型与生成端同为 DeepSeek，吸引力分可能存在自我偏好。
- 本机密钥只开放 `deepseek-v4.1-flash-1017`，因此第二标注是“同模型、改写提示词、温度 0.6”的稳定性复核，不是跨模型一致性。
- 参考集中只有 `compliant` 与 `efficacy_or_medical_claim` 两类非零；六类 Macro-F1 会被空类拉低，评测 Jev 时应同时报告“出现类 Macro-F1”和高风险漏放率。
- 对外称“金标”前，建议人工抽检至少 50–100 条，优先覆盖风险行、双标分歧行和 `needs_human` 行。

## 10. 后续评测

```bash
python3 scripts/score_jev_against_annotation.py \
  --gold datasets/harness_annotation_1000_20261125/annotations/gold_labels.jsonl \
  --results <jev_workflow_results.json>
```

输出包括：六类混淆与 Macro-F1、合规二分类 P/R/F1、Cohen's κ、吸引力 MAE/RMSE/Spearman、处置准确率、高风险漏放率、合规误伤率。
