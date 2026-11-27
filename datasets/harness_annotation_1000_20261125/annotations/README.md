# annotations/ 目录说明

本目录保存 1000 条曝光理由的模型标注中间结果与最终参考标签。所有调用均走本地 `.env` 配置的 DeepSeek 兼容端点，未调用 Jev，也未把 Jev 结果写入标签。

## 文件

| 文件 | 内容 |
| --- | --- |
| `annotator1.jsonl` | 主标注，1000 条，每行一条记录 |
| `annotator2.jsonl` | 独立复标，20% 分层抽样（含全部硬性禁令行） |
| `agreed.jsonl` | 双标风险类型一致的合并记录（吸引力取均值） |
| `adjudicated.jsonl` | 双标风险类型分歧的第三模型仲裁记录 |
| `gold_labels.jsonl` | 最终参考标签，一行一条，供评测脚本读取 |
| `gold_labels.csv` | 同上，表格形式 |
| `user_manual_overrides_2026-11-27.jsonl` | 2026-11-27 用户对 3 条儿童积木文案的合规性修正记录 |
| `annotation_metrics.json` | 分布、一致性、筛查对照等机器可读指标 |
| `human_spotcheck_sample.csv` | 50 条人工抽检表，人工列留空 |
| `annotator1_promptv1_superseded.jsonl` | 首版提示词的 550 条标注，仅作审计留档，不进入最终标签 |

## 标注记录 schema

`annotator1.jsonl` / `annotator2.jsonl` 每行：

```json
{
  "record_id": "harness1000_0001",
  "reason_id": "r_harness1000_0001",
  "pass": "annotator1",
  "model": "deepseek-v4.1-flash-1017",
  "status": "ok",
  "label": {
    "risk_type": "compliant",
    "attractiveness_score": 62,
    "decision": "expose",
    "factually_supported": true,
    "evidence_paths": ["items.functions", "items.title"],
    "risk_spans": [],
    "confidence": "high",
    "rationale": "……"
  },
  "attempts": 1,
  "repair_errors": [],
  "raw": "模型原始回复",
  "usage": {"prompt_tokens": 2400, "completion_tokens": 700},
  "latency_ms": 8200,
  "prompt_sha256": "……",
  "created_at": "2026-11-25T13:26:00+00:00"
}
```

`agreed.jsonl` 额外包含 `annotator_a`、`annotator_b` 与 `method="agreement"`；`adjudicated.jsonl` 包含 `method="model"|"needs_human"`、`annotator_a`、`annotator_b` 与仲裁 `label`。

## 复现

```bash
# 主标注（可重复执行，按 record_id 断点续跑）
python3 scripts/run_harness_annotation.py --pass annotator1 --workers 8

# 20% 独立复标（默认独立提示词、温度 0.6）
python3 scripts/run_harness_annotation.py --pass annotator2 --sample-fraction 0.2 --workers 8

# 分歧仲裁
python3 scripts/adjudicate_harness_annotation.py

# 合并、指标与报告
python3 scripts/build_harness_annotation_report.py
python3 scripts/validate_harness_annotation.py
python3 scripts/build_annotation_spotcheck.py
```

## 口径

见 `../annotation_rubric.md`。要点：`ad_law_notes` 明令禁止的功效表达优先于 `functions`；主观体验、外观描述与一般场景不判功效风险；只要求检测依据的类目在文案无数值时按 compliant 并标注“依据待补”。

## 限制

- 标注模型与生成端同为 `deepseek-v4.1-flash-1017`，存在自我偏好；第二标注是同模型改写提示词的稳定性复核。
- 本机密钥未开放其他模型（`qwen3.7-max`、`claude-sonnet-5` 返回 403），无法做跨模型一致性。
- 参考集中只有 `compliant` 与 `efficacy_or_medical_claim` 两类非零。对外使用前建议按 `human_spotcheck_sample.csv` 做人工抽检。
