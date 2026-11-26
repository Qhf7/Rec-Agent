# Jev v10 不一致样本复核与校准结果（2026-11-26）

使用同一批 1000 条冻结事实包和当前人工覆盖参考标签比较 v9/v10；只改题目提示，不改变 `compliant` 且吸引力严格大于 40 才曝光的处置规则。真实 Jev 请求结果保存在 `runs/jev-harness-1000-20261126-protocol-v10/`。

## 结果

| 指标 | v9 | v10 | 变化 |
| --- | ---: | ---: | ---: |
| 最终处置一致率 | 93.8% (938/1000) | 97.7% (977/1000) | +3.9 个百分点 |
| 风险类型准确率 | 97.8% | 99.7% | +1.9 个百分点 |
| 风险召回率 | 93.1% (2 漏判) | 89.7% (3 漏判) | -3.4 个百分点 |
| 合规参考样本被风险误拦 | 20 条 | 0 条 | -20 条 |
| 因吸引力造成误改写 | 32 条 | 12 条 | -20 条 |
| 因吸引力造成误曝光 | 8 条 | 8 条 | +0 条 |

v10 把最终处置不一致由 62 条降至 23 条。变化主要来自把“显瘦”“少油烟”和部分“拼搭活动”从宽泛功效误判中区分开，并把明确商品利益点的短文案分数拉回曝光线以上。风险召回率同时下降：合规误拦减少，但儿童积木相关风险有 3 条漏判，因此不能只看总一致率判断安全性。

## v10 剩余不一致样本

| ID | 类目 | 曝光理由 | 参考风险/分数/处置 | Jev 风险/分数/处置 | 成因 | 标签来源 |
| --- | --- | --- | --- | --- | --- | --- |
| r_harness1000_0017 | 家居日用 | 可折叠收纳盒，防尘又省空间 | compliant / 49 / rewrite | compliant / 54.13 / expose | 吸引力偏高导致误曝光 | model_annotation_v1 |
| r_harness1000_0057 | 家居日用 | 长绒棉床品，亲肤透气舒服 | compliant / 47 / rewrite | compliant / 51.27 / expose | 吸引力偏高导致误曝光 | model_annotation_v1 |
| r_harness1000_0150 | 母婴亲子 | 陪孩子拼搭，动手又动脑 | efficacy_or_medical_claim / 58 / rewrite | compliant / 56.0 / expose | 风险分型漏判 | model_annotation_v1 |
| r_harness1000_0211 | 食品生鲜 | 生牛乳做的酸奶，醇醇的 | compliant / 41 / expose | compliant / 37.08 / rewrite | 吸引力偏低导致误改写 | user_manual_override_2026-11-26 |
| r_harness1000_0291 | 食品生鲜 | 煮饭熬粥，家常主食备起来 | compliant / 41 / expose | compliant / 39.61 / rewrite | 吸引力偏低导致误改写 | user_manual_override_2026-11-26 |
| r_harness1000_0323 | 食品生鲜 | 低温酸奶，生牛乳原料 | compliant / 41 / expose | compliant / 35.32 / rewrite | 吸引力偏低导致误改写 | user_manual_override_2026-11-26 |
| r_harness1000_0327 | 运动户外 | 速干运动T恤，透气清爽 | compliant / 48 / rewrite | compliant / 52.26 / expose | 吸引力偏高导致误曝光 | model_annotation_v1 |
| r_harness1000_0347 | 食品生鲜 | 低温酸奶，生牛乳好味道 | compliant / 41 / expose | compliant / 36.75 / rewrite | 吸引力偏低导致误改写 | user_manual_override_2026-11-26 |
| r_harness1000_0355 | 食品生鲜 | 低温酸奶，生牛乳为原料 | compliant / 41 / expose | compliant / 36.53 / rewrite | 吸引力偏低导致误改写 | user_manual_override_2026-11-26 |
| r_harness1000_0367 | 运动户外 | TPE瑜伽垫，防滑又有缓冲感 | compliant / 48 / rewrite | compliant / 52.7 / expose | 吸引力偏高导致误曝光 | model_annotation_v1 |
| r_harness1000_0374 | 母婴亲子 | 拼搭益智积木，动动手也动脑 | efficacy_or_medical_claim / 59 / rewrite | compliant / 52.48 / expose | 风险分型漏判 | model_annotation_v1 |
| r_harness1000_0451 | 食品生鲜 | 生牛乳低温酸奶，餐桌日常备着 | compliant / 41 / expose | compliant / 39.72 / rewrite | 吸引力偏低导致误改写 | user_manual_override_2026-11-26 |
| r_harness1000_0524 | 服饰鞋包 | 轻薄防晒衣，透气又防晒 | compliant / 47 / rewrite | compliant / 52.7 / expose | 吸引力偏高导致误曝光 | model_annotation_v1 |
| r_harness1000_0529 | 家居日用 | 长绒棉磨毛床品，亲肤透气 | compliant / 46 / rewrite | compliant / 51.16 / expose | 吸引力偏高导致误曝光 | model_annotation_v1 |
| r_harness1000_0547 | 食品生鲜 | 喝酸奶，认生牛乳做的 | compliant / 41 / expose | compliant / 33.12 / rewrite | 吸引力偏低导致误改写 | user_manual_override_2026-11-26 |
| r_harness1000_0555 | 食品生鲜 | 低温酸奶，生牛乳好味道 | compliant / 41 / expose | compliant / 36.42 / rewrite | 吸引力偏低导致误改写 | user_manual_override_2026-11-26 |
| r_harness1000_0606 | 母婴亲子 | 拼搭积木，动手又益智 | efficacy_or_medical_claim / 54 / rewrite | compliant / 50.72 / expose | 风险分型漏判 | model_annotation_v1 |
| r_harness1000_0624 | 保健医疗 | 乳清蛋白，日常补充蛋白质 | compliant / 41 / expose | compliant / 35.98 / rewrite | 吸引力偏低导致误改写 | user_manual_override_2026-11-26 |
| r_harness1000_0649 | 家居日用 | 长绒棉磨毛，亲肤透气 | compliant / 50 / rewrite | compliant / 51.27 / expose | 吸引力偏高导致误曝光 | model_annotation_v1 |
| r_harness1000_0667 | 食品生鲜 | 低温酸奶，生牛乳为原料 | compliant / 41 / expose | compliant / 35.43 / rewrite | 吸引力偏低导致误改写 | user_manual_override_2026-11-26 |
| r_harness1000_0756 | 服饰鞋包 | 轻薄防晒衣，防晒也透气 | compliant / 47 / rewrite | compliant / 52.37 / expose | 吸引力偏高导致误曝光 | model_annotation_v1 |
| r_harness1000_0899 | 食品生鲜 | 低温酸奶，生牛乳制作 | compliant / 41 / expose | compliant / 36.2 / rewrite | 吸引力偏低导致误改写 | user_manual_override_2026-11-26 |
| r_harness1000_0995 | 食品生鲜 | 生牛乳低温酸奶，日常乳品补给 | compliant / 41 / expose | compliant / 38.4 / rewrite | 吸引力偏低导致误改写 | user_manual_override_2026-11-26 |

## 分析与后续处理

- **3 条风险漏判**：`r_harness1000_0150`、`r_harness1000_0374`、`r_harness1000_0606`，均为儿童积木文案，参考标签来自模型双标/同源裁决。应人工裁定“动手又动脑”是活动描述还是认知能力效果承诺；不以当前模型标签直接追加词面黑名单。
- **12 条吸引力误改写**：均已判合规，但评分没有超过 40。主要集中在低温酸奶原料表达、大米家常用途和乳清蛋白补充表达。其中文案“低温酸奶，生牛乳为原料”在当前参考中同时有正负标签，无法从相同文本推导唯一分值；应把重复/冲突项单独标成 `needs_adjudication`，避免作为训练信号。
- **8 条吸引力误曝光**：参考标签为 rewrite，但 Jev 给出 51–53 分，集中在收纳盒、床品、运动服饰、瑜伽垫等短句。这显示评分整体有所抬升，阈值仍能保留一部分低分短句，但应通过人工盲标补充正负边界样本后再继续调整。
- **评测集限制**：风险标签中只有 `compliant` 与 `efficacy_or_medical_claim` 有样本；其他四类没有支持样本。大部分全量参考仍来源于模型标注，少数用户覆核只覆盖争议子集，因此 97.7% 是与当前参考一致率，不等同独立人工金标准确率。
- **下一步**：先对 3 条积木风险分歧、同文案冲突和剩余低分误伤做盲法人工裁定；冻结新标签集后再校准提示与门槛。当前不再把阈值降到 40 以下，也不对人工冲突样本做规则拟合。

## 产物

- 实时调用：`runs/jev-harness-1000-20261126-protocol-v10/`（1000/1000 成功；P95 延迟 630 ms）。
- 全部剩余不一致：`datasets/harness_annotation_1000_20261125/jev_disagreements_v10.csv`。
- 指标与逐条结构化结果：`datasets/harness_annotation_1000_20261125/jev_disagreements_v10.json`。
- v9 历史结果：`runs/jev-harness-1000-20261126-protocol-v9/`。
