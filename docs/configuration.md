# 配置

配置来源优先级：**环境变量 > `.env` > `config.yaml` > 代码默认值**（`config.example.yaml` 只是字段参考）。

`.env` 由 `load_settings()` 读进进程环境（`override=False`，不覆盖已有 shell 变量），
所以本地 CLI 与 compose 部署共用同一份。

## 初始化与自检

```bash
tracerag init                      # 交互：生成 .env + config.yaml，探测模型并对齐维度
tracerag init --answers a.yaml     # 非交互（CI / 交付脚本）
tracerag config check              # 只读自检；有 ❌ 时退出码 1
```

## 环境变量

| 变量 | 说明 |
|---|---|
| `TRACERAG_CONFIG` | 配置文件路径，默认 `config.yaml` |
| `TRACERAG_DATABASE__DSN` | PostgreSQL DSN |
| `TRACERAG_DATABASE__USER_DSN` | 用户上传库 DSN（第二个实例，可选） |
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
app:
  timezone: Asia/Shanghai

database:
  dsn: postgresql://rag@127.0.0.1:15432/rag
  # 用户上传库（第二个 PG 实例）；留空表示不启用用户语料。
  user_dsn: ""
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
- `siliconflow`：调用硅基流动；
- `openai_compatible`（embedding / llm）：任意 `/v1/embeddings`、`/v1/chat/completions` 端点
  （vLLM / Ollama / Azure / 自建网关），地址填 `base_url`，key 填 `api_key_env` 指向的环境变量名；
- `cohere`（rerank）：任意 Cohere 风格 `/rerank`，同时接受 `relevance_score` 与 `score` 两种字段
  （Cohere / Jina / vLLM / SiliconFlow / TEI 都适用），地址填 `base_url`（含版本前缀）；
- `cascade`：粗排 + 精排两段，见 `rerank.coarse` / `rerank.fine`；
- 切换 provider 后先跑 `tracerag probe` 或 `tracerag eval-rgb`，确认质量与延迟。

`api_key_env` 留空表示不带鉴权（本地服务常见）；不填则不会读取任何密钥。

## 提示词

四条系统提示从代码里搬到了 `src/tracerag/prompts/{zh,en}/{answer,gate,judge,gold}.md`：

```yaml
prompts:
  language: zh      # 内置 zh | en
  dir: ""           # 非空时按文件名覆盖内置，例如 /etc/rag/prompts/gate.md
```

- 覆盖是**按文件**的：只放 `gate.md` 就只换判定器，其余继续用内置；
- 提示词改了不需要改代码，但**需要重启**进程（内容按 `(language, dir)` 缓存）；
- 提示词内容会折进 `config_version`（`c-xxxxxxxxxx`），trace 能区分是哪版提示词产出的答案；
- 空文件会被拒绝（启动/首次调用时报 `PromptError`）；未知语言同样直接报错。

> 换语言不是自动翻译：`en` 是内置的一套等价模板，其它语言需要自己提供。

## 时区

`app.timezone` 决定配额日切（`demo`）与 eval 调度的时间基准，默认 `Asia/Shanghai`。
海外部署改成客户所在时区即可，例如 `UTC`、`America/New_York`。
Windows 上需要 `tzdata`（已列入依赖）；Linux 用系统时区库。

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
