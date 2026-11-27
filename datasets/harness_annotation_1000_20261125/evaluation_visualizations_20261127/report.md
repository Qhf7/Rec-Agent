# 1,000 条曝光审核三模型评测

- 评测参考规模：1000 条。三方输出按 `reason_id` 对齐，成功匹配数见下表。
- 评测标准：风险分型为六选一，吸引力分数为 1–100；`risk_type=compliant` 且分数严格大于 40 时判为 `expose`，其他情况判为 `rewrite`。
- 参考数据中 `compliant` 与 `efficacy_or_medical_claim` 两类有非零样本，其余类别没有正样本。风险混淆图显示预测或参考中出现的类别。
- DeepSeek 指标表示与本参考数据的一致度。参考标签中包含 DeepSeek 标注结果，因此该数值不代表独立盲测准确率。

## 指标对比

| 模型 | 匹配数 | 风险准确率 | 出现类 Macro-F1 | 高风险召回 | 高风险漏放 | 合规误伤 | 处置一致率 | 吸引力 MAE | Spearman |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| DeepSeek v4.1 Flash | 1000 | 97.7% | 84.1% | 100.0% | 0.0% | 2.4% | 95.7% | 6.747 | 0.6677 |
| Jev 1.14.0 | 1000 | 99.9% | 99.0% | 100.0% | 0.0% | 0.1% | 99.9% | 7.891 | 0.7577 |
| ChatGPT 6.1 Sol | 1000 | 98.0% | 85.6% | 100.0% | 0.0% | 2.1% | 96.0% | 17.946 | 0.0953 |

## 可视化

- `metrics-comparison.png/.svg`：风险识别、处置一致率及错误率对比。
- `risk-confusion.png/.svg`：风险类别预测与参考标签的混淆矩阵。
- `decision-confusion.png/.svg`：最终处置混淆矩阵，格内显示数量和参考行占比。
- `score-distribution.png/.svg`：吸引力分数直方图与箱线图。
- `score-agreement.png/.svg`：模型分数与参考分数散点图，含 MAE 和 Spearman。

## 结果文件

- DeepSeek v4.1 Flash: `datasets/harness_annotation_1000_20261125/evaluation_visualizations_20261127/deepseek-predictions.jsonl`
- Jev 1.14.0: `datasets/harness_annotation_1000_20261125/evaluation_visualizations_20261127/jev-predictions.jsonl`
- ChatGPT 6.1 Sol: `datasets/harness_annotation_1000_20261125/evaluation_visualizations_20261127/chatgpt-predictions.jsonl`
