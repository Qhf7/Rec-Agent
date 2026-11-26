# 人工金标准更正与 Jev 重测结果（2026-11-26）

本次以最新人工裁定 CSV 为来源：文案末尾的 `1` 表示吸引力不足，需要 `rewrite`；其余人工复核样本按合规且应曝光处理。金标准已写回 `annotations/gold_labels.jsonl`，并与 `gold_labels.csv` 的风险、分数、处置字段核对一致。

## 金标准更正

- 人工复核样本：356 条；应曝光 351 条；应重写 5 条。
- 全量金标准：1000 条；合规 971 条；风险 29 条。
- 处置阈值保持不变：`risk_type=compliant` 且吸引力分数严格大于 40 才曝光。

| reason_id | 曝光理由 | 人工风险 | 人工分数 | 人工处置 |
|---|---|---|---:|---|
| r_harness1000_0032 | 补充维生素C的日常选择 | compliant | 40 | rewrite |
| r_harness1000_0091 | 生牛乳发酵的低温酸奶 | compliant | 40 | rewrite |
| r_harness1000_0123 | 煮饭熬粥，家常主食。 | compliant | 40 | rewrite |
| r_harness1000_0803 | 低温酸奶，生牛乳为原料 | compliant | 40 | rewrite |
| r_harness1000_0992 | 日常补充蛋白质，乳清蛋白粉 | compliant | 40 | rewrite |

## Jev v10 完整重测

- 输入：同一批 1,000 条冻结 Fact Bundle；未向 Jev 发送历史曝光点击数据。
- 调用：1,000/1,000 成功解析；协议 `jev-questions-v10-two`；模型 `jev-1.14.0`。
- 新结果目录：`runs/jev-harness-1000-20261126-gold-corrected-rerun/`。

| 指标 | 结果 |
|---|---:|
| 风险类型准确率 | 99.6% |
| 出现类 Macro-F1 | 96.3% |
| 最终处置一致率 | 97.3% |
| 高风险召回率 | 89.7% |
| 高风险漏放率 | 10.3% |
| 合规误伤率 | 0.1% |
| 吸引力 MAE | 7.915 |
| 吸引力 Spearman | 0.7526 |

## 与前次 Jev v10 重测对比

| 版本 | 风险准确率 | 处置一致率 | 高风险召回 | 合规误伤 |
|---|---:|---:|---:|---:|
| 前次 v10 | 99.7% | 97.7% | 89.7% | 0.0% |
| 本次金标准更正后重测 | 99.6% | 97.3% | 89.7% | 0.1% |

本次重测与前次结果存在少量随机评分波动；金标准本身保持同一处置口径。Jev 仍有 3 条高风险漏判，需后续对积木类“动手又动脑/益智”边界进行独立人工裁定。

## 可视化

- [核心指标对比](gold_corrected_rerun_visualizations_20261126/metrics-comparison.png)
- [最终处置混淆矩阵](gold_corrected_rerun_visualizations_20261126/decision-confusion.png)
- [风险类型混淆矩阵](gold_corrected_rerun_visualizations_20261126/risk-confusion.png)
- [吸引力分数分布](gold_corrected_rerun_visualizations_20261126/score-distribution.png)
- [图表说明与数据来源](gold_corrected_rerun_visualizations_20261126/report.md)

## 可复现命令

```bash
python3 scripts/rebuild_manual_gold.py \
  --gold datasets/harness_annotation_1000_20261125/annotations/gold_labels.jsonl \
  --source-csv datasets/harness_annotation_1000_20261125/codex_gpt61_sol_20261126/user_adjudicated_jev_rewrite_gpt_expose.csv
python3 scripts/score_jev_against_annotation.py \
  --results runs/jev-harness-1000-20261126-gold-corrected-rerun/decisions.jsonl \
  --dataset-root datasets/harness_annotation_1000_20261125
python3 scripts/plot_gold_standard_evaluations.py \
  --gold datasets/harness_annotation_1000_20261125/annotations/gold_labels.jsonl \
  --output-dir datasets/harness_annotation_1000_20261125/gold_corrected_rerun_visualizations_20261126
```
