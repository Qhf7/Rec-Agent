# 修订后金标准 · 曝光审核可视化

- 金标准：`datasets/harness_annotation_1000_20261125/annotations/gold_labels.jsonl`；样本数：1000。
- 所有结果按 `reason_id` 对齐；处置规则为 `risk_type=compliant` 且吸引力分数严格大于 40 才曝光。
- 六类风险中，当前金标准只有 `compliant` 与 `efficacy_or_medical_claim` 有非零支持度；图表中的风险混淆矩阵只显示出现类别。

## 指标对比

| 模型 | 匹配数 | 风险准确率 | 出现类 Macro-F1 | 高风险召回 | 高风险漏放 | 合规误伤 | 处置一致率 | 吸引力 MAE | Spearman |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| GPT-6.1 Sol | 1000 | 98.3% | 88.2% | 100.0% | 0.0% | 1.8% | 97.0% | 17.916 | 0.0911 |
| Jev v10 重测 | 1000 | 99.6% | 96.3% | 89.7% | 10.3% | 0.1% | 97.3% | 7.915 | 0.7526 |
| Jev v10 前次 | 1000 | 99.7% | 97.2% | 89.7% | 10.3% | 0.0% | 97.7% | 7.873 | 0.7478 |

## 输出文件

- `metrics-comparison.png/.svg`：核心指标与风险错误率。
- `decision-confusion.png/.svg`：最终处置混淆矩阵，格内为计数 / 金标准行占比。
- `risk-confusion.png/.svg`：风险类型混淆矩阵。
- `score-distribution.png/.svg`：吸引力分数直方图与箱线图。

## 输入来源

- GPT-6.1 Sol: `datasets/harness_annotation_1000_20261125/codex_gpt61_sol_20261126/labels.jsonl`
- Jev v10 重测: `runs/jev-harness-1000-20261126-gold-corrected-rerun/decisions.jsonl`
- Jev v10 前次: `runs/jev-harness-1000-20261126-protocol-v10/decisions.jsonl`
