# 模型网关（Model Gateway）设计草案

> 状态：**草案 v0.1**，2026-12-10
> 范围：设计与边界，不含实现。批准后再按本文件出实施 PR。
> 目标：先服务 traceRag，但**代码、配置、协议都不依赖 traceRag**，日后可整体抽成独立项目。

---

## 0. 一句话

一个只做四件事的小服务——**转发、限流、计量、可观测**——把「本地模型」和「云厂商 API」统一成同一套 OpenAI / Cohere 协议，业务侧只认模型别名。

---

## 1. 背景：为什么要这一层

现状不是"缺网关"，是五个具体问题同时存在：

| # | 问题 | 证据 |
|---|---|---|
| 1 | 密钥散落在各容器 env | `tracerag-query` 容器里有明文 `DASHSCOPE_API_KEY`；评测在宿主机用 `SILICONFLOW_API_KEY` |
| 2 | 客户端重复且不一致 | `providers/embedding/` 三份重试实现（batch=10/10/64，retry=4/4/2）；rerank 两份；LLM 一份 |
| 3 | 成本恒为 0 | `api/app.py::_cost_cny()` 只算 LLM，且 `input/output_price_per_1k` 默认 `0.0` → `DEMO_DAILY_BUDGET_CNY` 永不触发 |
| 4 | 限流只到入口层 | `gateway` 按 API key 的 RPS 限流（`ratelimit/limiter.go`）；对上游厂商的 RPM/TPM 没有任何保护 |
| 5 | 模型名与索引绑定 | `EmbeddingSpec.model_id` 同时是「向量空间身份」和「发给厂商的模型名」；SF 要 `Qwen/Qwen3-Embedding-0.6B` |

调用方已经有四个：`query`、`ingest`、`eval`、`demo BFF`。密钥、重试、配额、成本各写一遍，是把同一个问题复制四份。

---

## 2. 目标与非目标

### 目标

| ID | 目标 | 可验证标准 |
|---|---|---|
| G1 | 统一入口：本地服务与云 API 同一协议 | 业务侧只改 `base_url` 即可切换 |
| G2 | 统一模型命名 | 业务只认 `alias`；厂商模型名只在注册表出现 |
| G3 | 计量与计价 | 每次调用返回 `usage` + `cost_cny`，可对账 |
| G4 | 两层限流 | caller 层与 vendor 层分别可配、错误码可区分 |
| G5 | 水平扩展 | 新增厂商 = 1 个 adapter 文件 + 1 条注册表 + 1 个契约测试 |
| G6 | 可独立 | `services/model-gateway/` 内零 `import tracerag`，可 `git subtree split` 独立 |

### 非目标（明确不做）

- 多租户、账户体系、充值、计费结算；
- 管理后台 UI、模型市场；
- 路由策略学习、语义缓存、prompt 管理、内容审核；
- 向量库、索引、`spec` 语义（网关不认识"向量空间"，只认识 alias）；
- 把 traceRag 的业务字段（`gate`、`citations`、`doc_ids`）透传进网关。

---

## 3. 设计原则

1. **契约优先**：只实现 OpenAI 兼容 + Cohere rerank 两种公开格式；扩展只做加法（响应字段、`X-*` 头），不改语义。
2. **无状态**：P0 不落库。usage 走结构化日志与 Prometheus 指标；需要账本时由消费方自己的库承接。
3. **零依赖**：`fastapi` / `uvicorn` / `httpx` / `pydantic` / `pyyaml` / `prometheus-client`，不引入 ORM、不引入消息队列。
4. **最小表面积**：只做转发、限流、计量、观测。任何"业务策略"都进消费方，不进网关。
5. **可替换**：正因为走标准协议，将来整体换回 new-api / Bifrost 只需改 `base_url`。

---

## 4. 架构

```mermaid
flowchart LR
    subgraph consumers["消费方"]
        q["query :8081"]
        i["ingest :8082"]
        e["eval :8083"]
        d["demo BFF :8085"]
    end

    subgraph gw["model-gateway :8086"]
        auth["鉴权 / 路由"]
        reg["注册表 registry.yaml"]
        lim["限流（caller + vendor）"]
        meter["计量 / 计价"]
        obs["指标 / 日志"]
    end

    subgraph up["上游"]
        local["本地 :8770 embedding<br/>:8772 rerank"]
        sf["SiliconFlow<br/>chat / embedding / rerank"]
        other["（预留）其他厂商"]
    end

    consumers -->|"Bearer / X-API-Key"| auth
    auth --> reg --> lim --> meter
    meter --> local
    meter --> sf
    meter -.-> other
    meter --> obs
```

请求链路：鉴权 → alias 解析 → caller 限流 → vendor 并发闸 → 适配器转发（含重试/退避）→ usage 归一 → 计价 → 记录指标 → 返回。

---

## 5. 接口契约

| 方法 | 路径 | 用途 | 鉴权 |
|---|---|---|---|
| POST | `/v1/chat/completions` | 生成（支持 `stream`） | ✅ |
| POST | `/v1/embeddings` | 向量化 | ✅ |
| POST | `/rerank`（别名 `/v1/rerank`） | 精排（Cohere 格式） | ✅ |
| GET | `/v1/models` | 列出可用 alias 与能力 | ✅ |
| GET | `/health` | 存活 + 上游可达性 | ❌ |
| GET | `/metrics` | Prometheus | ❌ |

### 5.1 示例

**Embedding**

```json
POST /v1/embeddings
{"model": "qwen3-embedding-0.6b", "input": ["文本"], "encoding_format": "float", "dimensions": 1024}

200 {"object":"list","data":[{"index":0,"embedding":[...]}],
     "model":"qwen3-embedding-0.6b",
     "usage":{"prompt_tokens":12},
     "cost_cny":0.000006,"provider":"siliconflow","attempts":1}
```

**Rerank**

```json
POST /rerank
{"model":"qwen3-reranker-0.6b","query":"...","documents":["a","b"],"top_n":20}

200 {"results":[{"index":0,"relevance_score":0.91},{"index":1,"relevance_score":0.42}],
     "usage":{"documents":2,"characters":1024,"prompt_tokens":280},
     "cost_cny":0.00028,"provider":"siliconflow","attempts":1}
```

**Chat**：标准 OpenAI 响应，额外带 `cost_cny` / `provider` / `attempts`。

所有响应附带头：`X-Model-Alias`、`X-Provider`、`X-Cost-Cny`、`X-Upstream-Attempts`。

### 5.2 错误约定

```json
{"error":{"code":"rate_limited","message":"...","retry_after_s":0.8,"model":"qwen3-embedding-0.6b"}}
```

| HTTP | code | 含义 | 消费方处置 |
|---|---|---|---|
| 400 | `bad_request` | 请求体不合契约 | 不重试 |
| 401 | `unauthorized` | 网关 token 错/缺 | 不重试 |
| 404 | `model_not_found` | alias 未注册或 kind 不支持 | 不重试 |
| 429 | `rate_limited` | **caller 层**超限 | 退避重试 |
| 429 | `vendor_quota` | **上游**配额耗尽 | 退避或降级 |
| 502 | `upstream_error` | 上游 5xx / 协议异常 | 可重试 |
| 503 | `model_unavailable` | 所有 fallback 均失败 | 降级/拒答 |
| 504 | `upstream_timeout` | 单次尝试超时 | 可重试 |

**重试语义**：embedding / rerank 幂等，自动重试（默认 2 次，指数退避）；chat **只在连接失败时重试**，拿到 5xx 不重试，避免重复计费。

---

## 6. 模型注册表

单一 YAML，启动时加载，支持 `SIGHUP` 热重载。

```yaml
server:
  host: 127.0.0.1
  port: 8086
  token_env: MODEL_GATEWAY_TOKEN

providers:
  siliconflow:
    base_url: https://api.siliconflow.cn/v1
    key_env: SILICONFLOW_API_KEY
    kind: openai_compatible
  local-embed:
    base_url: http://127.0.0.1:8770
    kind: local_embed
  local-rerank:
    base_url: http://127.0.0.1:8772
    kind: local_rerank

models:
  - alias: qwen3-embedding-0.6b
    kind: embedding
    provider: siliconflow
    upstream_model: Qwen/Qwen3-Embedding-0.6B
    dim: 1024
    price: {unit: per_1k_token, input: 0.0005}
    limits: {rpm: 500, concurrency: 8, timeout_s: 60, retries: 2}
    fallbacks: [qwen3-embedding-0.6b-local]

  - alias: qwen3-embedding-0.6b-local
    kind: embedding
    provider: local-embed
    upstream_model: qwen3-embedding-0.6b
    dim: 1024
    price: {unit: per_1k_token, input: 0.0}
    limits: {rpm: 60, concurrency: 2, timeout_s: 300, retries: 1}

  - alias: qwen3-reranker-0.6b
    kind: rerank
    provider: siliconflow
    upstream_model: Qwen/Qwen3-Reranker-0.6B
    price: {unit: per_1k_token, input: 0.0008}
    limits: {rpm: 300, concurrency: 6, timeout_s: 60, retries: 2}
```

字段说明：

| 字段 | 必填 | 说明 |
|---|---|---|
| `alias` | ✅ | 业务与 `spec_id` 用的稳定名，发布后不改 |
| `kind` | ✅ | `chat` / `embedding` / `rerank` |
| `provider` | ✅ | 指向 `providers` 里的条目 |
| `upstream_model` | ✅ | 厂商真实模型名，只在这里出现 |
| `dim` | embedding 必填 | 返回维度校验，防止静默换模型 |
| `price.unit` | ✅ | `per_1k_token` / `per_1k_char` / `per_call` |
| `limits` | ✅ | `rpm` / `concurrency` / `timeout_s` / `retries` |
| `fallbacks` | ❌ | 失败后依次尝试的 alias 列表 |

> 注意：`query_prefix` / `doc_prefix` **属于消费方**（它们改变向量空间，是 spec 的一部分），网关不感知。

---

## 7. 适配器 SPI

```python
class Adapter(Protocol):
    kind: Literal["chat", "embedding", "rerank"]
    async def chat(self, req: ChatReq) -> ChatResp: ...
    async def embed(self, req: EmbedReq) -> EmbedResp: ...
    async def rerank(self, req: RerankReq) -> RerankResp: ...
    async def health(self) -> Health: ...
```

- 适配器只做「协议翻译 + 错误归一」，不加重试（重试在调用层统一做）；
- 目录：`adapters/openai_compatible.py`（SF、未来的 DashScope/DeepSeek 都归它）、`adapters/local_embed.py`、`adapters/local_rerank.py`（吸收本地非标 `/embed` 与 `results[].score`）；
- **新增厂商三步**：写 adapter（约 100–150 行）→ 注册表加一条 `providers` + 若干 `models` → 加一个契约测试。业务代码零改动。

---

## 8. 限流与配额

| 层 | 维度 | 目的 | 超限返回 |
|---|---|---|---|
| 入口层（已有 `gateway`） | API key / 用户 RPS | 保护自身 | 429 |
| caller 层（本服务） | token → alias 的 RPM + 并发 | 防单个消费方打爆某模型 | 429 `rate_limited` |
| vendor 层（本服务） | alias / provider 的 RPM/TPM + 并发 | 不透支厂商配额 | 429 `vendor_quota` |

- 算法沿用 `gateway/internal/ratelimit/limiter.go` 的懒补充令牌桶（单进程内存，不引 Redis）；
- vendor 层的并发用 `asyncio.Semaphore`，per alias；
- 上游返回 429 时**透传** `Retry-After`，并计入 vendor 层冷却（冷却期内直接本地拒绝，不打上游）。

---

## 9. 计量与计价

统一成一种内部结构，再按 `kind` 填：

```python
Usage = {
  "input_tokens": int | None,    # 厂商给了就用
  "output_tokens": int | None,   # 仅 chat
  "documents": int | None,       # 仅 rerank
  "characters": int | None,      # 兜底估算
}
Cost = price.unit 匹配后计算，保留 6 位小数
```

| kind | 首选口径 | 兜底（厂商不返回 usage 时） | 误差预期 |
|---|---|---|---|
| chat | `usage.prompt/completion_tokens` | 不可能缺 | — |
| embedding | `usage.prompt_tokens`（SF 有） | `字符数 / 1.6` 估算 | ≤10% |
| rerank | `usage.prompt_tokens`（SF 有） | `(query+docs) 字符数 / 1.6` | ≤15% |

**对账**：日志里每行带 `alias/usage/cost`，配一个离线脚本按天汇总，与厂商账单比对；偏差 >5% 报警。P0 不做账本表。

---

## 10. 可观测性

| 指标 | 标签 | 用途 |
|---|---|---|
| `modelgw_requests_total` | alias, provider, kind, status | 调用量与错误率 |
| `modelgw_latency_seconds` | alias, kind | 直方图，p50/p95 |
| `modelgw_upstream_attempts_total` | alias, result | 重试次数，识别不稳定上游 |
| `modelgw_tokens_total` | alias, kind, direction | 用量趋势 |
| `modelgw_cost_cny_total` | alias | 成本，接现有 `_QUERY_COST` 口径 |

日志字段（JSONL）：`ts / request_id / caller / alias / provider / kind / status / attempts / usage / cost_cny / latency_ms`。**不记录正文与密钥**。

---

## 11. 安全与部署

- 只绑 `127.0.0.1` / docker 内网，**不发布端口**；不对外网暴露；
- 消费方持网关 token（`MODEL_GATEWAY_TOKEN`），厂商密钥只在网关进程 env；
- 不落库、不写盘（除日志），容器只读根文件系统可选；
- 健康检查：`/health` 返回各 alias 的最近一次上游可达性（缓存 30s，避免探测风暴）；
- 单容器 + `restart: unless-stopped`；A 机资源预算：CPU 0.5 核、内存 256 MB 上限。

**故障兜底**：消费方保留「直连」配置（`base_url` 指向厂商原始地址 + 原 key）作为应急开关；网关挂掉时改配置回滚，不依赖发布。

---

## 12. 与 traceRag 的接线（只改配置）

| 项 | 改动 | 代码量 |
|---|---|---|
| `models.*.base_url` | 指向网关；`provider` 不变（复用现有 SF/Bailian 客户端） | 配置 |
| 密钥 | `SILICONFLOW_API_KEY` 换成网关 token | 环境变量 |
| `spec.model_id` | 用 alias（如 `qwen3-embedding-0.6b`），**不再随厂商改名** | 配置 |
| 成本进 trace | 从响应读 `cost_cny` / `X-Cost-Cny`，写 `request_traces.cost_cny` 与 `_QUERY_COST` | 约 30 行 |
| demo 预算 | 随上一条自动生效（`demo_usage_daily.cost_cny` 有数了） | 0 |

> 别名能让「换厂商不改 `spec_id`」，但**不代表向量可以复用**：换实现仍需 L1 对照，不一致就新建 spec + 蓝绿切换。

---

## 13. 独立化路径

### 13.1 代码边界（从第一天就守）

```text
services/model-gateway/
├── app/                 # 入口、鉴权、路由、中间件
├── adapters/            # 每家一个文件
├── core/                # registry / limiter / meter / errors
├── tests/               # 契约测试（httpx.MockTransport，不联网）
├── registry.example.yaml
├── Dockerfile
├── README.md
└── LICENSE              # MIT
```

- **禁止 `import tracerag`**；CI 加一条 `grep -r "tracerag" services/model-gateway/ || true` 检查（白名单只允许 README 里的说明文字）；
- 配置只走 `registry.yaml` + 环境变量，不读 traceRag 的 `config.yaml`；
- 不引用 traceRag 的迁移、表、字段。

### 13.2 抽取步骤（确认独立时执行）

```bash
git subtree split --prefix=services/model-gateway -b model-gateway-split
git push <new-remote> model-gateway-split:main
```

因为零交叉依赖，也可以直接拷贝目录 + 保留 LICENSE；两者都行。

### 13.3 版本与协议

- 在 traceRag 内为 `0.x`，独立后 `1.0`；
- 独立后仍保证：OpenAI `/v1/embeddings`、`/v1/chat/completions`、Cohere `/rerank`、`GET /v1/models`、`GET /health`、`GET /metrics`。

### 13.4 为什么自研而不是接现成的

| 方案 | 协议 | 迁移成本 | 问题 |
|---|---|---|---|
| new-api | AGPL-3.0 | 0.5 人日 | 协议传染风险（交付场景）；rerank 支持有已知小毛病；无法直接写 trace 成本 |
| Bifrost | Apache-2.0 | 1–2 人日 | 硅基流动需实测/自定义 provider |
| LiteLLM | MIT | 1–2 人日 | rerank 官方厂商表不含硅基流动 |
| 进程内 ModelClient | — | 2–3 人日 | 不能跨服务共用，密钥仍分散 |
| **自研（本文）** | MIT（自有） | 6–9 人日 | 长期维护由自己承担 |

选择自研的核心理由：**四家调用方共用 + 成本要进 trace + 要能独立成项目**，这三点现成中间件都不直接满足，胶水代码不比自研少。

---

## 14. 里程碑与工作量

### P0 · 打通（约 4 人日）

| 任务 | 产出 | 验收 |
|---|---|---|
| 骨架 + registry + 鉴权 | `app/`、`core/registry.py` | `GET /v1/models` 列出 alias |
| 适配器：SF（chat/embed/rerank）+ 本地（embed/rerank） | `adapters/` | 三个接口 curl 200，维度/排序正确 |
| caller 限流 + vendor 并发 | `core/limiter.py` | 压测触发 429，`reason` 可区分 |
| usage / cost 回传 | `core/meter.py` | 响应含 `usage`、`cost_cny` |
| 指标 | `/metrics` | 五个指标有数 |
| 测试 | `tests/` | 契约测试全绿，不联网 |

### P1 · 接线与上线（约 4 人日）

| 任务 | 产出 | 验收 |
|---|---|---|
| traceRag 接线 | 配置 + 30 行成本读取 | `request_traces.cost_cny` 非 0 |
| demo 预算联动 | 无代码 | 调低预算后第 N 次 429 |
| fallback + 冷却 | `core/fallback.py` | 停掉本地服务后自动降级/正确报错 |
| 对账脚本 | `scripts/reconcile.py` | 与 SF 账单偏差 <5% |
| 部署 + 文档 | `Dockerfile`、README | A 机容器 healthy，重启自愈 |
| 评测对照 | `bench/reports/` | L1/L2/L3 与直连无显著差异 |

### 扩展成本

| 新增厂商 | 工作量 |
|---|---|
| OpenAI 兼容（DashScope/DeepSeek/任意） | 0（已在 `openai_compatible` 覆盖），只加注册表 |
| 非标协议（如本地 `/embed`） | 0.5–1 人日 |

---

## 15. 验收标准（准出）

1. `curl` 三接口均 200，字段与第 5 节一致；错误码表逐条可复现；
2. 停掉本地 8772 → rerank 自动 fallback 或返回 `model_unavailable`，**不 500**；
3. 两种 429 的 `code` 可区分，且 `Retry-After` 合理；
4. `request_traces.cost_cny > 0`，月度对账偏差 <5%；
5. L1 300 / L2 315 / L3 100 与直连对照：hit@1、AUC、answer 三项差值在噪声内（|Δ| ≤ 0.01），并出具 `bench/reports/` 报告；
6. `pytest` / `ruff` / `mypy` 全绿；网关自身测试不依赖网络。

---

## 16. 风险与回滚

| 风险 | 影响 | 处置 |
|---|---|---|
| 单点 | 网关挂 → 三个服务全挂 | healthcheck + `restart` + 消费方直连应急开关 |
| 计价偏差 | 预算失准 | 月度对账，偏差 >5% 报警 |
| 自研维护 | 出事自己修 | 明确"只做转发/计量/限流"，拒绝功能扩张 |
| 多一跳延迟 | +1–3ms | 只走内网；可接受 |
| 流式遗漏 | 后续返工 | P0 就做 `stream=true` 透传 |
| 热重载出错 | 注册表写错导致启动失败 | 加载校验失败时保留旧配置并告警 |

**回滚**：配置切回厂商原始 `base_url` + 原 key，30 秒内完成，无需回滚镜像。

---

## 17. 未决问题

| # | 问题 | 建议 |
|---|---|---|
| Q1 | 是否只做内网（不对外）？ | 是；不对公网暴露，也不做 TLS |
| Q2 | 流式 P0 还是 P1？ | P0 做透传，避免返工 |
| Q3 | rerank 计价单位？ | 默认 `per_1k_token`，缺失时按字符估算兜底 |
| Q4 | 部署在 A 还是 B？ | A（与 query 同机，不走跨地域网络）；B 只作备用 |
| Q5 | 是否提供 UI？ | 不做；`/v1/models` + `/metrics` 足够 |

---

## 18. 附：与现有代码的对应关系

| 现有位置 | 迁移后 |
|---|---|
| `src/tracerag/providers/embedding/{bailian,siliconflow,http_local}.py` | 协议逻辑上移到 `adapters/`；traceRag 只保留一个薄客户端 |
| `src/tracerag/providers/rerank/*` | 同上 |
| `src/tracerag/providers/llm/openai_compatible.py` | 保留为客户端；网关侧另行实现 |
| `gateway/internal/ratelimit/limiter.go` | 算法参照，不共用代码（不同语言） |
| `api/app.py::_cost_cny` | 改为读网关返回的 `cost_cny`，保留本地回退 |
| `deploy/Dockerfile.*` | 新增 `Dockerfile.modelgw` |

> 迁移期间两套并存：网关只做新增，不删旧 provider；确认无回归后再删。
