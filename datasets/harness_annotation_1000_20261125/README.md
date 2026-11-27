# Rec-Agent 1000 条人工标注数据集

这是一批由当前推荐端 Agent Harness 生成的商品曝光理由，用于建立人工审核基准，后续评估 Jev 的风险识别、吸引力评分和最终处置。

## 数据范围

- 1000 条唯一的用户—商品曝光卡片，200 个用户各 5 条。
- 使用当前 DeepSeek Harness 配置：`deepseek-v4.1-flash-1017`。
- 8 个一级类目各 125 条。
- 历史分层：370 条有点击历史、530 条有曝光但无点击、100 条冷启动。
- 每条文案均通过严格 JSON、20 字符、无数量/规格参数、证据字段白名单校验。
- 生成阶段未调用 Jev，也没有把 Jev 结果或预期标签写入人工标注列。

## 文件

| 文件 | 用途 |
| --- | --- |
| `candidates.jsonl` | 当前 Agent Harness 的完整候选记录、商品事实、用户画像、历史摘要、证据路径和输入哈希 |
| `fact_bundles.jsonl` | 发送给独立 Jev 工作流的事实包；不包含用户点击历史 |
| `human_annotation_template.csv` | 人工标注主表，1000 行，标注字段为空 |
| `annotation_instructions.json` | 风险分类、吸引力评分和处置规则 |
| `manifest.json` | 数据版本、模型、分层统计和生成配置 |
| `requests/` | 100 个批次的 Agent Harness 请求，便于复核输入是否一致 |

## 标注流程

1. 标注者只查看 `human_annotation_template.csv` 中的商品、曝光理由、商品事实和用户上下文。
2. `risk_type` 从以下六类中选择：`compliant`、`absolute_claim`、`efficacy_or_medical_claim`、`price_misleading`、`missing_ai_disclosure`、`off_topic`。
3. `attractiveness_score` 填写 1–100 的整数，只评价广告表达，不把风险严重度当成吸引力分数。
4. 人工处置使用同一规则：风险为 `compliant` 且吸引力严格大于 40 才是 `expose`，其他情况为 `rewrite`。
5. 建议至少 20% 样本由两名标注者独立复标；分歧写入 `adjudicated_*` 列，并记录仲裁说明。

历史点击摘要用于说明推荐 Agent 的上游选品上下文；它不属于 Jev 审核输入，也不应成为人工审核商品文案的直接证据。

## 模型标注结果（2026-11-25 补充）

模板之外新增了一批由本地 Harness 配置（`deepseek-v4.1-flash-1017`）完成的参考标注，用于先建立可复算的评测基线；它仍应在对外称“金标”前做人工抽检。

| 文件 | 内容 |
| --- | --- |
| `human_annotation_completed.csv` | 1000 行完整标注表：annotator1、annotator2（20% 双标）、adjudicated 与 `annotation_status` 全部填写；末尾附 `adjudicated_evidence_paths`、`adjudicated_risk_spans`、`adjudicated_confidence`、`adjudicated_rationale` |
| `annotation_rubric.md` | 标注口径、边界案例、双标与仲裁规则、自动校验项 |
| `annotation_report.md` | 风险/吸引力分布、双标一致性（κ、MAE、Spearman）、规则筛查对照、样例与局限 |
| `annotations/annotator1.jsonl` | 主标注逐行记录，含模型、提示词哈希、尝试次数、耗时和原始回复 |
| `annotations/annotator2.jsonl` | 独立复标记录（20% 分层抽样，含全部硬性禁令行） |
| `annotations/agreed.jsonl`、`annotations/adjudicated.jsonl` | 双标一致合并记录与第三模型仲裁记录 |
| `annotations/gold_labels.jsonl`、`annotations/gold_labels.csv` | 最终参考标签，供 Jev 评测使用 |
| `annotations/annotation_metrics.json` | 机器可读指标 |

### 标注状态

- `single_annotator`：仅 annotator1 标注，直接采用（800 条）。
- `double_annotated`：双标风险类型一致，吸引力取均值（预计约 190 条）。
- `double_adjudicated`：双标风险类型分歧，由第三模型仲裁（预计 10 条左右）。
- `needs_human`：仲裁未通过，暂采用 annotator1，待人工复核（应为 0）。

### 评分 Jev

```bash
python3 scripts/score_jev_against_annotation.py \
  --gold datasets/harness_annotation_1000_20261125/annotations/gold_labels.jsonl \
  --results <jev_workflow_results.json>
```

报告六类混淆与 Macro-F1、合规二分类 P/R/F1、Cohen's κ、吸引力 MAE/RMSE/Spearman、处置准确率、高风险漏放率与合规误伤率。

### 当前校订结果

最新金标准已纳入 2026-11-27 用户人工修正。3 条儿童积木文案被确认属于合理合规宣传，标签统一为 `compliant`、处置为 `expose`，修正记录见 `annotations/user_manual_overrides_2026-11-27.jsonl`。在同一批 1,000 条 Jev 决策上重新评分后，风险准确率为 **99.9%**，高风险召回率为 **100%**，高风险漏放率为 **0%**，合规误伤率为 **0.1%**，最终处置一致率为 **97.6%**。完整报告和图表见 [JEV_USER_CORRECTED_RERUN_2026-11-27.md](JEV_USER_CORRECTED_RERUN_2026-11-27.md) 与 `user_corrected_visualizations_20261127/`。
