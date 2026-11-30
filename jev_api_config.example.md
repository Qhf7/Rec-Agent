# 模型连接配置

工作台示例模式可以直接启动。实时运行时，推荐端调用兼容 OpenAI Chat Completions 的服务，审核端独立调用 Jev System One。

| 环境变量 | 用途 | 默认值 |
| --- | --- | --- |
| `DEEPSEEK_API_KEY` | 推荐服务的凭据 | 实时推荐必填 |
| `DEEPSEEK_BASE_URL` | 推荐 API 基础地址。应用会追加 `/chat/completions` | `https://api.deepseek.com/v1` |
| `DEEPSEEK_MODEL` | 推荐服务接受的模型标识 | `deepseek-chat` |
| `JEV_API_KEY` | Jev 服务的凭据 | 实时审核必填 |
| `JEV_ENDPOINT` | System One 的完整请求地址，包含 `/systemone` | `https://api.typesafe.ai/v1/systemone` |
| `JEV_MODEL` | 审核服务接受的模型标识 | `jev-1.14.0` |

## 配置本地工作台

在仓库根目录执行 `cp .env.example .env`，然后在本机的 `.env` 中填写密钥。如果使用自己的兼容服务，填入服务提供的地址与模型标识。应用读取进程环境，可在 macOS 或 Linux 的终端加载配置并启动工作台。

```bash
set -a
source .env
set +a
python3 ui_server.py
```

密钥留在服务端环境。本机的 `.env` 已加入 Git 忽略规则。修改配置后重启应用。

## 运行独立审核

已有推荐 JSON 时，独立审核仅需配置 Jev。先加载环境变量，再运行下列命令。加上 `--live` 可发起实际审核。每次运行使用新的输出目录。

```bash
python3 scripts/run_recommendation_workflow.py \
  --input examples/harness_recommendations.json \
  --output-dir runs/jev-preview
```

默认生成请求预览，`jev_requests.jsonl` 保存将要发送的 `model`、`state` 和 `questions`。审核参数和输出文件见下方工作流说明。

[工作流使用说明](docs/STANDALONE_WORKFLOW.md) · [题目与评分标准](docs/JEV_QUESTIONS.md)
