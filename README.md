# RAG 智能知识库

[![CI](https://github.com/Taler97/Rag/actions/workflows/ci.yml/badge.svg)](https://github.com/Taler97/Rag/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.12%2B-3776AB)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Docker](https://img.shields.io/badge/docker-compose-2496ED)](docker-compose.yml)

> 一个可验证、可回滚、可增长的私有 RAG 知识库引擎。

面向企业内部的文档问答、制度检索、技术资料助手。项目重点不是再做一个聊天框，而是让每一次回答都有证据、每一次调参都有对照、每一次语料变化都可回滚。

**English**: A private RAG knowledge-base engine with answerability gating, citation checks, trace attribution, canary/guardrail rollback, and corpus-growth probes.

## 目录

- [这是什么](#这是什么)
- [为什么选择这个项目](#为什么选择这个项目)
- [功能](#功能)
- [架构](#架构)
- [快速开始](#快速开始)
- [配置](#配置)
- [使用](#使用)
- [评测](#评测)
- [项目结构](#项目结构)
- [开发与测试](#开发与测试)
- [部署](#部署)
- [Roadmap](#roadmap)
- [限制与非目标](#限制与非目标)
- [FAQ](#faq)
- [参与贡献](#参与贡献)
- [安全](#安全)
- [License](#license)
- [致谢](#致谢)

## 这是什么

RAG 智能知识库是一个面向私有文档的检索增强生成（RAG）系统，提供：

- 文档解析与入库、父块/子块切分、向量化与索引版本；
- 向量召回 + 精排 + 可答性闸门 + 生成 + 引用校验；
- 每次请求的 trace、延迟、成本、失败阶段归因；
- 评测、shadow、canary、护栏、自动回滚、配置版本；
- 语料增长探针、蓝绿重建、入库后质量阻断。

它不是模型训练框架，也不是通用聊天平台；它解决的是「文档问答系统上线后，怎么证明它可靠、怎么安全地改、怎么随语料增长」这三个工程问题。

## 为什么选择这个项目

### 1. 效果可证明

普通 RAG Demo 只展示一个回答；本项目同时给出检索命中、排序质量、闸门判定、引用支持、失败阶段和实验记录。每个结论都能回到数据，而不是「感觉好多了」。

### 2. 变更可回滚

从 prompt、召回参数到 rerank 融合策略，都能通过 shadow 回放和 canary 对照验证；护栏越界自动回滚，冷却期与周预算防止反复抖动。

### 3. 成本可控

- 本地 embedding / rerank，避免每次检索都调用云端；
- 按 query 记录 token 成本；
- 护栏直接限制单次成本与 p95；
- 低流量场景不做 bandit，不烧无意义的实验流量。

### 4. 数据可控

- PostgreSQL + pgvector 单库，可私有化；
- 模型可本地部署，也可切换云 API；
- 不依赖外部 SaaS 才能跑通；
- 适合制度、研发、客服等敏感文档。

### 5. 能随语料演进

文档从 100 篇涨到 1000 篇时，很多系统会静默退化。本项目用固定探针、蓝绿重建、入库阻断，把「增长」变成可验收的工程流程。

### 6. 工程交付完整

- 4 个服务边界：Gateway / Query / Ingest / Eval；
- 数据库迁移、配置版本、任务队列端口；
- 91 个单元测试通过，4 个跳过；集成测试 95 个通过；
- GitHub Actions 跑 ruff、mypy、pytest、go vet、go test；
- 有部署脚本、runbook、开发指南和评测报告。

### 与普通 RAG Demo 对比

| 维度 | 普通 RAG Demo | 本项目 |
|---|---|---|
| 回答 | 能生成 | 生成 + 引用 + 拒答 |
| 问题定位 | 看日志 | trace + 阶段归因 |
| 调参 | 手工试 | 评测 + shadow + canary |
| 变坏 | 很难发现 | 护栏 + 自动回滚 |
| 语料增长 | 重新导入 | 探针 + 蓝绿 + 阻断 |
| 数据 | 依赖云 | 本地优先，可切换 |

## 功能

### 可解释检索

- 向量召回 + 精排，支持父子块与精确引用；
- trace 记录召回、rerank、gate、生成、引用校验的耗时与结果；
- 支持 `request_id` 回查完整链路，定位「没召回」「排错了」「生成了但没引用」。

### 可答性闸门

回答前判断证据是否足够，输出 `full` / `partial` / `none`：

| 判定 | 行为 |
|---|---|
| full | 正常回答，附引用 |
| partial | 只回答有证据的部分，明确缺口 |
| none | 拒答，不编造 |

### 引用与支持检查

- 校验引用编号是否存在、是否真的被答案使用；
- 可选 NLI 判断证据是否支持答案句子；
- 输出引用列表、未使用引用、未知引用、支持率。

### 评测、归因、反馈

- L1 检索指标：hit@1 / hit@5 / MRR；
- L2 闸门与上下文指标；
- L3 答案正确性、引用支持、反事实；
- 失败样本归因到检索、排序、闸门、上下文、生成；
- 用户反馈写回 trace，作为下一轮抽样与归因输入。

### 变更安全

```text
shadow 回放（不碰真实流量）
  → canary 小流量对照
  → p95 / 成本 / 回答率护栏
  → 越界自动回滚
  → 冷却期与周预算防振荡
```

- 实验按 `request_id + experiment_id` 稳定分桶；
- 护栏越界写 `rolled_back`，API 自动回 control；
- 7 天同参数冷却、30 天 2 次回滚冻结、每周变更预算；
- 配置版本作为审计与回滚锚点。

### 语料增长与蓝绿

- 固定探针集，入库前后自动对比 hit@1 / hit@5 / p95；
- 语料 ×3 演练识别「文档变多但质量下降」；
- `rag rebuild` 支持 legacy IR 与 RGB 两类目标库重建；
- 探针通过才建议切换，失败保留现场。

### 运营面板

- 动态 HTML 面板：trace、gate、arm、实验、失败类型、配置版本、探针；
- 静态导出：`rag dashboard --out dashboard.html`；
- 常用命令：`rag search`、`rag probe`、`rag canary`、`rag params`、`rag config`、`rag autopilot`、`rag rebuild`。

## 架构

```mermaid
flowchart LR
  Client[Client / Web] --> Gateway[Go Gateway :8080]
  Gateway --> Query[Query Service :8081]
  Gateway --> Ingest[Ingest Service :8082]
  Query --> PG[(PostgreSQL 16 + pgvector)]
  Ingest --> PG
  EvalAPI[Eval API :8083] --> PG
  EvalWorker[Eval Worker] --> PG
  Query --> Models[Embedding / Rerank / LLM]
  Ingest --> Models
```

- Gateway：鉴权、路由、统一入口；
- Query：检索、闸门、生成、引用校验、trace；
- Ingest：解析、切分、向量化、入库、蓝绿重建；
- Eval：评测、shadow、canary、护栏、控制器、探针、面板；
- PostgreSQL：文档、chunk、embedding、trace、实验、配置版本；
- 模型服务：本地 OpenAI 兼容服务，或云 API。

## 快速开始

### 环境要求

| 依赖 | 版本 |
|---|---|
| Python | 3.12+ |
| PostgreSQL | 16 + pgvector |
| Docker | 可选，用于数据库或整套服务 |
| 模型服务 | 默认 `http://127.0.0.1:8770`，提供 embedding / rerank |
| LLM API | DeepSeek 或 DashScope |

### 方式一：Docker Compose

```bash
git clone https://github.com/Taler97/Rag.git
cd Rag
cp .env.example .env
# 编辑 .env：DASHSCOPE_API_KEY、GATEWAY_API_KEY
docker compose up -d --build
```

入口：

```text
http://127.0.0.1:8080/health
```

说明：

- Compose 的 `ingest` 通过 `host.docker.internal:8770` 访问宿主机模型服务；Linux 需要在 compose 中增加 `extra_hosts: ["host.docker.internal:host-gateway"]`；
- Compose 默认只暴露 Gateway 的 `8080`；面板需要额外映射 `127.0.0.1:8083:8083` 或按方式二启动；
- 生产环境请把模型服务换成独立网关，不要把 GPU 服务直接暴露给公网。

### 方式二：本地开发

```bash
git clone https://github.com/Taler97/Rag.git
cd Rag
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
cp .env.example .env
cp config.example.yaml config.yaml
docker compose up -d rag-postgres
python -m rag.cli migrate
```

确保模型服务已启动在 `127.0.0.1:8770`，然后导入 IR：

```bash
python -m rag.cli ingest-ir --ir <your.ir.json> --activate
```

启动 Query API：

```bash
python -m uvicorn rag.api.app:app --host 127.0.0.1 --port 8081
```

第一次提问：

```bash
curl -X POST http://127.0.0.1:8081/v1/query \
  -H "Content-Type: application/json" \
  -d '{"query":"这份制度适用于哪些人？"}'
```

启动质量面板：

```bash
python -m uvicorn rag.eval.api:app --host 127.0.0.1 --port 8083
```

打开 `http://127.0.0.1:8083/v1/dashboard`。

### 验证

```bash
curl http://127.0.0.1:8081/health
curl http://127.0.0.1:8083/v1/dashboard/data
```

预期：`/health` 返回 200；面板数据包含 trace、gate、实验与探针。

## 配置

配置来源优先级：环境变量 > `.env` > `config.yaml` > `config.example.yaml`。

### 常用环境变量

| 变量 | 说明 |
|---|---|
| `RAG_CONFIG` | 配置文件路径，默认 `config.yaml` |
| `RAG_DATABASE__DSN` | PostgreSQL DSN |
| `DASHSCOPE_API_KEY` | DashScope / 百炼 key |
| `DEEPSEEK_API_KEY` | DeepSeek key |
| `GATEWAY_API_KEY` | Gateway 鉴权 key |
| `RAG_MODELS__EMBEDDING__PROVIDER` | `local` / `bailian` |
| `RAG_MODELS__RERANK__PROVIDER` | `local` / `bailian` |
| `RAG_MODELS__LLM__PROVIDER` | `deepseek` / `dashscope` |
| `RAG_CANARY__ENABLED` | 是否启用 canary，默认 `false` |
| `RAG_DASHBOARD__REFRESH_SECONDS` | 面板自动刷新秒数，`0` 关闭 |

### 关键配置段

```yaml
database:
  dsn: postgresql://rag@127.0.0.1:15432/rag
models:
  embedding:
    provider: local
    base_url: http://127.0.0.1:8770
  rerank:
    provider: local
    base_url: http://127.0.0.1:8770
canary:
  enabled: false
dashboard:
  refresh_seconds: 10
```

完整字段见 `config.example.yaml`。

## 使用

### CLI

| 命令 | 作用 |
|---|---|
| `rag migrate` | 应用数据库迁移 |
| `rag ingest-ir --ir <file> --activate` | 导入解析产物 |
| `rag search <query>` | 命令行检索 |
| `rag probe --queries <jsonl>` | 跑固定探针 |
| `rag shadow --limit 300` | 回放 trace，评估排序策略 |
| `rag canary start` / `tick` | 创建 / 检查 canary |
| `rag params seed` / `list` | 初始化 / 查看参数注册表 |
| `rag config show` / `create` / `activate` | 配置版本 |
| `rag autopilot propose` / `escalate` | 热参数建议 / 冷变更建议 |
| `rag dashboard --out dashboard.html` | 导出静态面板 |
| `rag rebuild --target-dsn <dsn> ...` | 蓝绿重建目标库 |

### HTTP API

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/v1/query` | 提问，返回答案、引用、gate、trace 字段 |
| `POST` | `/v1/feedback` | 写回用户反馈 |
| `GET` | `/v1/traces/{request_id}` | 回查单次请求 |
| `GET` | `/health` | 健康检查 |
| `GET` | `/v1/dashboard` | 质量面板 HTML |
| `GET` | `/v1/dashboard/data` | 面板 JSON |

### 面板

动态面板每次请求重新读库，默认 10 秒刷新；静态面板适合归档和发版评审：

```bash
rag dashboard --out bench/reports/dashboard.html
```

## 评测

当前 300 条 benchmark query（机器 query，不是生产流量）：

| 配置 | hit@1 | hit@5 | MRR |
|---|---:|---:|---:|
| 本地 rerank | 0.670 | 0.900 | 0.771 |
| 云端校准 | 0.763 | 0.960 | 0.851 |

这说明链路与评测可靠，但本地 reranker 与云端仍有差距。我们选择把差距写出来，而不是用单一漂亮数字掩盖。

评测集、探针和报告在 `bench/`，包括：

- `bench/datasets/`：query、qrels、探针；
- `bench/reports/`：shadow、gate、RRF、蓝绿、soak；
- `rag probe`：语料增长前后对比；
- `rag eval-rgb`：引文与反事实评测。

## 项目结构

```text
.
├── gateway/              # Go Gateway
├── src/rag/              # Python 服务与领域逻辑
│   ├── api/              # Query API
│   ├── ingestion/        # Ingest API / worker / pipeline
│   ├── eval/             # 评测、shadow、canary、控制器、面板
│   ├── retrieval/        # 召回与精排
│   ├── answer/           # 闸门、生成、引用校验
│   ├── providers/        # embedding / rerank / LLM / NLI 适配器
│   └── store/            # PostgreSQL 访问与迁移
├── migrations/           # SQL migrations
├── bench/                # 数据集、探针、评测报告
├── deploy/               # Dockerfile、部署脚本
├── docs/                 # 开发指南、runbook、数据说明
├── tests/                # pytest
├── docker-compose.yml
├── config.example.yaml
└── pyproject.toml
```

## 开发与测试

```bash
pip install -e ".[dev]"
ruff check src tests
mypy src
pytest
```

带 PostgreSQL 的集成测试：

```bash
export RAG_TEST_DSN=postgresql://rag@127.0.0.1:15432/rag_test
pytest
```

当前基线：91 passed / 4 skipped；集成环境 95 passed。CI 配置见 `.github/workflows/ci.yml`。

## 部署

- 单机 Docker Compose：`docker compose up -d --build`；
- Eval API + Worker 24/7：`bash deploy/run-eval.sh`；
- 生产环境建议：PostgreSQL 独立、模型服务独立、面板只绑定内网；
- 部署细节见 [`deploy/README.md`](deploy/README.md) 与 [`docs/runbook.md`](docs/runbook.md)。

## Roadmap

| 里程碑 | 内容 | 状态 |
|---|---|---|
| M0 | 配置、迁移、trace、任务队列 | 完成 |
| M1 | 检索、生成、反馈、评测 | 完成 |
| M2 | shadow、canary、护栏、自动回滚、参数注册表 | 完成 |
| M3 | 闸门/上下文控制器、探针、蓝绿重建 | 代码完成；24h 长跑待观察 |
| M4 | 生产化：监控、告警、真实流量验收 | 进行中 |

## 限制与非目标

- 当前 benchmark 是机器 query，不代表生产分布；
- 本地 reranker 与云端仍有差距；
- Ingest HTTP 上传仍是骨架，生产导入优先用 CLI；
- 不做多租户、SSO、审计合规；
- 不做 GraphRAG / RAPTOR / 多轮 agentic 检索；
- 不做低流量下的 bandit；
- 不做 6+ 服务，不上 K8s；
- v1 不引入 RabbitMQ / Kafka / Redis。

## FAQ

### 面板返回 503

检查数据库 DSN、`rag migrate` 是否执行、`request_traces` 是否有 `arm` 列（迁移 0005）。

### 查询时报模型连接失败

确认 `http://127.0.0.1:8770` 的 embedding / rerank 服务已启动；或把 `models.*.provider` 改为云端并配置 key。

### Docker 里访问不到宿主机模型

Linux 增加 `extra_hosts: ["host.docker.internal:host-gateway"]`；生产环境不要依赖宿主机，改为独立模型网关。

### 为什么测试有 skipped

没有设置 `RAG_TEST_DSN` 时，需要 PostgreSQL 的集成测试会跳过；设置后应全部通过。

## 参与贡献

欢迎 issue、PR 和评测报告。开始前请阅读：

- [`CONTRIBUTING.md`](CONTRIBUTING.md)：分支、提交、评测要求；
- [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md)：社区行为准则；
- [`docs/development-guide.md`](docs/development-guide.md)：架构与设计决策；
- [`docs/runbook.md`](docs/runbook.md)：运行与排障。

涉及检索、切分、embedding、闸门、生成、引用规则的改动，必须附评测报告。

## 安全

请不要在 issue 中提交密钥、DSN、服务器凭据或未脱敏语料。漏洞报告方式见 [`SECURITY.md`](SECURITY.md)。

## License

MIT License，见 [`LICENSE`](LICENSE)。

## 致谢

- [pgvector](https://github.com/pgvector/pgvector)：PostgreSQL 向量检索；
- [FastAPI](https://fastapi.tiangolo.com/) / [Pydantic](https://docs.pydantic.dev/)：Python 服务；
- Qwen3-Embedding、bge-reranker、Erlangshen NLI：本地模型基线；
- DeepSeek、DashScope：云端 LLM / 校准；
- 所有提交 issue、报告和评测数据的贡献者。

---

如果这个项目对你有帮助，欢迎 star、提 issue，或用它跑一遍自己的文档评测。
