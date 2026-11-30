# 数据说明

本目录提供可复现的合成用户、商品、场景和反馈数据，供推荐、审核与交互演示使用。数据不包含真实用户或交易记录，也不代表线上业务表现。

## 数据目录

[`raw/`](raw/) 是 MCP、离线候选和事实包共用的规范数据源；[`canonical_data.py`](../canonical_data.py) 负责读取、归一化和契约校验。

| 文件 | 内容 |
| --- | --- |
| [raw/users.csv](raw/users.csv) | 200 条用户画像、偏好、搜索词和购物车快照 |
| [raw/items.csv](raw/items.csv) | 200 条商品的类目、功能、材质、价格、库存与资质 |
| [raw/promo_rules.json](raw/promo_rules.json) | 促销条件、适用范围与有效期 |
| [raw/city_climate.json](raw/city_climate.json) | 城市、气候区与季节场景 |
| [raw/compliance_lexicon.txt](raw/compliance_lexicon.txt) | 风险词及分类参考 |
| [raw/lexicon_variants.tsv](raw/lexicon_variants.tsv) | 词语变体与标准词映射 |
| [raw/history_reason_stats.csv](raw/history_reason_stats.csv) | 类目与文案类型的合成统计先验 |
| [recommendation_feedback_history.csv](recommendation_feedback_history.csv) | 事件级推荐曝光与点击记录 |
| [exposure_click_history.csv](exposure_click_history.csv) | 日粒度曝光、点击、加购与下单参考数据 |
| [mock.db](mock.db) | 基础数据的 SQLite 副本 |

## 统一契约

| 约定 | 格式 |
| --- | --- |
| 用户 / 商品 ID | `u_####` / `i_####` |
| 商品类目 | `category_l1`、`category_l2`、`category_l3` |
| 商品价格 | `price_cents`、`original_price_cents`，整数分 |
| CSV 列表 | 使用 `\|` 分隔；工具返回 JSON 数组 |
| CSV 布尔值 | `true` / `false` |
| 日期 / 时间 | `YYYY-MM-DD` / 带时区的 ISO 8601 时间 |
| 默认场景日期 | `2026-06-15`，时区 `Asia/Shanghai` |

商品事实主要包含 `functions`、`material`、`spec`、`suit_audience`、`suit_season`、`efficacy_claims_allowed` 和 `qualifications`。促销规则同时记录门槛、折扣、范围和有效期，使用时须与商品及场景日期匹配。

用户数据主要包含地域、兴趣类目、标签、价格偏好、搜索词、购物车和订单快照。完整字段以 CSV 表头为准。

## 推荐反馈

`recommendation_feedback_history.csv` 每行模拟一次通过审核并展示的推荐，记录用户、商品、曝光理由、推荐时间、是否点击、点击时间、展示位置、设备和会话信息。

反馈历史仅供 Rec-Agent 选品与生成推荐时参考，**不传入 Jev**。没有个人反馈时，推荐依据画像、搜索词、购物车和场景信息进行冷启动。当前数据由脚本合成，实际曝光与点击采集需由业务系统接入。

## 接入自有数据库

### 导出数据快照

从 PostgreSQL、MySQL、SQLite 或其他数据源导出规范文件，放在本地工作副本的下列路径。MCP、独立审核工作流和本地实时工作台共用这些文件作为事实来源，使用同一份快照可保证选品与审核按相同的 ID 和商品属性取数。导出时沿用样例表头，只保留推荐与审核需要的字段。

| 路径 | 怎样填充 |
| --- | --- |
| `data/raw/users.csv` | 为每位用户分配唯一且稳定的 `u_####`，保留 `city`、偏好类目、搜索词等需要的字段。购物车与订单的商品 ID 须对应商品表。无历史行为时，相关列表可留空。 |
| `data/raw/items.csv` | 为每个商品分配唯一且稳定的 `i_####`。商品读取器校验标题、品牌、一级类目、整数分价格和整数库存。按样例补齐二三级类目、功能、参数、材质和适用场景。功效与资质只填可核实信息。`sales_30d` 使用整数，无数据可用 `0`。 |
| `data/raw/promo_rules.json` | 保持数组格式。每个 `promo_rule_ids` 值都应指向此文件中同名 `rule_id`，并正确填写适用范围与有效期。无促销时，留空商品的 `promo_rule_ids` 和 `promo_tags`，将规则文件设为 `[]`。 |
| `data/raw/city_climate.json` | 以用户表中的 `city` 为键提供场景资料。缺少气候事实时，保持 JSON 对象格式，并省略对应城市。 |
| `data/recommendation_feedback_history.csv` | 可选。事件须引用同一份用户、商品 ID，并提供日期与带时区的时间。MCP 使用已通过审核且实际展示的历史。没有反馈可移除该文件或只留表头，以冷启动运行。 |

CSV 使用 UTF-8，列表用 `|` 分隔。导出前检查 ID 唯一性、跨表引用、金额和库存类型，以及促销适用范围。业务原始 ID 可以在数据库侧维护映射，以适配项目目前的四位编号校验。默认场景日期是 `2026-06-15`，如接入当前业务日期，需要让推荐、反馈窗口与审核运行使用同一业务日期。替换文件后重启 MCP 和本地工作台，以重新加载缓存。`data/mock.db` 是桌面 Harness 的样例备用数据源，常用的 Python 入口通过上述 CSV 和 JSON 取数。 [数据读取器](../canonical_data.py) · [MCP 接口](../mcp_server.py)

### 验证一条真实的 ID 映射

在项目根目录新建 `runs/custom-recommendation.json`，用自己数据里的一组用户与商品填写一个推荐。以下值仅用于展示格式，商品事实支持后再使用相应的文案和证据字段。

```json
{
  "user_id": "u_0001",
  "recommendations": [
    {
      "item_id": "i_0001",
      "exposure_reason": "折叠防尘，收纳省地方",
      "evidence_fields": ["items.title", "items.functions"]
    }
  ]
}
```

运行准备模式验证从推荐结果到事实包的链路。命令在本地生成请求预览，不调用模型。

```bash
python3 scripts/run_recommendation_workflow.py \
  --input runs/custom-recommendation.json \
  --output-dir runs/custom-data-check
```

在 `runs/custom-data-check/fact_bundles.jsonl` 中核对商品、场景、促销和证据字段。输出目录每次用新名称。`scripts/validate_data.py` 面向内置样例，包含固定的行数和 SQLite 校验。自有快照应按上述数据契约做校验。 [独立审核工作流](../docs/STANDALONE_WORKFLOW.md)

### 直接读取数据库

当前运行入口以文件快照为数据源。需要实时查库时，将 `canonical_data.py` 的用户、商品、促销和气候读取器接到自己的只读查询接口，并适配 `mcp_server.py` 的气候与反馈历史读取。保留工具的参数和返回字段，确保审核事实包根据可信数据重新查询，并记录实际来源、快照时间与数据版本。业务 ID 格式与现有契约不同的情况下，也要同步更新推荐和审核两端的 ID 校验。

公开 Pages 演示适合使用合成或脱敏快照。构建会将用户 ID 索引和演示记录发布为静态文件。自有业务数据适合在授权环境运行本地或受控后端。 [Pages 构建脚本](../scripts/build_pages.py)

## 生成与校验

在项目根目录执行：

```bash
python3 scripts/gen_data.py
python3 scripts/validate_data.py
python3 generate_exposure_click_history.py
python3 scripts/generate_recommendation_feedback_history.py
```

生成命令会覆盖对应数据文件；请在执行前保存自定义数据。生成器使用固定随机种子，便于复现。

[返回项目首页](../README.md)
