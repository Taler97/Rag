# traceRag

[![CI](https://github.com/Taler97/Rag/actions/workflows/ci.yml/badge.svg)](https://github.com/Taler97/Rag/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.12%2B-3776AB)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Docker](https://img.shields.io/badge/docker-compose-2496ED)](docker-compose.yml)

> 一个可验证、可回滚、可增长的私有 RAG 知识库引擎。

面向企业内部的文档问答、制度检索、技术资料助手。重点不是再做聊天框，而是让回答有证据、调参有对照、语料变化可回滚。

**English**: A private RAG engine with answerability gating, citation checks, trace attribution, canary rollback, and corpus-growth probes.

> 项目名为 **traceRag**；CLI 为 `tracerag`，环境变量前缀为 `TRACERAG_`，Python 包为 `tracerag`；数据库 schema 仍为 `rag`。

> 不兼容变更：旧的 `rag` 命令和 `RAG_` 环境变量前缀已移除；升级时请更新命令与 `.env`。

![Architecture](docs/architecture-v1.png)

## 在线演示

**https://demo.carboncc.xyz**

基于固定语料的公开演示站（33 份政策与能源文档），注册后每日 10 次提问额度。可以现场验证：

- **引用可查**：引用带页码，点击直接回到原文位置并高亮；
- **范围提问**：只在选定的一份或几份文档内检索，找不到就拒答，不跨范围补证据；
- **不知道就拒答**：三态闸门（可回答 / 部分可答 / 拒答）；
- **文档预览与下载**：在线查看解析后的正文，下载原文；
- **历史回放**：刷新或重登后恢复上次回答，不重新调用模型。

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

## 架构

```text
Client → Go Gateway :8080
          ├── Auth Service :8084 → PostgreSQL
          ├── Query Service :8081 → PostgreSQL / 模型服务
          └── Ingest Service :8082 → PostgreSQL / 模型服务
Eval API :8083 + Worker → PostgreSQL
```

详见 [docs/architecture.md](docs/architecture.md)。

## 快速开始

要求：Python 3.12+、PostgreSQL 16 + pgvector、一个 OpenAI 兼容的 embedding/rerank 服务（默认 `127.0.0.1:8770`）。

```bash
git clone https://github.com/Taler97/Rag.git
cd Rag
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
cp .env.example .env
cp config.example.yaml config.yaml
docker compose up -d rag-postgres
tracerag migrate
tracerag ingest-ir --ir <your.ir.json> --activate
python -m uvicorn tracerag.api.app:app --port 8081
```

提问：

```bash
curl -X POST http://127.0.0.1:8081/v1/query \
  -H "Content-Type: application/json" \
  -d '{"query":"这份制度适用于哪些人？"}'
```

完整安装、Docker Compose、配置和验证见 [docs/getting-started.md](docs/getting-started.md)。

## 文档

| 文档 | 内容 |
|---|---|
| [docs/getting-started.md](docs/getting-started.md) | 安装、Docker、配置、第一次查询 |
| [docs/configuration.md](docs/configuration.md) | 环境变量、YAML、模型 provider |
| [docs/usage.md](docs/usage.md) | CLI、HTTP API、面板、常用流程 |
| [docs/architecture.md](docs/architecture.md) | 服务边界、请求链路、数据模型 |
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
