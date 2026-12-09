# traceRag

[![CI](https://github.com/Taler97/traceRag/actions/workflows/ci.yml/badge.svg)](https://github.com/Taler97/traceRag/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.12%2B-3776AB)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Docker](https://img.shields.io/badge/docker-compose-2496ED)](docker-compose.yml)

> 一个可验证、可回滚、可增长的私有 RAG 知识库引擎。

面向企业内部的文档问答、制度检索、技术资料助手。重点不是再做聊天框，而是让回答有证据、调参有对照、语料变化可回滚。

**English**: A private RAG engine with answerability gating, citation checks, trace attribution, canary rollback, and corpus-growth probes.

> 项目名为 **traceRag**；CLI 为 `tracerag`，环境变量前缀为 `TRACERAG_`，Python 包为 `tracerag`；数据库 schema 仍为 `rag`。

> 不兼容变更：旧的 `rag` 命令和 `RAG_` 环境变量前缀已移除；升级时请更新命令与 `.env`。

![Architecture](https://raw.githubusercontent.com/Taler97/traceRag/main/docs/architecture-v1.png)

## 在线演示

**https://demo.carboncc.xyz**

基于固定语料的公开演示站（33 份政策与能源文档），注册后每日 10 次提问额度。可以现场验证：

- **引用可查**：引用带页码，点击直接回到原文位置并高亮；
- **范围提问**：只在选定的一份或几份文档内检索，找不到就拒答，不跨范围补证据；
- **不知道就拒答**：三态闸门（可回答 / 部分可答 / 拒答）；
- **文档预览与下载**：在线查看解析后的正文，下载原文；
- **历史回放**：刷新或重登后恢复上次回答，不重新调用模型。

## 演示教程

按顺序走一遍，大约 3 分钟。

1. **打开站点**：https://demo.carboncc.xyz
2. **注册 / 登录**：邮箱 + 密码（至少 8 位）→ 发送验证码 → 填入 6 位邮箱验证码；已有账号直接登录（图形验证码）。
3. **提第一个问题**：点示例「储能配置规模」，或自己输入。右上角显示「今日 N/10」。
4. **查引用**：答案下方的引用是 `[1] 文档标题 · p.3`，点一下会打开文档并定位到该页、高亮对应段落。
5. **缩小范围**：点提问框上方的「范围：全部文档」，勾选一份或几份（也可按「政策文件 / 论文 / 人民日报 / 中国能源报」整组选）；再问一次，系统只在所选范围内检索。
6. **验证拒答**：问一个语料里没有的问题，例如「今天天气怎么样？」——系统会明确拒答，而不是编造。
7. **下载原文**：在文档预览页右上角点「下载原文」，文件名就是文档标题。
8. **刷新页面**：最近提问会自动恢复上次回答，不重新生成、不消耗额度；顶部「最近提问」可点开任意一条回放。
9. **额度**：普通账号每日 10 次，次日 00:00（北京时间）恢复。

> 演示语料固定为 33 份公开文档，不开放上传；提问会写入 trace 用于质量分析。

## 为什么选择它

- **可证明**：检索、闸门、引用、失败阶段都有指标和 trace；
- **可回滚**：shadow → canary → 护栏 → 自动回滚；
- **可增长**：固定探针 + 蓝绿重建 + 入库阻断；
- **可私有化**：PostgreSQL + pgvector，模型可本地可云端。

## 功能

- **可解释检索**：向量召回 + 精排 + 父子块 + 精确引用；
- **可答性闸门**：`full` / `partial` / `none`，不知道就拒答；
- **引用校验**：引用是否存在、是否被使用、可选 NLI 支持检查；
- **评测闭环**：L1/L2/L3 指标、失败归因、反馈写回；
- **变更安全**：shadow、canary、成本/p95/回答率护栏、自动回滚；
- **语料增长**：探针、×3 演练、`tracerag rebuild` 蓝绿重建；
- **运营面板**：trace、gate、实验、失败类型、配置版本、探针。
- **认证中心**：邮箱验证码注册、图形验证码登录、JWT/刷新令牌签发。

## 核心概念

三件事决定了它和“普通 RAG 聊天框”的区别，细节各有一份文档：

- **能答与能拒**：生成前先过结构化闸门，判 `full / partial / none`，不知道就拒答——
  见 [docs/answerability.md](docs/answerability.md)；
- **能看 trace**：一次请求记录候选、分数、判决、上下文、引用和成本，可回查、可回放——
  见 [docs/trace.md](docs/trace.md)；
- **gold 的作用**：gold 是离线校准与归因的参照系，**不参与在线回答**——
  见 [docs/gold.md](docs/gold.md)。

## 架构

```mermaid
flowchart LR
    subgraph callers["调用方"]
        agent["Agent / 业务系统"]
        demo["Demo BFF<br/>独立部署，不入库"]
    end

    subgraph edge["入口"]
        caddy["Caddy / Nginx<br/>HTTPS（可选）"]
        gw["Gateway :8080<br/>鉴权 · 限流 · 路由"]
    end

    subgraph svc["服务"]
        auth["Auth :8084<br/>注册 · 登录 · JWT"]
        query["Query :8081<br/>检索 · 闸门 · 生成 · 引用校验"]
        ingest["Ingest :8082 + Worker<br/>解析 · 切块 · 向量化"]
        eval["Eval :8083 + Worker<br/>L1/L2/L3 · 探针 · 归因"]
    end

    subgraph data["数据"]
        pg[("PostgreSQL 16 + pgvector<br/>语料 · 索引 · trace · 配置")]
    end

    subgraph models["模型（本地或云端）"]
        emb["Embedding"]
        rer["Rerank"]
        llm["LLM"]
        nli["NLI（可选）"]
    end

    agent --> gw
    demo --> gw
    caddy --> gw
    gw --> auth
    gw --> query
    gw --> ingest
    auth --> pg
    query --> pg
    ingest --> pg
    eval --> pg
    query --> emb
    query --> rer
    query --> llm
    query --> nli
    ingest --> emb
```

CLI 与运维脚本（`tracerag migrate` / `ingest-ir` / `eval-l2` 等）直接读写 PostgreSQL，不经过网关。

> Query 服务是**单轮无状态**的：一次请求只由 `query`、`doc_ids`、`top_k` 决定，不读会话历史；
> 指代消解与多轮编排由调用方（Agent）负责。`session_id` 仅用于 trace 分组，不参与判定。

详见 [docs/architecture.md](docs/architecture.md)。

## 数据流

```mermaid
flowchart TD
    subgraph ask["问答链路：单轮无状态"]
        q0["问题"] --> q1["调用方改写为自包含 query"]
        q1 --> q2["Query Service<br/>query · doc_ids · top_k"]
        q2 --> q3["向量化"]
    q3 --> q4["向量召回<br/>按 doc_ids 过滤"]
        q4 --> q5["RRF 融合 + 精排"]
        q5 --> q6["可答性闸门<br/>required / covered / missing"]
        q6 -->|"none"| r1["拒答 + 缺口说明"]
        q6 -->|"full / partial"| q7["生成答案"]
        q7 --> q8["引用校验 + NLI 支持检查"]
        q8 --> q9["写 trace<br/>候选 · 耗时 · 成本"]
        q9 --> out["答案 · 引用 · 闸门 · trace_id"]
    end

    subgraph ingest["入库链路：离线 / 蓝绿"]
        i1["PDF / 解析产物 IR"] --> i2["解析为块<br/>页码 · 章节 · 父子关系"]
        i2 --> i3["结构化切块"]
        i3 --> i4["Embedding"]
        i4 --> i5["写入新的 index_version"]
        i5 --> i6["探针与基线对比"]
        i6 -->|"通过"| i7["激活，可回滚"]
        i6 -->|"退化"| i8["阻断"]
    end

    subgraph loop["反馈与评测闭环"]
        e1["trace / 用户反馈"] --> e2["L1 / L2 / L3 指标"]
        e2 --> e3["失败归因"]
        e3 --> e4["配置版本 · shadow · canary"]
        e4 --> e1
    end
```

## 快速开始

要求：Docker Compose v2。模型默认走本地 embedding/rerank 服务（`127.0.0.1:8770`）加云端 LLM，改 `.env` 即可替换。

```bash
git clone https://github.com/Taler97/traceRag.git
cd traceRag
python scripts/gen_env.py          # 生成 .env，随机填入三个必需密钥（缺失时 compose 会直接拒绝启动）
docker compose up -d --build
```

**入口只有网关 `http://127.0.0.1:8080`。** query / ingest / eval / auth 都不对外发布端口，
所以不存在"照着文档直连 8081 得到一个无鉴权端点"的走法。

导入文档并激活（把 `$PWD/docs` 换成你自己的 PDF / Markdown 目录，目录会递归处理）：

```bash
docker compose run --rm -v "$PWD/docs:/data:ro" ingest tracerag ingest /data --activate
```

提问：

```bash
KEY=$(grep ^GATEWAY_API_KEY .env | cut -d= -f2)
curl -X POST http://127.0.0.1:8080/v1/query \
  -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"query":"这份制度适用于哪些人？"}'
```

网关接受两种调用方：

| 调用方 | 凭证 | 说明 |
|---|---|---|
| 机器（CLI / 定时任务 / 其他服务） | `X-API-Key: <GATEWAY_API_KEY>` | 单个共享密钥 |
| 终端用户 | `Authorization: Bearer <access token>` | 由 `POST /v1/auth/login` 签发；网关本地验签（HS256），不做多一跳 introspection |

两种凭证都没有时网关返回 `401`，超过限流返回 `429` + `Retry-After`。

完全离线跑通链路（不需要任何云 key，也不评估答案质量）：

```bash
docker compose -f docker-compose.yml -f docker-compose.demo.yml up -d --build
```

完整安装、配置、排障见 [docs/getting-started.md](docs/getting-started.md)。

## 文档

| 文档 | 内容 |
|---|---|
| [docs/getting-started.md](docs/getting-started.md) | 安装、Docker、配置、第一次查询 |
| [docs/configuration.md](docs/configuration.md) | 环境变量、YAML、模型 provider |
| [docs/usage.md](docs/usage.md) | CLI、HTTP API、面板、常用流程 |
| [docs/architecture.md](docs/architecture.md) | 服务边界、请求链路、数据模型 |
| [docs/answerability.md](docs/answerability.md) | 闸门判决、拒答策略、degraded 处理 |
| [docs/trace.md](docs/trace.md) | 一次请求留下什么、怎么回查、能用来做什么 |
| [docs/gold.md](docs/gold.md) | gold 的角色、冷启动、反馈沉淀 |
| [docs/evaluation.md](docs/evaluation.md) | 指标、benchmark、探针、报告 |
| [docs/operations.md](docs/operations.md) | 部署、24/7、升级、排障 |
| [docs/auth.md](docs/auth.md) | 注册、登录、图形/邮箱验证码、JWT 签发 |
| [docs/status.md](docs/status.md) | Roadmap、限制、FAQ |
| [CONTRIBUTING.md](CONTRIBUTING.md) | 分支、提交、评测要求 |
| [SECURITY.md](SECURITY.md) | 漏洞报告 |

## 状态

- **M0–M2**：完成；
- **M3**：代码完成，legacy/RGB 蓝绿演练通过，24h 长跑待观察；
- **M4-A**：Eval 服务已 24/7 容器化，5 分钟部署 soak 通过；外部告警与真实流量验收待做。

测试基线：**99 passed / 5 skipped**（无 DB）；带 PostgreSQL 集成 **104 passed**。

## 限制

- benchmark 是机器 query，不代表生产分布；本地 reranker 与云端仍有差距；
- Ingest HTTP 上传仍是骨架，生产导入优先用 CLI；
- 不做多租户、SSO、K8s、在线 bandit；
- 适合私有文档、质量敏感、低到中等 QPS 的场景。

更多见 [docs/status.md](docs/status.md)。

## 参与贡献

欢迎 issue、PR 和评测报告。涉及检索、切分、embedding、闸门、生成、引用规则的改动，必须附评测报告。

请阅读 [CONTRIBUTING.md](CONTRIBUTING.md) 和 [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)。

## License

MIT，见 [LICENSE](LICENSE)。

---

如果这个项目对你有帮助，欢迎 star、提 issue，或用它跑一遍自己的文档评测。
