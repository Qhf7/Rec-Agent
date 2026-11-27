# 1,000 条曝光审核三模型评测

## 评测标准

- 评测参考规模：1,000 条曝光理由。
- 风险分型：`compliant`、`absolute_claim`、`efficacy_or_medical_claim`、`price_misleading`、`missing_ai_disclosure`、`off_topic` 六选一。
- 吸引力分数：1–100，独立评价文案表达。
- 最终处置：`risk_type=compliant` 且吸引力分严格大于 40 时为 `expose`，其余为 `rewrite`。
- 三方输出按 `reason_id` 对齐后统一评分。

## 结果

| 模型 | 成功匹配 | 风险准确率 | 出现类 Macro-F1 | 高风险召回 | 高风险漏放 | 合规误伤 | 处置一致率 | 吸引力 MAE | Spearman |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| DeepSeek v4.1 Flash | 1000 | 97.7% | 84.07% | 100.0% | 0.0% | 2.36% | 95.7% | 6.747 | 0.6677 |
| Jev 1.14.0 | 1000 | 99.9% | 99.03% | 100.0% | 0.0% | 0.1% | 99.9% | 7.891 | 0.7577 |
| ChatGPT 6.1 Sol | 1000 | 98.0% | 85.59% | 100.0% | 0.0% | 2.05% | 96.0% | 17.946 | 0.0953 |

参考数据中 `compliant` 有 974 条，`efficacy_or_medical_claim` 有 26 条，其余风险类别没有正样本。出现类 Macro-F1 仅在有参考样本的类别上取平均。DeepSeek 结果表示与本参考数据的一致度；由于参考标签包含 DeepSeek 标注来源，该指标不能解释为独立盲测准确率。

| 模型 | 高风险参考条数 | 高风险精确率 | 高风险召回率 | 高风险 F1 |
|---|---:|---:|---:|---:|
| DeepSeek v4.1 Flash | 26 | 53.06% | 100.0% | 69.33% |
| Jev 1.14.0 | 26 | 96.30% | 100.0% | 98.11% |
| ChatGPT 6.1 Sol | 26 | 56.52% | 100.0% | 72.22% |

DeepSeek 全量评测使用本机 `.env` 配置的 OpenAI-compatible endpoint 和 `deepseek-v4.1-flash-1017`，温度 0、6 路并发，1,000/1,000 条成功，18 条在格式校验时经修复后通过。风险召回率分母为 26 条参考高风险样本。

## 处置不一致明细

[逐条样本、模型输出和差异原因](evaluation_visualizations_20261127/disposition-disagreements.md)列出三模型共 **84 个**不一致的模型-样本组合，覆盖 **48 个**不同样本，并提供 [CSV 表格](evaluation_visualizations_20261127/disposition-disagreements.csv)。Jev 当前处置一致率为 **99.9%**，剩余一条差异是 `r_harness1000_0236`。参考标签为合规、62 分、曝光，Jev 判为功效或医疗宣称、56.55 分、改写。

## 可视化

- [核心指标对比](evaluation_visualizations_20261127/metrics-comparison.png)
- [风险分类混淆矩阵](evaluation_visualizations_20261127/risk-confusion.png)
- [处置混淆矩阵](evaluation_visualizations_20261127/decision-confusion.png)
- [吸引力分数分布](evaluation_visualizations_20261127/score-distribution.png)
- [吸引力评分一致性散点图](evaluation_visualizations_20261127/score-agreement.png)

## 数据与产物

- [机器可读的综合指标](evaluation_visualizations_20261127/metrics.json)
- [ChatGPT 逐条评测结果](evaluation_visualizations_20261127/chatgpt-predictions.jsonl)
- [Jev 逐条评测结果](evaluation_visualizations_20261127/jev-predictions.jsonl)
- [DeepSeek 逐条评测结果](evaluation_visualizations_20261127/deepseek-predictions.jsonl)
- [运行配置与数据覆盖](evaluation_visualizations_20261127/evaluation-manifest.json)
