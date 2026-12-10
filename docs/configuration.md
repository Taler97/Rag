# 配置

配置来源优先级：环境变量 > `.env` > `config.yaml` > `config.example.yaml`。

## 环境变量

| 变量 | 说明 |
|---|---|
| `TRACERAG_CONFIG` | 配置文件路径，默认 `config.yaml` |
| `TRACERAG_DATABASE__DSN` | PostgreSQL DSN |
| `DASHSCOPE_API_KEY` | DashScope / 百炼 key |
| `DEEPSEEK_API_KEY` | DeepSeek key |
| `GATEWAY_API_KEY` | Gateway 鉴权 key |
| `TRACERAG_MODELS__EMBEDDING__PROVIDER` | `local` / `bailian` |
| `TRACERAG_MODELS__RERANK__PROVIDER` | `local` / `bailian` |
| `TRACERAG_MODELS__LLM__PROVIDER` | `deepseek` / `dashscope` |
| `TRACERAG_CANARY__ENABLED` | 是否启用 canary，默认 `false` |
| `TRACERAG_DASHBOARD__REFRESH_SECONDS` | 面板自动刷新秒数，`0` 关闭 |

## 关键 YAML

```yaml
database:
  dsn: postgresql://rag@127.0.0.1:15432/rag
  pool_min: 1
  pool_max: 4

chunking:
  target_tokens: 512
  max_tokens: 800
  overlap_tokens: 64
  parent_target_tokens: 1536

models:
  embedding:
    provider: local
    base_url: http://127.0.0.1:8770
    model: qwen3-embedding-0.6b
    dim: 1024
    revision: v1
  rerank:
    provider: local
    base_url: http://127.0.0.1:8770
  llm:
    provider: deepseek
    model: deepseek-chat

canary:
  enabled: false
  ratio: 0.05
  treatment_rerank_fusion: rrf

dashboard:
  refresh_seconds: 10
```

完整字段见仓库根目录 `config.example.yaml`。

## 模型 provider

- `local`：调用本地 OpenAI 兼容服务，默认 `127.0.0.1:8770`；
- `bailian`：调用 DashScope / 百炼；
- LLM 可用 DeepSeek 或 DashScope；
- 切换 provider 后先跑 `tracerag probe` 或 `tracerag eval-rgb`，确认质量与延迟。

## 切分参数

`chunking.*` 的默认值与历史行为完全一致。改任一项都会改变 `index_version`
（`chunker_version` 里带参数摘要），等价于换一个索引版本：需要重建并跑评测对照。

先跑 `tracerag profile <语料目录>` 看结构统计与建议，再决定是否调整——建议只是起点。

## 配置版本

代码的 YAML/env 是运行时配置；数据库里的 `config_versions` 是实验与审计锚点。

```bash
tracerag config show
tracerag config create
tracerag config activate --version c-xxxx
tracerag config list
```

API 不会因为数据库配置版本变化而热切换；切换配置仍需部署或重启。
