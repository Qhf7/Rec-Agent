# 文案多维质量、多样性、探索性与个性化相关性评测

本页记录曝光理由评测的两套自动化体系，分别覆盖 **合规与多维文案质量准入（Gate 0–4）** 与 **生成侧内容多样性、表达视角、随机探索及个性化相关性**。所有结果均来自合成基准与隔离留出轨迹，不直接等同线上生产转化率。

## 1. 多维文案质量评测协议与改写闭环（`rec-copy-eval-v1`）

在双题审核协议（`jev-questions-v4-two`）基础上，[rec_copy_eval_protocol.py](../rec_copy_eval_protocol.py) 将准入流程细化为五关确定性门槛：

- **Gate 0（确定性规则校验）**：汉字长度上限（≤20）、参数/数量禁用（保留“第一”等序数例外）、异常标点与未闭合中文括号校验、Prompt 注入模式预警、`2–6` 条合法白名单 `evidence_fields` 路径校验。
- **Gate 1（事实忠实度 `fact_grounding`）**：4 档事实依据分类，存在 `hallucinated_or_contradict` 或 `insufficient_facts` 时严格阻断自动曝光。
- **Gate 2（合规风控 `compliance_risk`）**：7 类广告合规分型，覆盖绝对化用语、功效/医疗暗示、价格误导、缺少 AI 披露等；其中 `efficacy_or_medical_claim` 与 `prompt_injection_or_illegal` 触发 `block`。
- **Gate 3（正交质量三维评分）**：按精确 `Decimal` 加权计算综合分 `quality_score = 0.40 × 与商品具体卖点相关性(dim_specificity) + 0.30 × 流畅自然度(dim_fluency) + 0.30 × 吸引力与场景相关性(dim_persuasiveness)`。
- **Gate 4（确定性裁决）**：保持 `quality_score > 50` 准入阈值，低于或等于 `50` 分进入 `rewrite` 闭环改写。

### 复现命令

```bash
python3 scripts/run_rec_copy_evaluation.py --dataset all --evaluator both --output-dir runs/rec-copy-eval-full-20261125
python3 scripts/rewrite_and_reeval.py --eval-results runs/rec-copy-eval-full-20261125/results.jsonl --output-dir runs/rec-copy-eval-rewrite-20261125
```

### 实测摘要（[summary.json](assets/rec-copy-eval/summary.json)）

| 实验集合 | 样本 / 配对规模 | 核心结论 |
| --- | --- | --- |
| 全量 59 条多维对照 | 59 条 × 双评审（Jev 59/59 成功，DeepSeek 53/59 成功、6 次接口报错） | 合规风险识别一致率 **100.0%（κ=1.0）**；事实忠实度一致率 **92.5%（κ=0.7188）**；质量分 Spearman **ρ=0.7893**；Jev P95 延迟 **1,672.5ms** 对比 DeepSeek **19,780.6ms** |
| 8 条广告法律控制对照 | 8 条 × 双评审（16/16 全成功） | 事实、合规风险与最终处置三项一致率均达 **100.0%（κ=1.0）** |
| 低分文案改写与 Jev 复评闭环 | 21 条目标改写（17 条成功，4 条 DeepSeek JSON 失败） | Jev 平均质量分由 **45.90 → 61.67（+15.77）**；曝光准入率由 **0/17（0.0%）→ 15/17（88.2%）**（另 1 条触发医疗功效拦截、1 条 47.2 分仍待改写） |

---

## 2. 生成侧多样性、随机探索与个性化相关性评测

为弥补仅看单条合规分无法衡量生成同质化的问题，[rec_copy_diversity_eval.py](../rec_copy_diversity_eval.py) 与 [run_generation_diversity_relevance_eval.py](../scripts/run_generation_diversity_relevance_eval.py) 从四个正交维度实施自动化量化：

1. **内容字面与 N-gram 多样性**：`unique_reason_ratio`（唯一文案率）、`Distinct-1/2/3`、首 4 字不重复率、首分句不重复率、两两 Bigram Jaccard 重复度、固定模板/套话命中率。
2. **表达视角多样性与证据分布**：6 类视角分类器（场景锚点、人群点名、规格材质、功能卖点、互动提问、促销价值），统计激活视角数、Shannon 归一化熵（`∈ [0, 1]`）、多视角融合占比、以及 `users.*` / `time_context.*` 证据使用率。
3. **随机探索与类目扩散能力**：全库在售商品覆盖率、一级类目覆盖数与熵（bits）、列表内类目多样性（ILD）、超出用户显式偏好类目的**跨类探索率**及其中仍契合用户标签/生活阶段的**相容探索占比**、以及相对 `fixed` 基线的新颖发现率。
4. **个性化用户相关性**：基于 `data/raw/users.csv`、`data/raw/items.csv` 与 `data/recommendation_feedback_history.csv` 核验类目偏好命中、用户标签/生活阶段场景命中、加购/搜索/点击正反馈信号对齐与 `0–100` 综合相关性得分。

### 复现命令

```bash
# 仅跑仓库自带规范数据集（规则模板基线 + 300 句型语料）
python3 scripts/run_generation_diversity_relevance_eval.py --no-local-runs

# 同步评估本地 runs/agent-benchmark-v1/ 真实轨迹并导出 docs 聚合产物
python3 scripts/run_generation_diversity_relevance_eval.py --export-docs
```

### 同源对比结果（[summary.json](assets/generation-diversity/summary.json)）

![生成侧内容多样性、表达视角与模板化对比](assets/generation-diversity/diversity-relevance-comparison.png)

| 批次 | 样本数 | 唯一文案率 | Distinct-2 | 首4字不重复率 | 模板套话率 | 视角归一化熵 | 跨类探索率 (相容占比) | 列表内类目多样性 (ILD) | 意图/反馈对齐率 | 用户相关性均分 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `rule_template_baseline_200` | 200 | 52.0% | 0.223 | 50.0% | 100.0% | 0.594 | 0.0% (-) | - | 60.5% | 78.60 |
| `agent_fallback_200` | 200 | 100.0% | 0.373 | 63.5% | 0.5% | 0.753 | - | - | - | - |
| `corpus_reference_300` | 300 | 100.0% | 0.640 | 96.3% | 0.3% | 0.912 | - | - | - | - |
| `matched_holdout_fixed` | 9 | 100.0% | 0.725 | 66.7% | 22.2% | 0.748 | 0.0% (-) | 0.333 | 44.4% | 68.89 |
| `matched_holdout_adaptive` | 12 | 100.0% | **0.961** | **100.0%** | **0.0%** | 0.693 | 8.3% (100.0%) | **1.000** | 91.7% | **84.17** |
| `matched_holdout_budgeted` | 16 | 93.8% | 0.833 | 93.8% | **0.0%** | **0.774** | **12.5%** (100.0%) | 0.889 | **100.0%** | 82.50 |
| `holdout_budgeted` | 18 | 94.4% | 0.785 | 94.4% | **0.0%** | 0.705 | 5.6% (100.0%) | 0.833 | **100.0%** | **87.22** |

*注：`matched_holdout_*` 对应同 8 个用户隔离留出任务（7 个已知用户 + 1 个未知用户控制）。`agent_fallback_200`（`reason_candidates_agent_natural.jsonl`）与 `corpus_reference_300` 使用独立样本格式或仅作文本参考，不强行计算 `users.csv` 选品相关性。*

[返回文档目录](README.md)
