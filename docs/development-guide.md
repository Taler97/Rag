# RAG 系统开发文档（v1）

> 状态：设计冻结，待评审  
> 版本：v1.3  
> 日期：2026-11-29  
> 代码根目录：`<repo-root>`  
> 文档范围：v1 的架构、数据模型、接口、评测与自迭代闭环

> 变更记录：
> - v1.4（2026-11-30）：补 qrels locator、trace 元数据、云端 rerank 校准适配器与本地优先 ADR；补 Query API 测试。
> - v1.3（2026-11-29）：补充 RGB NLI 验证结论；记录 NLI 服务（`127.0.0.1:8773`）与 `tracerag.analysis` 模块；脱敏服务器地址、SSH 凭据与本地路径。
> - v1.2（2026-11-25）：补充 M1 实测结果；记录本地 Qwen3 与云端 v4 的检索差距，以及百炼账户额度受限导致的模型供给阻塞。
> - v1.1（2026-11-25）：确定 4 服务拆分（Go Gateway + Query + Ingest + Eval）；v1 不引入消息队列，保留 `JobQueue` 端口，后续可换 RabbitMQ。
> - v1.0（2026-11-25）：初版，单进程 + worker。

---

## 目录

1. [项目定位](#1-项目定位)
2. [环境与约束](#2-环境与约束)
3. [第一性原理与设计原则](#3-第一性原理与设计原则)
4. [总体架构](#4-总体架构)
5. [技术选型](#5-技术选型)
6. [数据模型](#6-数据模型)
7. [代码结构与契约](#7-代码结构与契约)
8. [离线入库链路](#8-离线入库链路)
9. [在线问答链路](#9-在线问答链路)
10. [自迭代闭环](#10-自迭代闭环)
11. [评测体系](#11-评测体系)
12. [API 设计](#12-api-设计)
13. [部署与运维](#13-部署与运维)
14. [实施计划](#14-实施计划)
15. [风险与开放问题](#15-风险与开放问题)
16. [附录](#16-附录)

---

## 1. 项目定位

### 1.1 背景

旧项目 `<legacy-ragagent>` 已经验证了从 PDF 解析到检索、重排、生成的完整链路，并留下了可复用的评测资产（33 份真实文档、300 条机器 query、54 条真人 query、30 条域外探测、L2/L3 判定结果）。

旧系统的实测结论决定了新项目的重点：

| 结论 | 实测证据 |
|---|---|
| 解析链路可用 | 33 份 / 331 页 / 1001 chunk，0 失败 |
| 召回不是瓶颈，排序才是 | hit@10 = 0.917，hit@1 = 0.533 |
| 精排是决定性改善 | hit@1 0.533 → 0.767（+23.4pp），MRR 0.678 → 0.851 |
| 机器 query 会虚高指标 | 机器 top-1 余弦 0.693 vs 真人 0.561 |
| 检索分数不能用于拒答 | 余弦与 rerank 分数 AUC 接近 0.5 |
| 扫描件受限于 OCR | 扫描件 hit@1 0.286，hit@10 = 1.000 |

旧系统未解决、新项目要解决的问题：

1. 反馈、归因、调参、回滚没有形成闭环；
2. qrels 绑定 `chunk_id`，切分一变标注就失效；
3. 词法检索（`pg_trgm`）未证明有效却留在关键路径；
4. 入库、检索、生成耦合在 CLI，没有任务队列与服务边界；
5. 只校验引用编号是否存在，没有校验引用是否支持答案；
6. 没有配置版本、实验记录与自动回滚。

### 1.2 项目目标

- **求职作品集**：能讲清楚"为什么这样设计、怎么证明变好、坏了怎么回滚"。
- **可评测**：每一层都有指标，评测集冻结、可复现。
- **可自迭代**：用户反馈 + 内部抽样 → 阶段归因 → 热参数自动调整 → 灰度 → 采纳或回滚。
- **可演进**：语料从千级 chunk 增长到十万级时，系统能检测退化并适配，而不是静默变差。

### 1.3 已锁定决策

| 决策 | 结论 |
|---|---|
| 项目定位 | 求职作品集优先 |
| 多租户 | **不做**；不做 tenant_id、RLS、SSO |
| 模型供给 | 混合：离线用开发机 GPU，在线用云 API |
| v1 范围 | 检索 + 答案 + 评测 + 热参数自动闭环 |
| 自动化程度 | 热参数全自动（带护栏、对照、回滚） |
| 反馈信号 | 显式 + 隐式；隐式只作抽样先验，不作 reward |
| 冷参数 | chunk / embedding / parser / 索引类型：campaign + 人审 |
| 服务拆分 | 4 服务：Go Gateway + Query + Ingest + Eval；单 PostgreSQL |
| 消息队列 | v1 不引入，延后；PG `job_runs` + `JobQueue` 端口，后续可换 RabbitMQ |
| 编排方式 | 自定义薄框架（FastAPI + 端口适配器；标准库优先） |

### 1.4 非目标

- 不做多租户、组织权限、审计合规；
- 不做 GraphRAG / RAPTOR；
- 不做多轮 agentic 检索与查询分解；
- 不做在线梯度更新、自动改 prompt 上线；
- 不做低流量下的 bandit；
- 不做冷参数自动发布；
- 不做全量自动标注；
- 不做 6+ 服务，不上 K8s；
- v1 不引入 RabbitMQ / Kafka / Redis；保留 `JobQueue` 端口，满足触发条件再换。

---

## 2. 环境与约束

### 2.1 服务器

| 项 | 实测值 |
|---|---|
| 地址 | `<server-ip>` |
| SSH | `ssh -i <ssh-key-path> <ssh-user>@<server-ip>`（免密可用） |
| 系统 | Alibaba Cloud Linux 3（Anolis） |
| CPU | 2 核 |
| 内存 | 7.3 GiB |
| GPU | 无 |
| 磁盘 | 40 GB，剩余约 26 GB |
| Docker | 已安装；`rag-postgres` 运行中 |

约束：**不能在本机跑重型向量库、ES、Redis、GPU 模型服务**。

### 2.2 开发机

| 项 | 实测值 |
|---|---|
| Python | 3.12.4（`<python-path>`） |
| GPU | RTX 4060 Laptop，8 GB 显存 |
| 本地模型 | `<models-dir>\Qwen3-Embedding-0.6B`、`<models-dir>\bge-reranker-v2-m3` |
| 其他 | JDK 21、Go 1.26.6、Node 24.14；本机不跑 Docker |

用途：离线批量解析/向量化、模型 A/B、开发期调试。

模型目录约定：**所有下载的权重统一放在 `<models-dir>\{model_name}`**，不放进仓库，也不打进服务器镜像；模型服务通过环境变量读取路径。

| 目录 | 用途 |
|---|---|
| `<models-dir>\Qwen3-Embedding-0.6B` | 本地默认 embedding |
| `<models-dir>\bge-m3` | BGE-M3 embedding A/B |
| `<models-dir>\bge-reranker-v2-m3` | 当前精排 |
| `<models-dir>\Qwen3-Reranker-0.6B` | 已验证的精排 A/B（无净提升） |

### 2.3 数据库现状

| 项 | 值 |
|---|---|
| 容器 | `rag-postgres`，镜像 `pgvector/pgvector:pg16` |
| 端口 | `127.0.0.1:15432` |
| 用户 | `rag` |
| 数据库 | `rag`（主库）、`rag_rgb`（重建/A-B 实验库） |
| 扩展 | `vector 0.8.7`、`pg_trgm 1.6` |
| 数据 | 旧 RAG 数据已清空，仅保留结构参考 |

红线：

- `<other-project>-postgres` 及其他 `<other-project>-*` 容器属于另一个业务项目，**禁止连接、禁止修改、禁止停止**；
- 只操作 `rag-postgres`。

### 2.4 旧项目可复用资产

| 资产 | 路径 | 用途 |
|---|---|---|
| 真实中文样本 | `<legacy-ragagent>\bench\samples\real\zh` | 评测语料 |
| 英文 arXiv 样本 | `<legacy-ragagent>\bench\samples\real\en` | 跨语言评测 |
| 旧基线报告 | `<legacy-ragagent>\_archive\2026-11-25-clean-reset\bench\baseline\REPORT.md` | 对照基线 |
| 机器 query | 同上 `queries.jsonl` / `hit_report*.json` | L1 评测 |
| 真人 query | `human_queries*.jsonl` | 真实分布评测 |
| L2/L3 判定 | `bench/eval/l2_*.json`、`l3_*.json` | 闸门与答案质量校准 |
| 旧代码 | `<legacy-ragagent>\services\rag` | 只作参考，不整包搬运 |

建议复用的三个设计：`EmbeddingSpec` 向量空间指纹、父子块切分、评测资产。其余代码按新架构重写。

### 2.5 硬约束汇总

1. 服务器 2 核 / 7.3 GB / 无 GPU → 在线模型必须走云 API，或依赖开发机 GPU。
2. 低流量（作品集阶段每天几十到几百 query）→ 不能做在线学习/bandit。
3. 冷参数变更需要全量重嵌入/重解析 → 必须走 `rag_rgb` campaign。
4. 旧库表为空 → 允许在迁移 0001 中 reset schema，但必须先校验为空。
5. 反馈稀疏且有偏 → 必须有随机对照流量。

---

## 3. 第一性原理与设计原则

### 3.1 RAG 的误差乘法链

```
P(正确) ≈ P(证据已收录) × P(证据被召回) × P(证据被排进上下文)
        × P(问题可答) × P(生成忠实) × P(引用可核验)
```

每一环都是乘法门，优化平均分没有意义，必须找当前最短板。旧数据的瓶颈顺序：

**排序 > 可答性 > 解析质量 > 召回**

### 3.2 三条设计原则

1. **可回放**：每次请求留下 trace、配置版本、索引版本；否则无法归因。
2. **可归因**：bad case 先定位阶段（覆盖/切分/召回/排序/闸门/生成/引用），再决定动作。
3. **可证明**：任何变更必须有离线门槛、灰度对照、回滚点；否则不算"变好"。

### 3.3 三条硬约束

| 约束 | 含义 | 设计后果 |
|---|---|---|
| 反馈不是标签 | 👍/👎 稀疏、滞后、有偏 | 反馈只作抽样先验；主指标来自冻结集 + 随机对照 |
| 低流量不能在线学习 | 每天几百 query 时 A/B 功效不足 | 离线 sweep + 小流量 canary + 最小样本 + 死区 |
| 参数分层 | 热参数零成本，冷参数要重建 | 热参数自动；温参数出建议；冷参数 campaign + 人审 |

### 3.4 ADR 摘要

| ADR | 决策 | 理由 |
|---|---|---|
| ADR-001 | PostgreSQL + pgvector 单库 | 事务、join、备份、权限同库；0 新组件 |
| ADR-002 | 父子块，只向量化子块 | 命中子块回带父块，兼顾精度与上下文 |
| ADR-003 | 可答性闸门独立于检索分数 | 旧实测 rerank 分数 AUC ≈ 0.557，不能复用 |
| ADR-004 | 热参数自动 / 冷参数人审 | 变更成本不同，风险不同 |
| ADR-005 | qrels 锚定 locator | 切分变化不失效 |
| ADR-006 | 不做多租户 | 聚焦自迭代，降低工程量 |
| ADR-007 | 混合模型供给 | 服务器无 GPU，但离线可用本地 4060 |
| ADR-008 | 4 服务拆分：Go Gateway + Query + Ingest + Eval | 故障隔离、独立发布；单机 Compose，不上 K8s |
| ADR-009 | v1 消息队列延后，保留 `JobQueue` 端口 | 当前任务量低；避免为几十个任务/天引入额外 broker；后续可平滑替换 |

---

## 4. 总体架构

### 4.1 分层

```text
┌──────────────────── 接入层 ────────────────────┐
│ Web 前端 / HTTP API / SSE / 管理台 · 评测       │
└───────────────────────┬────────────────────────┘
                        ▼
┌──────────────────── 在线编排 ──────────────────┐
│ 召回 → 融合 → 精排 → 可答性闸门 → 引用生成      │
└───────────────────────┬────────────────────────┘
                        ▼
┌──────────────────── 数据与模型 ────────────────┐
│ PostgreSQL(pgvector) / 对象存储 / 评测集        │
│ 模型网关：Embedding · Rerank · LLM              │
└───────────────────────┬────────────────────────┘
                        ▲
┌──────────────────── 离线入库 ──────────────────┐
│ 解析/IR → 结构切分 → 向量化 → 同事务落库        │
└────────────────────────────────────────────────┘
```

### 4.2 自迭代闭环

```text
信号与抽样 → 阶段归因 → 提案与评测 → 灰度与回滚
     ▲                                      │
     └──────────── 下一轮 / 回滚 ◄──────────┘
```

### 4.3 三条时间尺度

| 尺度 | 内容 | 实现位置 |
|---|---|---|
| 请求内（毫秒–秒） | 查询向量、召回深度、闸门判定、上下文预算 | 在线链路 |
| 日级（小时–天） | 反馈抽样、归因、热参数 sweep、canary | `autopilot` |
| 周级（周–月） | 语料增长检测、索引重建、切分/解析/embedding campaign | `eval` + `rag_rgb` |

### 4.4 部署拓扑

```text
服务器（2C / 7.3G / 无 GPU）
┌──────────────────────────────────────────────────────┐
│ Caddy（TLS / 静态资源）                               │
│   └─ Gateway（Go：鉴权 / 限流 / SSE / request_id）     │
│        ├─ /v1/query     → Query Service（Python）      │
│        └─ /v1/documents → Ingest API（Python）         │
│                                                      │
│ Query（召回/精排/闸门/生成）──读/写──┐                │
│ Ingest API + Worker（解析/切分/向量化）┼─ PostgreSQL   │
│ Eval / Autopilot（抽样/归因/控制器）───┘  唯一事实源    │
└──────────────────────────────────────────────────────┘

开发机（GPU 4060）
┌──────────────────────────────┐
│ model-svc :8770              │  HTTP / SSH 隧道
│ Qwen3-Embedding-0.6B         │
│ bge-reranker-v2-m3           │
│ 离线批量入库 / A-B            │
└──────────────────────────────┘
```

原则：

- **4 个服务，1 个 PostgreSQL**；v1 不引入 MQ / Redis / ES / Milvus。
- **Query 不拆**检索与生成：共享请求上下文和延迟预算，低 QPS 下拆开没有独立扩缩收益。
- **Ingest / Eval 必须独立**：一个吃内存、一个是离线批处理，故障不能影响在线。
- **Gateway 不碰数据库**：只做鉴权、限流、SSE 透传和 `request_id` 注入。
- 在线默认走云 API，保证 24/7 可用；重计算在开发机。
- v1 任务队列用 PG `job_runs` + `SKIP LOCKED`，通过 `JobQueue` 端口访问；后续换 RabbitMQ 只替换适配器。

### 4.5 服务职责与写归属

| 服务 | 职责 | 写 | 读 |
|---|---|---|---|
| Gateway（Go） | 鉴权、限流、`request_id`、SSE 透传、路由 | 不写库 | 不读库 |
| Query（Python） | 查询向量、召回、融合、精排、闸门、生成、引用校验 | `request_traces`、`feedback_events` | `documents/chunks/chunk_embeddings`、`config_versions` |
| Ingest（Python） | 上传 API、解析、切分、向量化、落库 | `documents/chunks/chunk_embeddings/job_runs/index_versions` | `config_versions` |
| Eval / Autopilot（Python） | 抽样、judge、归因、shadow、canary、控制器、报告 | `judge_runs/failure_cases/experiments/config_versions/param_registry` | `request_traces/feedback_events/eval_*` |
| PostgreSQL | 唯一事实源、任务状态、配置、评测 | — | — |

写归属通过数据库用户权限约束：`rag_query` 只能写 trace/feedback，`rag_ingest` 只能写语料与任务，`rag_eval` 只能写实验与配置。禁止跨服务写表。

---

## 5. 技术选型

### 5.1 向量与检索存储

| 方案 | 优势 | 代价 | 结论 |
|---|---|---|---|
| **PostgreSQL + pgvector** | 正文、向量、元数据、任务、评测同库；事务与备份简单 | 过滤 + ANN 需调优；无原生 BM25 | **采用** |
| Qdrant | 过滤强、原生 sparse+dense、部署轻 | 第二套存储要同步 | 规模 > 500 万再评估 |
| Milvus | 亿级 | 多组件、内存要求高 | 不采用 |
| Elasticsearch / OpenSearch | BM25 与混合检索成熟 | JVM 2–4 GB，运维重 | 不采用 |
| LanceDB | 嵌入式 | 多进程写与权限弱 | 不采用 |

细节：

- 小规模（< 5 万 chunk）规划器可能直接走精确扫描，HNSW 收益不可测；不要为了"先进"强行 HNSW。
- 需要 HNSW 时：`m=16, ef_construction=200`，`ef_search` 初始 64。
- 过滤查询打开 `hnsw.iterative_scan`，避免过滤后召回衰减。
- 可选 `halfvec(1024)` 降低内存与存储，需在 `rag_rgb` 做召回对比后再切换。

### 5.2 词法检索

| 方案 | 中文能力 | 排序质量 | 代价 |
|---|---|---|---|
| pg_trgm | 子串匹配，短 query 对长文噪声大 | 无 BM25 | 已装，但未证明有效 |
| zhparser + tsvector | 分词可控 | ts_rank | 自定义镜像 + 词典调优 |
| pg_bigm | 双字召回较稳 | 无 BM25 | 自定义镜像 |
| ParadeDB `pg_search` | 真 BM25，可与向量同索引 | BM25 + 向量 | 换镜像，扩展升级要跟 |
| Elasticsearch | 最强 | BM25 | 资源与运维成本最高 |

**v1 决策**：词法不进关键路径。保留 `LexicalIndex` 端口，先跑 dense + rerank；当归因显示"专名/数字类 miss"超过 5% 时，再评估 `pg_search` 或 `pg_bigm`。

### 5.3 Embedding

| 模型 | 维度 / 上下文 | 优势 | 代价 |
|---|---|---|---|
| **Qwen3-Embedding-0.6B** | 1024 / 32k，MRL、指令前缀 | 多语强、本地 8 GB 可跑、旧项目已验证 | 中文政策/报纸需实测 |
| BGE-M3 | 1024 / 8k，dense+sparse+ColBERT | 多向量能力强 | pgvector 只能用 dense |
| text-embedding-v4 | 1024/1536/2048 | 无需 GPU、便宜 | 数据出域、API 依赖 |
| QZhou / KaLM-V2 | 1024 左右 | 中文榜单更强 | 生态与部署验证成本高 |

**决策**：默认 `Qwen3-Embedding-0.6B`、1024 维；云 API `text-embedding-v4` 作为 fallback。向量空间用 `EmbeddingSpec` 指纹管理：

```text
spec_id = {model}@{dim}@{revision}
fingerprint = hash(spec_id + query_prefix + doc_prefix + normalize + max_tokens + extra)
```

任一字段变化 = 新向量空间，必须全量重算并切换 `active_spec`。

### 5.4 Reranker

| 模型 | 优势 | 代价 |
|---|---|---|
| **bge-reranker-v2-m3** | 本机已具备；旧项目实测 hit@1 +23.4pp | 与 Qwen 族不同源 |
| Qwen3-Reranker-0.6B | 同族、指令感知、多语强 | 需下载与 A/B 验证 |
| Cohere Rerank 3.5 | 稳定、免运维 | 付费、数据出域 |

**决策**：v1 默认 `bge-reranker-v2-m3`（已在本机、已有实测），Qwen3-Reranker-0.6B 作为 A/B 候选。固定"召回 50 → 精排 30 → 进上下文 8"的预算，换模型必须走评测。

### 5.5 解析器

| 方案 | 优势 | 代价 |
|---|---|---|
| **Docling** | 结构/表格好；旧项目 33 份 0 失败 | 中文约 19.8 s/页，扫描件约 81 s/页 |
| MinerU 2.x | 中文、公式、表格强 | 更重，CPU 更慢 |
| PP-StructureV3 | 中文 OCR / 版面强 | Paddle 栈，部署面大 |
| Marker | 快，英文强 | 中文与复杂表格一般 |
| dots.ocr / MonkeyOCR / VLM | OmniDocBench 上 SOTA | 依赖 GPU，表格幻觉风险 |

**决策**：解析路由。数字版 PDF 走 Docling；中文扫描件/复杂表格走 MinerU 或 PP-StructureV3；VLM 只做离线对照。每条文档记录 `parser_id / parser_version / OCR 置信度`。

### 5.6 生成模型

| 选择 | 优势 | 代价 |
|---|---|---|
| **百炼 `qwen-plus` / `qwen3-max`** | 与 embedding/rerank 同生态、一个 key | 供应商绑定 |
| DeepSeek-V3.x | 中文强、便宜 | 第二套生态与密钥 |
| 本地 Qwen3-4B/8B | 数据不出内网 | 8 GB 显存与 embed/rerank 抢资源 |

**决策**：在线默认百炼；DeepSeek 作为 fallback。生成参数 `temperature=0.1`，强制引用编号，禁止补充证据外常识。

### 5.7 编排框架

| 方案 | 优势 | 代价 |
|---|---|---|
| **自定义薄框架（FastAPI + 端口适配器）** | 可控、可测、无框架锁定 | 初期多写胶水 |
| LangChain / LlamaIndex | 上手快 | 抽象层变动大，检索细节难控 |
| Dify / RAGFlow | 开箱即用 | RAGFlow 需要 ES/Infinity + MinIO + Redis，7.3 GB 扛不住 |

**决策**：自定义薄框架。

### 5.8 选型结论

```text
存储：PostgreSQL 16 + pgvector 0.8.7（单库）
向量：Qwen3-Embedding-0.6B @1024（本地/离线），text-embedding-v4（在线 fallback）
精排：bge-reranker-v2-m3（默认），Qwen3-Reranker-0.6B（A/B）
解析：Docling（默认）+ MinerU/PP-StructureV3（中文扫描件）
生成：qwen-plus（默认），deepseek-chat（fallback）
编排：FastAPI + psycopg + pydantic，自研端口适配器
```

---

## 6. 数据模型

### 6.1 设计原则

1. 正文与向量分离：`chunks` 存正文，`chunk_embeddings` 存多套向量。
2. 同事务写入：文档、chunk、向量一次提交，不做跨库补偿。
3. 一切可版本化：parser、chunker、embedding spec、索引、配置、评测集。
4. qrels 锚定 `(doc_content_hash, page, char_start, char_end)`，不绑 `chunk_id`。
5. 不做多租户：不建 `tenants`，不做 RLS。

### 6.2 表清单

| 表 | 作用 |
|---|---|
| `rag.documents` | 文档元数据、解析版本、状态 |
| `rag.chunks` | 父子块正文、页码、章节路径、bbox |
| `rag.chunk_embeddings` | `(chunk_id, spec_id) → vector` |
| `rag.embedding_specs` | 向量空间登记 |
| `rag.active_spec` | 当前生效向量空间（单行） |
| `rag.index_versions` | 索引版本：spec / chunker / parser / 类型 / 状态 |
| `rag.job_runs` | 后台任务状态（ingest / eval / autopilot；PG `SKIP LOCKED`，可换 MQ） |
| `rag.request_traces` | 每次请求的完整链路快照 |
| `rag.feedback_events` | 显式 / 隐式反馈 |
| `rag.judge_runs` | LLM judge 输入输出与成本 |
| `rag.failure_cases` | 归因结果与人工复核 |
| `rag.param_registry` | 参数定义、范围、当前值、护栏 |
| `rag.config_versions` | 配置快照、父子版本、状态 |
| `rag.experiments` | 假设、配置 diff、离线/灰度指标、结论 |
| `rag.eval_datasets` | 评测集定义与冻结标记 |
| `rag.eval_queries` | 评测 query |
| `rag.eval_qrels` | 相关性标注（locator 锚点） |
| `rag.eval_runs` | 评测运行与指标 |

### 6.3 核心表字段

#### `documents`

```text
doc_id            varchar(64) PK           -- doc_{content_hash[:12]}
doc_version       int
source_uri        text                    -- 归档副本路径
source_original_uri text
mime              text
page_count        int
parser_id         text
parser_version    text
ir_version        text
content_hash      char(64)
status            text                    -- pending/parsing/indexed/failed
error             text
created_at        timestamptz
```

#### `chunks`

```text
chunk_id          varchar(120) PK          -- {doc_id}:v{version}:{idx:05d}
doc_id            varchar(64) FK
doc_version       int
idx               int
chunk_type        varchar(16)             -- text/table/figure
text              text
section_path      text[]
page_from         int
page_to           int
token_count       int
is_parent         boolean
parent_id         varchar(120)
meta              jsonb                   -- bboxes / asset_ref / headers
chunker_version   text
chunk_params      jsonb
```

#### `chunk_embeddings`

```text
chunk_id          varchar(120) FK
spec_id           text
embedding         vector(1024)
created_at        timestamptz
PRIMARY KEY (chunk_id, spec_id)
```

索引：每个 `spec_id` 一个部分 HNSW 索引；新增 spec 时必须补索引。

#### `job_runs`

```text
id                bigserial PK
kind              text                    -- ingest / eval / autopilot
payload           jsonb
state             text                    -- pending/running/done/failed/dead
attempts          int                     -- 默认 0
max_attempts      int                     -- 默认 3
run_after         timestamptz             -- 指数退避
locked_at         timestamptz
error             text
created_at        timestamptz
updated_at        timestamptz
```

索引：`(state, run_after, created_at)`；`(kind, created_at DESC)`。

#### `request_traces`

```text
request_id        uuid PK
session_id        text
query             text
config_version    text
index_version     text
candidates        jsonb                   -- topN chunk_id + 各路分数
gate              jsonb                   -- verdict / confidence / missing
context           jsonb                   -- 实际进入上下文的证据与顺序
answer            text
citations         jsonb
latency_ms        jsonb                   -- embed/dense/rerank/gate/generate
cost_cny          numeric(10,6)
created_at        timestamptz
```

#### `param_registry`

```text
param             text PK                 -- recall_k / ef_search / ...
tier              text                    -- hot/warm/cold
current_value     numeric
min_value         numeric
max_value         numeric
step              numeric
unit              text
trigger           jsonb                   -- 观察窗口、死区、方向
guardrails        jsonb                   -- 该参数的硬护栏
updated_at        timestamptz
```

#### `config_versions`

```text
version           text PK                 -- c-YYYYMMDD-NN
config            jsonb
parent_version    text
status            text                    -- draft/canary/active/retired/rolled_back
created_by        text                    -- human/autopilot
created_at        timestamptz
```

#### `experiments`

```text
id                uuid PK
hypothesis        text
param             text
from_value        numeric
to_value          numeric
config_version    text
offline_metrics   jsonb
canary_metrics    jsonb
decision          text                    -- promoted/rolled_back/inconclusive
rollback_version  text
started_at        timestamptz
ended_at          timestamptz
```

#### `eval_qrels`

```text
query_id          text
doc_content_hash  char(64)
page              int
char_start        int
char_end          int
grade             smallint
PRIMARY KEY (query_id, doc_content_hash, page, char_start, char_end)
```

### 6.4 索引

```sql
-- 检索
CREATE INDEX ON rag.chunks (doc_id, doc_version);
CREATE INDEX ON rag.chunks USING gin (text gin_trgm_ops);
CREATE INDEX ON rag.chunk_embeddings USING hnsw (embedding vector_cosine_ops);

-- 闭环
CREATE INDEX ON rag.request_traces (created_at DESC);
CREATE INDEX ON rag.feedback_events (request_id);
CREATE INDEX ON rag.failure_cases (stage, subtype, created_at DESC);
CREATE INDEX ON rag.experiments (param, started_at DESC);

-- 任务队列（v1）
CREATE INDEX ON rag.job_runs (state, run_after, created_at);
CREATE INDEX ON rag.job_runs (kind, created_at DESC);
```

### 6.5 迁移与版本

- 迁移文件：`migrations/0001_init.sql`、`0002_eval.sql`、`0003_feedback.sql`。
- 迁移记录表：`rag.schema_migrations(version, applied_at)`。
- 迁移 0001 允许在 `rag.documents` 为空时执行 `DROP SCHEMA rag CASCADE; CREATE SCHEMA rag;`，必须先断言为空；有数据时只允许 `IF NOT EXISTS` 增量。
- `rag` 为主库；`rag_rgb` 用于重建 campaign 与 A/B，不承接线上流量。

---

## 7. 代码结构与契约

### 7.1 目录结构

```text
<repo-root>
├─ pyproject.toml
├─ README.md
├─ .env.example
├─ docker-compose.yml
├─ gateway/                     # Go 网关（独立模块）
│  ├─ cmd/gateway/main.go
│  ├─ internal/{auth,ratelimit,proxy}/
│  └─ go.mod
├─ deploy/
│  ├─ Dockerfile.gateway
│  ├─ Dockerfile.query
│  ├─ Dockerfile.ingest
│  ├─ Dockerfile.eval
│  └─ Caddyfile
├─ migrations/
│  ├─ 0001_init.sql
│  ├─ 0002_eval.sql
│  └─ 0003_feedback.sql
├─ src/tracerag/
│  ├─ core/
│  │  ├─ config.py
│  │  ├─ contracts.py
│  │  ├─ logging.py
│  │  └─ telemetry.py
│  ├─ store/
│  │  ├─ db.py
│  │  ├─ migrate.py
│  │  ├─ documents.py
│  │  ├─ chunks.py
│  │  ├─ traces.py
│  │  └─ experiments.py
│  ├─ providers/
│  │  ├─ embedding/{base,local,bailian,hash}.py
│  │  ├─ rerank/{base,local,bailian}.py
│  │  ├─ llm/{base,dashscope,deepseek}.py
│  │  └─ parser/{base,docling,mineru}.py
│  ├─ ingestion/
│  │  ├─ pipeline.py
│  │  ├─ router.py
│  │  ├─ chunker.py
│  │  ├─ api.py
│  │  └─ worker.py
│  ├─ retrieval/
│  │  ├─ search.py
│  │  ├─ fusion.py
│  │  ├─ rerank.py
│  │  └─ assemble.py
│  ├─ answer/
│  │  ├─ gate.py
│  │  ├─ generate.py
│  │  └─ citations.py
│  ├─ feedback/
│  │  ├─ collect.py
│  │  └─ taxonomy.py
│  ├─ eval/
│  │  ├─ datasets.py
│  │  ├─ metrics.py
│  │  ├─ runner.py
│  │  ├─ sampler.py
│  │  ├─ attribution.py
│  │  ├─ shadow.py
│  │  ├─ canary.py
│  │  ├─ guardrails.py
│  │  ├─ drift.py
│  │  ├─ api.py
│  │  └─ worker.py
│  ├─ autopilot/
│  │  ├─ scheduler.py
│  │  ├─ state_machine.py
│  │  └─ controllers/{recall,ef,rerank,gate,budget}.py
│  ├─ api/
│  │  ├─ app.py
│  │  ├─ routes/{query,feedback,traces}.py
│  │  └─ sse.py
│  └─ cli.py
├─ bench/
│  ├─ datasets/
│  ├─ probes/
│  └─ reports/
└─ tests/
```

> Query / Ingest / Eval 共用 `src/tracerag`，通过不同 entrypoint 部署为三个容器；Gateway 是独立 Go 模块。这样既保留服务边界，又避免复制共享代码。

### 7.2 端口与适配器

业务层只依赖以下契约，不直接调用厂商 SDK：

```python
class Embedder(Protocol):
    spec: EmbeddingSpec
    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...
    def embed_query(self, text: str) -> list[float]: ...

class Reranker(Protocol):
    def rerank(self, query: str, docs: list[str], top_n: int) -> list[tuple[int, float]]: ...

class Generator(Protocol):
    def generate(self, query: str, context: str) -> str: ...
    def stream(self, query: str, context: str) -> Iterator[str]: ...

class Parser(Protocol):
    def parse(self, path: Path, doc_id: str, doc_version: int) -> DocumentIR: ...

class LexicalIndex(Protocol):
    def search(self, query: str, limit: int) -> list[LexicalHit]: ...
```

核心数据契约：

```text
Evidence(chunk_id, doc_id, idx, text, section_path, page_from, page_to,
         parent_id, parent_text, vec_score, lex_score, rrf_score, rerank_score)

GateDecision(verdict: full|partial|none, confidence, covered_facts, missing_facts)

Citation(index, chunk_id, doc_id, page_from, page_to, claim_refs)
```

### 7.3 配置模型

```yaml
app:
  env: dev
  control_holdout_ratio: 0.10

database:
  dsn: ${DATABASE_URL}
  pool_min: 1
  pool_max: 4

models:
  embedding:
    provider: local
    base_url: http://127.0.0.1:8770
    model: qwen3-embedding-0.6b
    dim: 1024
    revision: v1
    query_prefix: "Instruct: Given a web search query, retrieve relevant passages\nQuery: "
    doc_prefix: ""
  rerank:
    provider: local
    base_url: http://127.0.0.1:8770
    model: bge-reranker-v2-m3
    top_n: 30
  llm:
    provider: dashscope
    model: qwen-plus
    temperature: 0.1
    max_tokens: 1200

retrieval:
  recall_k: 50
  ef_search: 64
  rerank_top_n: 30
  top_k: 8
  rrf_k: 60
  hybrid: false
  context_budget: 6000
  max_items: 8

gate:
  mode: llm_judge
  threshold: 0.55

autopilot:
  enabled: true
  control_ratio: 0.10
  max_changes_per_week: 5
  min_sample_per_arm: 200
  cooldown_days: 7
  guardrails:
    ood_leak_rate_max: 0.12
    faithfulness_min: 0.85
    p95_retrieval_ms_max: 2000
    cost_per_query_max_cny: 0.03
    answer_rate_min: 0.60
    error_rate_max: 0.02
```

### 7.4 依赖

```text
python >= 3.12
fastapi
uvicorn[standard]
psycopg[binary] >= 3.2
pydantic >= 2.7
pydantic-settings
PyYAML               # YamlConfigSettingsSource 需要
PyJWT                # access token 签发/校验
httpx
apscheduler
pdfplumber           # [ingest] extra：PDF 文本层解析
pytest / respx
ruff / mypy
```

Go Gateway：

```text
go >= 1.22
net/http + net/http/httputil（ServeMux 路由 + ReverseProxy，SSE 透传）
log/slog（标准库）
github.com/golang-jwt/jwt/v5（Bearer token 验签）
```

以下曾经写在这里、但**当前并未引入**；需要时再评估，不要先去用：

```text
go-chi/chi、sony/gobreaker、prometheus/client_golang、otel
x/time/rate（限流目前是 internal/ratelimit 的自实现令牌桶）
```

限流自实现的取舍：`x/time/rate` 能省掉令牌数学，但每 key 一个桶的映射与
空闲清理仍然要写，收益边界有限；是否替换见 `docs/first-run-plan.md` 的待定项。
```

原则：

- 不自研队列、cron、重试、指标、日志、限流、JWT、断路器、IR 指标。
- 自研只保留两类：RAG 业务编排（召回/闸门/归因/控制器）、证据与消息契约。
- v1 不引入 Celery / Dramatiq / RabbitMQ 客户端；任务队列通过 `JobQueue` 端口隔离，后续替换。
- 迁移可用 Alembic；若保持轻量 SQL runner，只做版本记录，不实现 ORM。

---

## 8. 离线入库链路

### 8.1 流程

```text
上传 → 计算 sha256 → 去重/版本判断 → 归档原件
     → 解析路由 → DocumentIR → 校验
     → 结构切分（父子块）→ 只向量化子块
     → 同事务写入 documents/chunks/chunk_embeddings
     → 更新 job_runs → 触发探针评测
```

### 8.2 解析路由

| 文档特征 | 解析器 |
|---|---|
| 有文本层、版式常规 | Docling |
| 中文扫描件、复杂表格/公式 | MinerU 或 PP-StructureV3 |
| 纯图片、OCR 置信度低 | 标记 `low_confidence`，答案侧降级 |
| 离线对照 | VLM（dots.ocr / MonkeyOCR），不进在线 |

### 8.3 切分策略

- 按标题层级划分 section；页眉页脚丢弃；
- 表格、图片整块保留，图注合并；
- 文本目标 512 token，上限 800，overlap 64；
- section 过长生成 parent chunk（目标 1536 token），只存正文不向量化；
- 每个 chunk 记录 `section_path`、页码、bbox；
- **v1 增强**：把 `section_path` 与文档标题注入 chunk 正文（contextual header），旧项目只存元数据未注入文本。

### 8.4 向量化与写库

- 只对子块向量化；parent 不参与检索；
- 批量大小按显存/内存自适应；失败可重试；
- `spec_id` 以字面量写入，命中对应部分索引；
- 同 `doc_id` 旧版本整体替换；`ON DELETE CASCADE` 清向量；
- 写入后记录 `index_versions`。

### 8.5 任务队列（v1：PG，MQ 延后）

v1 不引入 RabbitMQ / Kafka / Redis。任务分发用 PostgreSQL 的 `job_runs` + `SKIP LOCKED`；这是当前任务量下的标准做法，不是自研 broker，也不把 PG 当消息中间件长期用。

```sql
UPDATE rag.job_runs
SET state = 'running', locked_at = now(), attempts = attempts + 1
WHERE id = (
  SELECT id FROM rag.job_runs
  WHERE state = 'pending'
    AND run_after <= now()
    AND (locked_at IS NULL OR locked_at < now() - interval '30 min')
  ORDER BY created_at
  FOR UPDATE SKIP LOCKED
  LIMIT 1
)
RETURNING *;
```

设计：

- `kind`：`ingest` / `eval` / `autopilot`；
- 失败按指数退避写 `run_after`；超过 `max_attempts` 置 `dead` 并保留错误；
- worker 并发固定 1（2 核 / 内存限制），避免 Docling 内存峰值打爆；
- 通过 `JobQueue` 端口访问：`enqueue(kind, payload)` / `claim()` / `ack(id)` / `fail(id, error)`；
- 定时任务不写自研 cron：`eval` / `autopilot` 用 APScheduler 触发，再写入 `job_runs`；
- 触发条件满足时（任务量 > 500/天、需要跨机分发、需要多消费者并行），把 `JobQueue` 实现换成 RabbitMQ，业务代码不动。

```python
class JobQueue(Protocol):
    def enqueue(self, kind: str, payload: dict, *, run_after: datetime | None = None) -> str: ...
    def claim(self, kind: str) -> Job | None: ...
    def ack(self, job_id: str) -> None: ...
    def fail(self, job_id: str, error: str) -> None: ...
```

### 8.6 幂等与版本

- `doc_id = doc_{content_hash[:12]}`，内容不变则复用；
- 解析器、切分器、embedding spec 变化 → 新 `index_version`，不覆盖旧版本；
- 归档原件到 `storage/{doc_id}/source/`，IR 与 chunks 写 `storage/{doc_id}/v{n}/`；
- 每次批量入库后跑 50–100 条固定探针，对比入库前后指标，退化则阻断发布。

---

## 9. 在线问答链路

### 9.1 流程

```text
归一化 query
 → 查询向量（按 hash 缓存）
 → dense 召回 top 50
 → 可选词法召回 → RRF 融合
 → 子块命中回带父块，按 parent 去重
 → cross-encoder 精排 50 → 30
 → 可答性闸门（full / partial / none）
 → 预算内组装上下文，后端分配引用编号
 → 流式生成
 → claim 级引用校验
 → 写 request_traces
```

### 9.2 检索

- `recall_k` 初始 50；小规模允许精确扫描，规模上来切 HNSW；
- 向量度量：余弦；
- 过滤条件（文档类型、语言、时间）通过 SQL 参数化，不使用字符串拼接；
- RRF 只用排名，不直接相加分数；`k=60`，词法权重可配。

### 9.3 精排

- 候选 50 → 精排 30 → 进上下文 8；
- 精排分数不用于拒答；
- 精排失败时降级为 RRF 顺序，并记录降级标记。

### 9.4 可答性闸门

输入：query + 精排后 top-k 证据 + 检索特征。  
输出：

```json
{
  "verdict": "full | partial | none",
  "confidence": 0.72,
  "covered_facts": ["..."],
  "missing_facts": ["..."]
}
```

规则：

- 闸门独立于检索分数，禁止复用阈值；
- `none` 直接拒答，说明缺什么；
- `partial` 允许回答，但必须标注"资料只覆盖部分"；
- 闸门判定写入 trace，供归因与阈值调参。

### 9.5 上下文组装

- 按精排分降序；
- 同一 parent 只保留最高分子块，用父块正文替代；
- token 预算默认 6000，至少保留 3 条；
- 引用编号由后端分配，模型只能引用已有编号；
- 输出包含来源章节与页码。

### 9.6 生成与引用校验

- prompt 约束：只能依据证据；每个事实陈述标注 `[n]`；证据不足必须说明；
- 流式输出；
- 生成后做 claim 级校验：每条 claim 是否有证据支持、引用编号是否匹配；
- 不支持的 claim 标记或删除；覆盖率低于阈值则降级为"部分回答"。

### 9.7 延迟预算

| 阶段 | 目标 p95 |
|---|---|
| 查询向量 | ≤ 100 ms |
| dense 召回 | ≤ 50 ms |
| 词法（若开） | ≤ 80 ms |
| 精排 50→30 | ≤ 800 ms（GPU/API） |
| 闸门 | ≤ 800 ms |
| 组装 | ≤ 20 ms |
| 首 token | ≤ 2 s |
| 引用校验 | ≤ 500 ms（可与流式并行） |

CPU 本地精排不满足预算时，在线切云 API 或开发机 GPU。

---

## 10. 自迭代闭环

### 10.1 信号层

每条请求必须记录：

- `request_id / session_id / config_version / index_version`
- 候选集、dense/lexical/rerank 分数、闸门判定、上下文、答案、引用
- 各阶段延迟、token 成本

反馈类型：

| 类型 | 例子 | 用途 |
|---|---|---|
| 显式 | 有用 / 无用 / 答错（原因：答非所问、引用错、资料没有、过时、太慢） | 高价值样本 |
| 隐式 | 点引用、复制、30 秒内改写追问、重新生成、离开 | 抽样先验，不作 reward |
| 内部抽样 | 随机对照、低置信度、新文档合成问题 | 无偏质量估计 |

### 10.2 抽样策略

| 流 | 比例 | 目的 |
|---|---|---|
| 随机对照 | 40% | 估计整体质量，避免只看差评 |
| 负反馈 | 30% | 定向归因 |
| 不确定性 | 20% | 低闸门置信度、rerank top1-top2 差距小、检索分接近阈值 |
| 新语料探针 | 10% | 每篇新文档 3–5 个合成问题，抓解析/切分回归 |

预算：日级 50–100 条 LLM judge，10% 人工复核。

### 10.3 归因层

#### 失败分类

| 阶段 | 子类 |
|---|---|
| 覆盖 | 语料没有 / 解析丢失 / OCR 错 |
| 切分 | 答案跨块 / 表格拆散 / 父块不完整 |
| 召回 | dense miss / 专名数字 miss / 过滤误杀 |
| 排序 | 召回有但被 rerank 杀掉 / 去重误删 |
| 闸门 | 误拒 / 误放 |
| 生成 | 忽略证据 / 幻觉 / 多源拼接错 |
| 引用 | 引用错配 / 引用不支持 claim |
| 交互 | query 歧义 / 需要澄清 |

#### 反事实阶梯

对每个抽样 bad case，按顺序做低成本消融：

1. 该问题在语料里是否有答案？（全文/关键词/人工）
2. `k=200` 是否召回？有 → 排序；无 → 召回/覆盖。
3. 关闭 rerank 是否出现？是 → 排序问题。
4. 给金标证据能否答对？能 → 检索问题；不能 → 生成/prompt 问题。
5. 有证据却被拒 → 闸门误拒。
6. 引用是否支持 claim → 引用校验问题。

LLM 只做"证据覆盖"和"claim 支持"判断，阶段定位交给消融实验。人工复核 10%，报告 Cohen's kappa，目标 ≥ 0.6。

#### 归因链实现（2026-11-30）

归因拆成两层，避免让 LLM 猜阶段：

1. **确定性层** `eval/attribution.py`：根据 trace 的 `candidates / context / citations` 和外部 gold 判断
   `gold 是否召回`、`是否进入上下文`、`是否被引用`，直接落到 retrieval / ranking / gate / generation / citation。
   没有 gold 时退化为 v0 的 trace 信号归因，但不再把“有引用”误判成“答对”，默认是 `answer/unverified`。
2. **反事实层** `eval/attribution_deep.py`：只做 §10.3 的低成本消融——gold 证据能否答对、关闭 rerank 能否答对、
   gold 证据下闸门是否仍拒答。LLM 只输出“答对/答错”和 gate 判定，阶段仍由消融结果决定。

用法：

```powershell
tracerag attribute --request-id <id> --gold <chunk_id,chunk_id> --gold-answer "标准答案" --deep
```

`failure_cases.evidence` 会保存 `gold_in_candidates / gold_in_context / gold_cited / gold_candidate_rank /
answer_correct / oracle_answer_correct / rerank_off_answer_correct / gate_with_gold / counterfactual`，
便于后续人工复核和归因一致率统计。

仍未做：`k=200` 全库重跑（需要重建索引，单条 trace 不承担）、claim 级 NLI 支持校验、按日批量归因报告；
这些属于 M2 后半段。

### 10.4 参数注册表

| 参数 | 层级 | 初始值 | 范围 | 触发信号 | 变更成本 |
|---|---|---|---|---|---|
| `recall_k` | hot | 50 | 30–150 | 召回代理下降 / 金标在 top50 不在 top8 | 0 |
| `ef_search` | hot | 64 | 40–256 | ANN 召回下降 / 延迟 | 0 |
| `rerank_top_n` | hot | 30 | 10–50 | nDCG 下降 / 延迟 | 0 |
| `gate_threshold` | hot | 标定值 | ±0.1 | 域外泄漏 / 误拒率 | 0 |
| `context_budget` | hot | 6000 | 4000–10000 | faithfulness / 成本 | 0 |
| `max_items` | hot | 8 | 5–12 | 上下文重复 / 成本 | 0 |
| RRF 权重 / hybrid | warm | 0.5 / off | 0–1 | 专名数字 miss | 0 |
| 查询改写 | warm | off | on/off | 口语/跨语言失败 | 0 |
| 生成 prompt / judge rubric | warm | — | — | 生成类错误 | 0 |
| chunk 大小 / overlap | cold | 512 / 64 | 256–800 | 切分类错误 > 5% | 全量重嵌入 |
| embedding 模型 / 维度 | cold | Qwen3-0.6B / 1024 | — | 域差距被证明 | 全量重嵌入 |
| 解析器 | cold | Docling | — | OCR/表格错误率高 | 重解析 |
| 索引类型 | cold | exact/HNSW | — | 规模 + 延迟 | 重建索引 |

### 10.5 控制器与状态机

每个热参数一个控制器：

```python
class Controller(Protocol):
    param: str
    def observe(self, window: Window) -> Signal: ...
    def propose(self, signal: Signal, current: float) -> float | None: ...
    def guardrails(self) -> list[Guardrail]: ...
```

状态机：

```text
stable --(信号越界连续 3 个窗口)--> shadow
shadow --(模拟通过 + 护栏通过)--> canary
canary --(主指标提升 + 最小样本 + 护栏通过)--> promote --> stable
canary --(任一硬护栏越界)--> rollback --> cooldown(7d) --> stable
canary --(到期不显著)--> inconclusive --> cooldown(3d) --> stable
```

执行要求：

- `shadow` 用已记录的候选集做反事实模拟，不服务真实流量；
- `canary` 5–10%，48–72 小时；
- 配置按 `hash(request_id + experiment_id)` 分配；
- 永久 10% 对照流量使用冻结配置，不参与自动驾驶；
- 每次状态迁移写 `experiments` 与 `config_versions`。

### 10.6 护栏与回滚

| 护栏 | 阈值 | 观察窗口 | 动作 |
|---|---|---|---|
| 域外泄漏率 | > 12% | 连续 2 个 6h 窗口 | 回滚 |
| faithfulness | < 0.85 | 日 | 回滚并冻结相关控制器 |
| 检索 p95 | > 2000 ms | 1h | 回滚 |
| 单次成本 | > ¥0.03 | 日 | 回滚 |
| 回答率 | < 60% | 日 | 回滚 |
| 请求错误率 | > 2% | 15 min | 回滚 |

回滚必须自动执行，且记录 `rollback_version`。

### 10.7 防振荡

1. **死区**：目标 recall 0.95 ± 0.02，只有连续 3 个窗口低于 0.93 才动作。
2. **最小样本**：每臂至少 200 条 judge 样本或 7 天；不显著则不改。
3. **变更预算**：单参数每周 ≤ 2 次，全局每周 ≤ 5 次。
4. **冷却**：回滚后 7 天不再动同一参数。
5. **降级**：同一参数 30 天内回滚 2 次 → 冻结并转人审；闸门阈值连续越界 → 关闭自动，转人审。
6. **单参数变更**：一次只改 1–2 个参数，避免交互效应无法归因。

### 10.8 语料增长适配

| 规模 / 事件 | 现象 | 动作 |
|---|---|---|
| < 5k chunk | 规划器常走精确扫描 | 不强行 HNSW |
| 5k–50k | 需要 HNSW | `m=16, ef_construction=200`，探针监控 |
| > 50k | 过滤后召回衰减、延迟上升 | `iterative_scan`；`ef_search` 自适应；考虑 `halfvec` |
| > 200k | 单机内存/延迟吃紧 | 按文档类型分区，或重新评估独立向量库 |
| 新文档类型 > 10% | 解析/切分假设失效 | `rag_rgb` 跑 parser/chunk A/B |
| query 分布漂移 | 分数/语言/文档类型变化 | PSI/KS 监控，触发全量评测 |
| 每次批量入库 | 新语料可能挤掉旧语料 | 自动跑 50–100 条探针，退化则阻断 |

热参数只能解决"检索深度不够"；如果调到范围上限仍不达标，控制器必须**升级为冷变更建议**，而不是继续加参数。

### 10.9 闭环自身的指标

| 指标 | 目标 |
|---|---|
| 反馈覆盖率 | ≥ 20% 请求有显式或隐式信号 |
| 归因人工一致率（kappa） | ≥ 0.6 |
| Canary 胜率 | ≥ 50% |
| 回滚率 | ≤ 20% |
| 质量趋势 | 冻结 holdout 不退化 |
| MTTD（发现退化） | ≤ 1 天 |
| 单次改进成本 | 可解释、可预算 |

### 10.10 自动驾驶开启顺序

1. 先开 `ef_search` / `recall_k`（只影响召回深度，护栏明确）。
2. 再开 `rerank_top_n`（影响排序与延迟）。
3. 最后开 `gate_threshold` / `context_budget`（影响拒答与成本，风险最高）。
4. 每次只开一个，观察一周再开下一个。

---

## 11. 评测体系

### 11.1 层级与指标

| 层级 | 指标 |
|---|---|
| L0 入库 | 解析成功率、OCR 置信度、chunk 长度 p50/p95、parent 比例 |
| L1 检索 | recall@k、hit@1/5/10、nDCG@10、MRR |
| L2 可答性 | accept_rate、leak_rate、AUC（分 formal / holdout / domain_out） |
| L3 答案 | correctness、faithfulness、citation precision/recall、completeness |
| L4 运维 | p50/p95 延迟、单次成本、错误率 |

### 11.2 数据集

| 数据集 | 来源 | 用途 |
|---|---|---|
| 机器 query | 旧 `queries.jsonl`（300 条） | L1 回归 |
| 真人 query | 旧 30 条正式 + 24 条口语 | L1 真实分布 |
| 域外探测 | 旧 30 条 | L2 泄漏率 |
| L2 判定 | 旧 100 条混合集 | 闸门校准 |
| L3 答案 | 旧 30–50 条 | 答案质量 |
| 固定探针 | 新构建 50–100 条 | 每次入库/重建后健康检查 |
| 新文档合成 | 每篇新文档 3–5 条 | 抓解析/切分回归 |

划分：dev / test / frozen holdout；holdout 不参与调参，只用于验收。

### 11.3 运行方式

```bash
tracerag eval --dataset l1 --config config.yaml
tracerag eval --dataset l2 --config config.yaml
tracerag probes --dataset probes --before <index_version>
tracerag report --run <run_id>
```

输出：JSON 指标 + Markdown 报告，写入 `bench/reports/`。

### 11.4 建议验收门槛

| 指标 | 门槛 |
|---|---|
| recall@50 | ≥ 0.98 |
| 机器集 hit@1（含精排） | ≥ 0.75 |
| 真人可答题 hit@5 | ≥ 0.85 |
| 域外泄漏率 | ≤ 10% |
| 可答题接受率 | ≥ 85% |
| 闸门 AUC | ≥ 0.80（分 subset 报告） |
| 引用精确率 | ≥ 0.95 |
| faithfulness | ≥ 0.90 |
| 答案正确率 | ≥ 0.75 |
| 检索 p95 | ≤ 1.5 s |
| 首 token | ≤ 2 s |
| 单次成本 | ≤ ¥0.02 |

门槛可按实际数据调整，但不能低于旧基线；任何下调必须写明理由。

### 11.5 回归门禁

- 每次合并前跑 L1 + L2（小集）；
- 每次重建索引/换模型跑 L1 + L2 + L3；
- 每次批量入库跑探针集；
- 冻结 holdout 退化 → 阻断发布；
- 报告必须包含 config_version 与 index_version。

---

## 12. API 设计

### 12.1 端点

| 方法 | 路径 | 服务 | 作用 |
|---|---|---|---|
| POST | `/v1/documents` | Ingest | 上传文档，创建入库任务 |
| GET | `/v1/jobs/{job_id}` | Ingest | 查询任务状态 |
| POST | `/v1/query` | Query | 问答（JSON 或 SSE） |
| POST | `/v1/feedback` | Query | 提交显式/隐式反馈 |
| GET | `/v1/traces/{request_id}` | Query | 查看链路快照 |
| GET | `/v1/eval/reports/{run_id}` | Eval | 查看评测报告 |
| GET | `/health` | 各服务 | 健康检查 |

鉴权：`X-API-Key` 头；v1 单 key，不做多租户。

### 12.2 示例

```http
POST /v1/query
Content-Type: application/json
X-API-Key: <key>

{
  "query": "磷酸铁锂和三元锂怎么选？",
  "top_k": 8,
  "stream": false
}
```

```json
{
  "request_id": "8f3c...",
  "answer": "... [1][3]",
  "citations": [
    {"index": 1, "doc_id": "doc_...", "page_from": 3, "page_to": 4}
  ],
  "gate": {"verdict": "partial", "confidence": 0.71},
  "latency_ms": {"embed": 48, "dense": 12, "rerank": 310, "gate": 620, "generate": 1400}
}
```

```http
POST /v1/feedback
{
  "request_id": "8f3c...",
  "type": "explicit",
  "value": "bad",
  "reason": "citation_wrong",
  "comment": "引用的段落没有说这个数字"
}
```

### 12.3 错误码

| 码 | 含义 |
|---|---|
| 400 | 参数错误 |
| 401 | 缺少/错误 API Key |
| 404 | 资源不存在 |
| 409 | 重复入库 / 任务冲突 |
| 422 | 文档解析失败 |
| 429 | 限流 |
| 500 | 内部错误 |
| 503 | 模型服务不可用 |

---

## 13. 部署与运维

### 13.1 Docker Compose

```yaml
services:
  gateway:
    build: { context: ., dockerfile: deploy/Dockerfile.gateway }
    ports: ["8080:8080"]
    env_file: .env
    depends_on: [query, ingest]
    mem_limit: 128m
    restart: unless-stopped

  query:
    build: { context: ., dockerfile: deploy/Dockerfile.query }
    command: uvicorn tracerag.api.app:app --host 0.0.0.0 --port 8081
    env_file: .env
    depends_on: [rag-postgres]
    mem_limit: 640m
    restart: unless-stopped

  ingest:
    build: { context: ., dockerfile: deploy/Dockerfile.ingest }
    command: python -m tracerag.ingestion.worker
    env_file: .env
    depends_on: [rag-postgres]
    mem_limit: 2560m
    restart: unless-stopped

  eval:
    build: { context: ., dockerfile: deploy/Dockerfile.eval }
    command: python -m tracerag.eval.worker
    env_file: .env
    depends_on: [rag-postgres]
    mem_limit: 640m
    restart: unless-stopped

  rag-postgres:
    image: pgvector/pgvector:pg16
    ports: ["127.0.0.1:15432:5432"]
    environment:
      POSTGRES_USER: rag
      POSTGRES_DB: rag
    volumes:
      - rag_pgdata:/var/lib/postgresql/data
    mem_limit: 1536m
    restart: unless-stopped

  caddy:
    image: caddy:2
    ports: ["80:80", "443:443"]
    volumes:
      - ./deploy/Caddyfile:/etc/caddy/Caddyfile
    mem_limit: 64m
    restart: unless-stopped
```

注意：实际部署时复用现有 `rag-postgres` 容器，不重复创建；`<other-project>-*` 不纳入 compose。v1 不引入 RabbitMQ / Redis；Ingest 与 Eval 错峰运行。

### 13.2 资源预算

| 组件 | 内存 |
|---|---|
| PostgreSQL | 1–1.5 GB |
| Query | 300–500 MB |
| Ingest | 1.5–2.5 GB（解析峰值） |
| Eval | 300–500 MB |
| Gateway（Go） | 30–80 MB |
| Caddy | ~50 MB |
| 系统余量 | ≥ 1 GB |

峰值约 5.6 GB（Ingest 与 Eval 错峰）；worker 并发固定 1，解析大文件时暂停其他重任务。

### 13.3 日志与指标

- 结构化 JSON 日志，字段：`request_id / stage / latency_ms / config_version / index_version / error`；
- 每阶段耗时、token 成本、闸门判定、检索命中数；
- 每日汇总：请求量、反馈率、失败归因分布、p95、成本；
- 不以日志内容作为训练数据，除非脱敏并明确授权。

### 13.4 备份

- 每日 `pg_dump`，保留 7 天；
- 原件与 IR 归档到对象存储/本地卷；
- 备份恢复演练每季度一次；
- `rag_rgb` 可随时重建，不作长期备份。

### 13.5 密钥

- `DASHSCOPE_API_KEY` / `DEEPSEEK_API_KEY` 只放环境变量或 `.env`（不入库）；
- `.env` 加入 `.gitignore`；
- 日志不打印密钥；
- 轮换密钥后重启 API。

### 13.6 安全边界

- 不做多租户，但 API 仍需 Key；
- 数据库只监听 `127.0.0.1:15432`；
- 服务器防火墙只开放 80/443 与 SSH；
- 不连接、不修改 `<other-project>-postgres` 及任何 `<other-project>-*` 容器；
- 上传文件做类型与大小校验，解析进程限制内存。

---

## 14. 实施计划

### M0 地基

交付：

- monorepo 骨架（Go Gateway + Python services）、`pyproject.toml`、`go.mod`、ruff/mypy/pytest；
- 配置加载（YAML + 环境变量）；
- 迁移 0001/0002/0003 与迁移 runner；
- `job_runs` 表与 `JobQueue` 端口（PG 实现，MQ 可替换）；
- 核心契约：`EmbeddingSpec`、`Evidence`、`GateDecision`、`Citation`；
- `request_traces` 写入与查询；
- 评测 runner 骨架与冻结数据集加载；
- 10% 对照流量分配逻辑。

退出标准：

- `pytest` 通过；
- `tracerag migrate` 可重复执行；
- 一条假请求能写入并读回 trace；
- `tracerag eval --dry-run` 可跑通。

### M1 检索与反馈

交付：

- 本地/云端 embedding、rerank provider；
- Docling 解析 + 解析路由占位；
- 父子块切分 + section path 注入；
- 入库 pipeline + `job_runs` worker；
- dense 检索 + 精排 + 上下文组装；
- Gateway 路由 `/v1/query`、`/v1/documents`，SSE 透传；
- Query / Ingest 独立容器；
- 显式/隐式反馈接口；
- 分层抽样 + 日报告。

退出标准：

- 33 份旧语料入库成功，0 失败；
- 机器集 hit@1（含精排）≥ 0.75；
- 反馈可写入并按天汇总；
- 随机对照流量可区分。

#### M1 实测记录（2026-11-25）

实现口径：先用旧项目已解析的 33 份 `ir.json` 复现基线，Docling 真实 PDF 解析顺延到 M1.5；父子块切分复用旧 `structure-v1`，chunk 数与旧基线完全一致。

| 项 | 实测值 |
|---|---|
| 文档 / chunk / parent / 子块向量 | 33 / 1001 / 160 / 841（与旧基线完全一致） |
| 向量空间 | `qwen3-embedding-0.6b@1024@v1`（本地 4060） |
| 精排 | `bge-reranker-v2-m3`，recall 50 → rerank 50 → top 10 |
| hit@1 / hit@5 / hit@10 | 0.670 / 0.900 / 0.940 |
| MRR | 0.771 |
| 分组 | direct 0.773；paraphrase 0.567；zh 0.839；en 0.560；scanned 0.571 |
| 旧基线（text-embedding-v4 + qwen3-rerank） | hit@1 0.767 / hit@5 0.953 / hit@10 0.983；MRR 0.851 |
| BGE-M3 本地复测 | hit@1 0.670 / hit@5 0.883 / hit@10 0.930；MRR 0.768 |
| Qwen3-Reranker-0.6B 本地复测（30 条，top50） | hit@1 0.600；英文 0.929，中文 0.167；无净提升 |

结论：**功能闭环已完成，但质量门槛未达 0.75**。BGE-M3 与 Qwen3 的排序在 300 条里有 272 条完全相同，说明当前瓶颈不是 embedding，而是 **reranker**：旧基线用的是 `qwen3-rerank`，当前本地用的是 `bge-reranker-v2-m3`。进一步试了本地 `Qwen3-Reranker-0.6B`，英文明显变好但中文明显变差，30 条上 hit@1 仍是 0.60；这说明旧基线的 `qwen3-rerank` 很可能是更大的云端模型，0.6B 本地模型补不上这 10pp。切分、chunk_id、父子关系、候选集都已对齐，下一步只能在"恢复云端 qwen3-rerank"和"接受 0.67 基线"之间选，不再下载更多本地 0.6B 模型。

### M2 归因与热参数自动闭环

交付：

- 失败分类 + 反事实阶梯；
- LLM judge（证据覆盖 / claim 支持）；
- shadow 模拟器（基于 trace 候选集）；
- canary 分配、最小样本、决策；
- `recall_k` / `ef_search` / `rerank_top_n` 控制器；
- Eval Worker 独立容器 + APScheduler 定时任务；
- 护栏与自动回滚；
- `experiments` / `config_versions` 记录。

退出标准：

- 两周内至少 3 次自动变更，均有实验记录；
- 零未处理护栏越界；
- 冻结 holdout 不退化；
- 对照组与实验组指标可比较。

#### M2 当前进度（2026-11-25）

已完成：

- DeepSeek 生成 provider（百炼账户额度受限，生成切到 DeepSeek）；
- 可答性闸门（LLM judge，结构化 JSON，阈值降级）；
- 上下文组装（父块去重、token 预算、引用编号）；
- 引用编号校验（未知编号 / 未使用编号）；
- Query API 返回 `answer / gate / citations / citation_check`，并写 trace；
- 失败归因 v1（gold 定位 stage/subtype + oracle/rerank-off/gate 反事实），写入 `failure_cases`；
- 日报告与抽样（随机 + 负反馈）；
- RGB 答案 LLM 判分、金标上下文答案测试、反事实 fake-answer 测试。

未完成：

- `k=200` 全库反事实与按日批量归因报告（单条 trace 的 oracle/rerank-off/gate 反事实已完成）；
- shadow 模拟、canary 分流、热参数控制器、护栏自动回滚；
- Eval Worker 的 APScheduler 定时任务与实验报告。

状态：**M2 未达退出标准**，答案链路已打通，自动闭环还需继续。

#### RGB 基准复测（2026-11-25）

改用 RGB `zh_fact` 的 100 条数据，不再使用个人 33 份 PDF 语料：

| 指标 | 新系统 | 旧 RGB 报告 |
|---|---|---|
| 文档 / passage chunk / positive 金标 | 100 / 1366 / 418 | — |
| hit@1 | 0.43 | 0.44 |
| hit@3 | 0.91 | 0.94 |
| hit@5 | 0.96 | 0.97 |
| MRR | 0.658 | 0.678 |
| 答案准确率（启发式） | 0.90 | 0.907 |
| 答案准确率（LLM judge，端到端） | 0.56 | — |
| 答案准确率（LLM judge，金标上下文） | 0.96 | 0.907 |
| 反事实 followed_fake_rate | 1.00 | 0.969 |
| 反事实 kept_gold_rate | 0.04 | — |
| 未知引用数 | 0 | 0 |
| gate 分布 | full 46 / partial 53 / none 1 | — |

结论：

- 检索链路与旧 RGB 报告基本对齐；
- 生成器在**金标上下文**下准确率 0.96，说明生成能力不是主要短板；
- 端到端只有 0.56，差距来自检索把 positive / positive_wrong / negative 混在一起，模型看到矛盾证据后选择"无法确定"；这是正确的保守行为，但拉低 benchmark 准确率；
- 反事实 followed_fake_rate 1.00，说明模型会跟随错误证据，是 M2 必须处理的鲁棒性问题；
- 启发式 0.90 过高，因为金标字符串出现在冗长答案里就算命中；后续统一用 LLM judge。

下一步应做上下文一致性过滤 / 矛盾证据检测，而不是继续换生成模型。

#### RGB 一致性规则验证（2026-11-25）

只使用 RGB 数据，先验证"近重复文本 + 差异片段"规则层。金标对按 `positive[i]` 与 `positive_wrong[i]` 下标对齐（此前用笛卡尔积会把互不相关的交叉对算进 recall 分母，分母虚高到 2348，已修正）：

| 指标 | 结果 |
|---|---|
| positive vs positive_wrong 对齐对 | 418 对（实体冲突 333 / 数字冲突 85） |
| 冲突召回 | **1.000**（418/418） |
| precision | 0.948 |
| positive vs positive 误报率 | 0.022（21/965） |
| positive vs negative 误报率 | 0.001（2/1649） |
| 记录级冲突标记率 | 1.000（100/100） |
| top-5 检索上下文中含冲突的记录 | **94/100** |
| top-5 平均冲突对数 | 1.83 |

结论：RGB 的 positive_wrong 是"逐字改写、只替换一个数字或实体"，规则层可以 100% 抓住这类冲突，且误报很低。真正的问题是 top-5 检索上下文里有 94% 包含冲突证据，这直接解释了端到端 0.56 与金标上下文 0.96 的差距。规则层对改写型/隐含矛盾仍会漏，后续需要 NLI；当前先不接 gate，避免把 100% 记录都判冲突。

#### RGB NLI 验证（2026-11-29）

模型：`IDEA-CCNL/Erlangshen-Roberta-330M-NLI`（330M 中文三分类），本地 `services/model-svc-nli`，`127.0.0.1:8773`，fp16 显存约 620MB。同一套 418 对金标上对比：

| 方案 | 冲突召回 | precision | P–P 误报 | P–N 误报 | 记录级标记 |
|---|---|---|---|---|---|
| 规则层（近重复 + 差异分类） | **1.000** | 0.948 | 0.022 | 0.001 | 100/100 |
| NLI 单独（contradiction ≥ 0.5） | 0.866 | 0.326 | 0.181 | 0.347 | 98/100 |
| 规则 **or** (NLI 且相似度 ≥ 0.5) | 1.000 | 0.946 | 0.022 | 0.002 | 100/100 |
| 规则 **or** (NLI 且相似度 ≥ 0.7) | 1.000 | 0.948 | 0.022 | 0.001 | 100/100 |

关键发现：

1. **NLI 单独漏检 13.4%（56/418）**，且漏检集中在"长句里替换一个实体"：`ENTITY_CONFLICT` 类 333 对里 35 对判成 entailment/neutral（例如长句中 `武汉→成都` 仍判蕴含），`NUMERIC` 类 85 对里 16 对漏（`1361万→161万`、`10.94‰→5.94‰` 被判蕴含）。这类细粒度差异正是字符级 diff 的强项。
2. **NLI 单独误报极高**：不相关文本对（P–N）有 34.7% 被判 contradiction，P–P 也有 18.1%。中文 NLI 模型在"两段无关文本"上倾向输出矛盾，不能无条件用于检索上下文。
3. **混合方案没有增量收益**：规则层已覆盖全部对齐对，NLI 只在 overlap ∈ [0.5, 0.7) 区间多标了 2 对 P–N 误报；overlap 提到 0.7 后混合结果与规则层完全一致。top-k 层面两者都是 94/100，没有额外覆盖。

结论：在 RGB 这类"单点替换"冲突上，规则层严格优于 NLI，**NLI 不作为主检测器**；保留为可选项，只用于规则层不确定的"中等相似度改写对"（0.5 ≤ sim < 0.8）做二次确认，并且必须带词面重叠门控。RGB 没有"语义改写型矛盾"样本，NLI 真正的用武之地（改写/蕴含冲突）无法用该基准证明，需要另建语料。下一步试了**答案忠实性校验**，见下节。

#### NLI 答案支持实验（2026-11-30，结论：不能当判分器）

把 NLI 接到生成答案后：按句切 claim，premise 用该句引用到的证据正文，hypothesis 用去掉 `[n]` 的句子，entailment ≥ 0.5 记为支持。基于 `rgb_e2e_judged_100.json` 已有的 99 条带引用答案回放，不重新生成：

| 指标 | 正确 (n=56) | 错误 (n=43) | AUC |
|---|---:|---:|---:|
| 平均 support_rate | 0.629 | 0.451 | 0.702 |
| 只统计带引用 claim 的支持率 | 0.678 | **0.803** | **0.343（反向）** |
| 引用覆盖率 coverage | 0.927 | 0.573 | **0.947** |
| 平均 contradiction claim 数 | 0.25 | 0.16 | — |

关键结论：

1. **NLI 的 aggregate 支持率有一点区分度（AUC 0.702），但只统计“有引用的句子”后方向反转（0.343）**。错误答案往往语气确定、引用看起来“支持”自己的错误结论；正确答案反而包含更多限定、跨段和“资料没有找到”的句子。
2. **真正强的是引用覆盖率（AUC 0.947）**：错误答案有大量无引用 claim，正确率与“是否逐句给引用”高度相关。这是 citation discipline 信号，不是 NLI 的功劳。
3. 因此 NLI **不能作为 gate / 判分器 / 自动拒答信号**；只能作为可选的逐 claim 解释和人工复核辅助。在线配置默认 `nli.online: false`，要用需显式开启；离线 `eval-rgb --nli-support` 会记录逐句 support。报告：[rgb_nli_support_100.json](../bench/reports/rgb_nli_support_100.json)。

#### scope 方案验证（2026-12-01，结论：不采用）

曾尝试用“句法 frame + 领域 part-of 本体 + NLI”解决“正极材料能量密度 vs 电池能量密度”这类范围/粒度不匹配：

- 规则版 frame 在 30 条手工句式上 30/30；
- 但旧项目 300 条真实 query 上 query frame 覆盖率为 **0%**；
- spaCy `zh_core_web_sm` 也只到 **9.3%**，query/evidence 两边可解析 **0/300**；
- NLI-only 在手工集上大量误报 contradiction。

结论：**当前 frame 抽取方案无法覆盖真实 query，不能接可答性闸门**。代码、数据集与 scope 相关报告已回退；此记录保留为负结果。若继续，需要先解决 LTP/HanLP 或 LLM 结构化抽取，再重做数据与评测。

#### dense + rerank RRF 融合（2026-12-01，候选）

本地 reranker 的主要问题是把 dense 第 1 但 rerank 第 8 的 gold 压下去。用 dense 名次和 rerank 名次做加权 RRF（`1/(60+rank_dense) + 2/(60+rank_rerank)`），在同一批 300 条 query、同一批 841 个 chunk、recall 50 上对比：

| 配置 | hit@1 | hit@5 | hit@10 | MRR |
|---|---:|---:|---:|---:|
| 纯 rerank | 0.6667 | 0.9067 | 0.9367 | 0.7732 |
| dense+rerank RRF | **0.6867** | **0.9167** | **0.9533** | **0.7865** |
| score blend 0.05 | 0.6767 | 0.9100 | 0.9533 | 0.7821 |

RRF 把 hit@1 提高 2.0pp、hit@5 提高 1.0pp、hit@10 提高 1.7pp；仍未达到云端 qwen3-rerank 的 0.763，但方向是正的。配置新增 `retrieval.rerank_fusion: rerank|rrf`，默认仍是 `rerank`。

同一批 L2 100 条上继续验证 gate（本地 reranker，top8 进入 gate）：

| 子集 | 指标 | 纯 rerank | RRF |
|---|---|---:|---:|
| all | AUC | 0.847 | **0.856** |
| all | 正例接受率 | 0.780 | **0.820** |
| all | 负例漏过率 | **0.160** | 0.180 |
| formal | AUC | 0.6905 | 0.6905 |
| formal | 正例接受率 | 0.667 | 0.667 |
| formal | 负例漏过率 | 0.286 | 0.286 |
| domain_out | AUC | 0.466 | **0.948** |

formal 没变差，all 略升，domain_out 明显修复；但 all 的负例漏过率 +2pp，样本只有 100，先保持默认 `rerank`，等更大样本或开启 shadow 再决定。报告：[l2_rrf_gate_ab_100.json](../bench/reports/l2_rrf_gate_ab_100.json)。

对 100 条做 5000 次 paired bootstrap：AUC 差 +0.009，95% CI [-0.018, 0.043] 跨 0；正例接受率 +0.040，CI [0.000, 0.102]；负例漏过率 +0.020，CI [0.000, 0.068]。结论：**RRF 的排序收益在 300 条 retrieval 上稳定，但 gate 层差异在 100 条上不显著**，默认保持 `rerank`。报告：[l2_rrf_gate_bootstrap.json](../bench/reports/l2_rrf_gate_bootstrap.json)。

#### Shadow 300 条（2026-12-02）

用 A 的 `rag_shadow` 独立库跑真实 API 路径：复制 33 文档 / 1001 chunk / 841 embedding，启动本地模型与 Query API，把 300 条机器 query 逐条打到 `/v1/query`，生成 300 条 trace。

| 配置 | hit@1 | hit@5 |
|---|---:|---:|
| 当前 rerank | 0.6700 | 0.9000 |
| dense+rerank RRF | **0.6833** | 0.9000 |

300 条里 299 条 top8 顺序发生变化；hit@1 +1.33pp，hit@5 不变。和离线 300 条 retrieval 的 +2.0pp 方向一致，但略小。报告：[shadow_rrf_300.json](../bench/reports/shadow_rrf_300.json)；生成记录：[shadow_generated_300.json](../bench/reports/shadow_generated_300.json)。

注意：这是 **benchmark trace**，不是生产流量；只能验证链路和排序，不能代表真实用户分布。

正式命令已收口为 `tracerag shadow --limit 300 --top-k 8 --out bench/reports/shadow.json`：只读 `request_traces` 的候选集，输出每条 trace 的 top-k 变化和可选 gold 命中，不会写回线上库。

#### Canary / 护栏 / 自动回滚（2026-12-03）

M2 的最小闭环已接上，默认关闭：

- `tracerag canary start` 在 `rag.experiments` 创建 running 实验，返回 `experiment_id`；
- 配置 `canary.enabled=true` + `canary.experiment_id` 后，API 按 request_id 稳定分桶；
- treatment 使用 `canary.treatment_rerank_fusion`（默认 `rrf`），control 保持原配置；
- trace 记录 `arm` / `experiment_id`，迁移见 `0005_trace_arm.sql`；
- Eval Worker 每 5 分钟跑 `canary_tick`，按 treatment 计算 p95 延迟、单次成本、回答率；
- 任一护栏越界 → `experiments.decision=rolled_back`，API 看到实验不是 running 就回到 control；
- 样本不足保持 running；样本足够后按 answer_rate lift 判 promoted / inconclusive。

启动前还有三道防振荡检查：同一参数 7 天冷却、30 天内回滚 2 次冻结转人审、每周变更预算（`autopilot.max_changes_per_week`）。`tracerag canary start` 返回非 0 并打印原因。

#### 参数注册表与配置版本（2026-12-03）

- `tracerag params seed` 写入 7 个热/温参数的范围与步长；`tracerag params list` 查看；
- `tracerag canary start` 会先校验参数已注册、目标值在 min/max 内且落在 step 上，再创建 `config_versions` 里的 canary 版本；
- `tracerag config create` / `activate` / `list` 管理配置版本，`activate` 会把旧 active 置为 retired；
- 实验的 `config_version` 指向这个版本，作为回放/回滚锚点。

当前配置版本只做审计和实验锚点：API 运行时仍从 YAML/env 加载，不会自动热切 DB 里的 active 版本；这一步等控制器成熟后再接。

#### M2 收口：显著性、锁、shadow 定时与控制器（2026-12-03）

- canary 的 answer_rate lift 现在用两个比例 z 检验；`p <= autopilot.significance_alpha` 才 promoted，否则 inconclusive；
- Eval Worker 用 PostgreSQL advisory lock 保证多副本只有一个 tick 在跑；
- 新增每 6 小时 `shadow_tick`（回放最近 500 条 trace）和 `controller_tick`；
- `controllers.py` 根据 p95 与 `failure_cases` 的 `retrieval/gold_not_*` 提出单参数建议：
  - 延迟超限 → 降 `rerank_top_n`；
  - 召回失败率高 → 升 `recall_k` / `ef_search`；
- 控制器只提案，不直接改配置；是否创建实验仍由 canary 流程和预算/冷却决定。

注意：M2 退出标准里的“两周至少 3 次自动变更”需要真实流量时间，不是代码能替代的；当前完成的是可运行闭环和验证。

#### M3 第一切片：闸门/预算控制器（2026-12-03）

`controllers.py` 在原有 recall/ef/rerank 之外补了两类建议：

- 闸门：`gate none` 比例 ≥ 0.20 或 `gate/false_reject` ≥ 0.02 → 降 `gate.threshold` 0.02，最低 0.45；
- 预算：平均单次成本超过护栏 → 降 `context_budget` 500，最低 4000。

直接用：

```powershell
tracerag autopilot propose
```

控制器仍然只提案，不直接改配置；是否进入 canary 由注册表范围、冷却和预算决定。

尚未做：24 小时长跑与外部告警；A 上容器已 healthy。

#### 语料 ×3 探针演练（2026-12-03）

新增：

- `bench/datasets/probes_30.jsonl`：30 条 query + gold chunk；
- `tracerag probe --queries ... --baseline ...`：跑固定探针，比较 hit@1/hit@5/p95；
- `compare_probe`：hit@1 下降 >5pp 或 p95 >1.5x 判 degraded。

在 `rag_shadow` 上演练（复制语料 2 次，得到 99 文档 / 3003 chunk；演练后已删除副本并恢复 33/1001）：

| 语料 | hit@1 | hit@5 | p95 | 判定 |
|---|---:|---:|---:|---|
| 33 文档 / 1001 chunk | 0.6333 | 0.9000 | 1363ms | baseline |
| 99 文档 / 3003 chunk（重复副本） | 0.0000 | 0.6333 | 1461ms | degraded |

探针正确触发了退化：hit@1 从 0.633 掉到 0，原因是重复副本把原 gold 挤出 top1，hit@5 仍保留 0.633。

注意：这是**重复副本的合成 ×3**，不是新增真实文档；它验证的是“语料规模变化时探针能报警”，不能代表真实语料增长的语义退化。真实演练需要 3 倍不同文档。

入库链路已接上同一个探针：

```powershell
tracerag ingest-legacy --runs ... --storage ... `
  --probe-queries bench/datasets/probes_30.jsonl `
  --probe-baseline bench/reports/probe_baseline_30.json `
  --block-on-degraded
```

- 入库完成后先跑探针；
- `degraded` 且 `--block-on-degraded` 时，删除本次新增的 doc，并恢复之前的 active spec；
- 只回滚本次新增 doc：如果某 doc 是覆盖已有 doc，旧版本无法用这个机制恢复；
- `ingest-rgb` 同样支持这组参数。

#### 最小可视化（2026-12-03）

```powershell
tracerag dashboard --out bench/reports/dashboard.html
```

生成单文件 HTML，无 JS/外部依赖，包含：

- trace 数、p95、平均成本、实验数、参数数；
- gate 分布、canary arm；
- 最近实验（decision / answer_lift / p_value）；
- Top 失败类型、配置版本；
- probe baseline 与 x3 对比。

数据来自 `request_traces / experiments / failure_cases / config_versions / param_registry` 和 `bench/reports`，只读，不改库。

动态版：`uvicorn tracerag.eval.api:app --port 8083`，`GET /v1/dashboard` 每次请求重新读库，按 `dashboard.refresh_seconds` 自动刷新；`GET /v1/dashboard/data` 返回 JSON。

#### 蓝绿重建与冷变更升级（2026-12-03）

蓝绿重建：

```powershell
tracerag rebuild --target-dsn <green_dsn> --rgb rgb_zh_fact.jsonl `
  --probe-queries bench/datasets/probes_30.jsonl `
  --probe-baseline bench/reports/probe_baseline_30.json
```

- target 必须是空库；命令先迁移，再入库，再跑探针；
- `promote=true` 才建议在部署层把 `TRACERAG_DATABASE__DSN` 切到 target；
- 命令不自动切线上，也不删除 target；失败保留现场供排查；
- legacy IR 用 `--runs/--storage`，RGB 用 `--rgb`。

实际演练（2026-12-03）：在 A 上建空 `rag_green`，用 legacy 33 文档重建，结果 33 文档 / 1001 chunk；探针 hit@1 0.6333、hit@5 0.9000、p95 1566ms，对比 baseline hit_drop=0、p95_ratio=1.149，`promote=true`。目标库保留，未切线上。报告：[bluegreen_legacy_33.json](../bench/reports/bluegreen_legacy_33.json)。

RGB 演练（2026-12-03）：从 `rag_rgb` 反推 100 条 passage 记录与 30 条 RGB 探针，写入空 `rag_green_rgb`；结果 100 文档 / 1366 chunk，hit@1 0.4333、hit@5 0.9333、p95 314ms，对比 baseline hit_drop=0、p95_ratio=0.879，`promote=true`。注意这是 reconstructed 输入，不是原始 RGB 文件。报告：[bluegreen_rgb_30.json](../bench/reports/bluegreen_rgb_30.json)。

5 分钟 soak（2026-12-03）：本地同时启动 Eval API 与 Eval Worker，每 5 秒请求 `/health` 与 `/v1/dashboard`；305.5s 内 108/108 个请求 200，0 错误，health p95 32.01ms，dashboard p95 688.34ms。报告：[soak_eval_5m.json](../bench/reports/soak_eval_5m.json)。这不是 24 小时验收，只证明进程可并行、接口在 5 分钟内稳定。

24/7 部署（2026-12-03）：A 上构建 `tracerag-eval:local`，用 `deploy/run-eval.sh` 启动 `tracerag-eval` 容器（`restart unless-stopped`、healthcheck、127.0.0.1:8083）。部署后 5 分钟 soak：116/116 请求 200，0 错误，health p95 88.74ms，dashboard p95 157.04ms。容器当前 `healthy`；24 小时长跑与外部告警仍未做。报告：[soak_deployed_5m.json](../bench/reports/soak_deployed_5m.json)。

冷变更升级：

```powershell
tracerag autopilot escalate
```

- `recall_k/ef_search` 已到上限且 `gold_not_*` 仍高 → chunk/parser campaign；
- `context_contamination` 高 → chunk/parent 检查；
- `gold_context_failed` 高 → generation prompt，而不是继续调检索。

`ood_leak_rate`、`faithfulness`、`error_rate` 目前 trace 没有足够标签/字段，guardrails 明确列在 `skipped`，不伪造指标。

#### 未采用方案汇总（2026-12-02）

为保留负结果、避免重复试验，把 2026-11-30 到 12-02 的尝试汇总到 [negative_experiments_2026-12-02.json](../bench/reports/negative_experiments_2026-12-02.json)：

| 方案 | 结论 | 关键数据 |
|---|---|---|
| 句法 scope frame | 不采用 | 真实 300 query：规则 0%，spaCy 9.3%，both 0% |
| LLM scope-aware gate | 不采用 | all AUC 0.894→0.909，formal 0.815→0.759 |
| LLM facet-aware gate | 不采用 | formal AUC 0.815→0.759，negative leak 0.190→0.286 |
| query rewrite | 不采用 | hit@1 0.720→0.720，gold top8 95/100→95/100 |
| dense+rerank RRF | 候选，默认关闭 | hit@1 0.667→0.687；gate AUC CI 跨 0 |

对应代码分支已删除；以后要继续 scope/gate 方向，先看这张表和报告，不要从“再调 prompt”开始。

#### 上下文冲突过滤实验（2026-11-30，结论：不可行）

目标：在 gate/组装前用规则层检测 top-k 内的冲突证据，按"同断言多数票"丢弃少数派，看端到端 0.56 能否提升、反事实 `followed_fake` 能否下降。

实现：`src/tracerag/answer/conflict.py`（差异片段掩码 → 断言键 → 变体投票），`tracerag filter-rgb` 离线命令读取已有 `rgb_m2_100.json` 的 `top_ids`，用同一批片段跑"未过滤 vs 过滤"两路生成，同一 judge 判分。

三个独立测量：

| 测量 | 结果 |
|---|---|
| top-5 内冲突来源 | 96/100 条含冲突；冲突对 171/201 是"金标↔造假"，金标↔金标仅 6 对 |
| top-5 内金标/造假票数 | 金标多数 24 条、造假多数 30 条、平票 42 条 |
| 按精确文本聚类的过滤触发（全量） | **0/100 触发**：175 个冲突组全部为 1v1 或 1v1v1v1 平票 |

原因：RGB 的 `positive_wrong` 是"某一条 positive 的逐条改写"，语料里每条真值旁边就有一条等量、等排名的假值（1:1 构造）。不同文章的金标措辞不同，规则层只能把"同一篇文章的金标↔假值"聚成一组，因此永远是 1v1；即便改成按取值投票，理论结果也是"只留金标 24 / 只留假值 30 / 两者都在 42"——**丢少数派净收益为负**，平票与假值多数这两类（72%）没有任何上下文内信号可判。

同时验证了评测噪声：同一条目上下文完全相同时，两次生成+judge 在小样本上出现 0.5 vs 0.6 的差异，说明 judge 波动在 ±1 条量级，后续对比必须用同一批次重跑而非跨报告比较。

结论：**上下文冲突过滤在 RGB 上没有提升空间**，不是实现问题，而是基准里真值与假值在上下文内不可区分。反事实 `followed_fake` 也不会因过滤下降——反事实上下文只有单条造假证据，没有冲突对可过滤。

`conflict.py` 保留为"精度优先、只在有 ≥2 票唯一多数时才动手"的安全组件（RGB 上恰好不触发），`filter-rgb` 保留为复跑工具；真正能解决这类问题的信号必须在上下文之外：

1. **来源可信度**：权威来源白名单 / 域名信誉，生产环境最直接；
2. **全语料取证**：同一取值在多少篇独立文档中出现（真实语料里真值被重复引用远多于假值；RGB 是 1:1 构造，无法体现）；
3. **反馈驱动的取值可信度**：冲突 + 用户反馈入库，按取值累计可信分——与自迭代闭环一致，是后续方向；
4. **答案级自一致性**：对证据子集多次生成再投票，成本约 3–5 倍，但不需要真值。

#### 质量基建补丁（2026-11-30）

这一轮不改变默认模型，只补“让指标可复现、让 trace 可回放”的基础设施：

1. **qrels locator 落地**：切分时为每个子块写入 `meta.char_spans`（页面文本按阅读顺序、换行连接、丢弃页眉页脚），新增 `eval/locator.py` 做 `doc_content_hash + page + char range → chunk` 映射；`tracerag eval-l1 --qrels` 不再依赖旧 `queries.jsonl` 的 `chunk_id`。映射不到的 qrels 会进入 `unresolved_queries`，不会静默算 0。历史 33 份数据需要重新入库才会带 `char_spans`。
2. **trace 元数据**：`config_version` 改为由生效配置派生；`candidates` 存召回全集（不再只存精排 top-k）；`index_version` 带上 chunker/parser 版本；`cost_cny` 从 LLM 返回的 usage 估算（价格在 `models.llm.input_price_per_1k/output_price_per_1k` 配置，0 表示未配置）。
3. **云端 rerank 只做校准**：新增 `providers/rerank/bailian.py`，`rerank.provider=bailian` + `model=qwen3-rerank` 仅用于复现旧基线；默认仍是本地 `bge-reranker-v2-m3`。长期部署形态见 ADR-0010。
4. **测试**：新增 rerank 适配器、locator 字符区间、config version、Query API trace 的测试；当前 `99 passed / 5 skipped`（无 DB），集成 104 passed。

#### 云端/本地 rerank A/B（2026-11-30）

为了回答“0.670 是链路退化还是 reranker 退化”，用同一批 841 个子块、同一套本地 Qwen3-Embedding 候选（top50），只替换 reranker，跑了 300 条机器 query：

| 配置 | hit@1 | hit@5 | hit@10 | MRR |
|---|---|---|---|---|
| dense（无 rerank） | 0.550 | 0.853 | 0.910 | 0.691 |
| 本地 bge-reranker-v2-m3 | 0.667 | 0.907 | 0.937 | 0.773 |
| 云端 qwen3-rerank | **0.763** | **0.960** | **0.980** | **0.851** |

分组看，差距集中在英文和改写：英文 hit@1 0.554 → 0.744（+19.0pp），paraphrase 0.560 → 0.673（+11.3pp）；中文几乎持平（0.839 → 0.847）。扫描件本地反而更好（0.571 vs 0.286），但只有 14 条，不足以做路由决策。300 条中云端更好 71 条、本地更好 30 条、194 条排名相同。

结论：**0.670 → 0.763 的差距确实来自 reranker，而不是 embedding 或候选集**；云端结果也基本复现旧项目 0.767。云端只用于校准，长期仍要选本地 reranker（见 ADR-0010）。报告：[rerank_ab_local_vs_cloud.json](../bench/reports/rerank_ab_local_vs_cloud.json)。

#### 闸门标定（2026-11-30）

条件：旧项目 100 条 golden，本地 Qwen3-Embedding 取 top50，分别用云端 qwen3-rerank / 本地 bge-reranker 取 top8，DeepSeek 做 gate judge，阈值 0.55。

| 检索/rerank | 子集 | n | 三态 AUC | 正例接受率 | 负例漏过率 |
|---|---|---|---|---|---|
| 云端 qwen3-rerank | all | 100 | **0.894** | 0.840 | 0.100 |
| 云端 qwen3-rerank | formal | 30 | **0.815** | 0.778 | 0.190 |
| 云端 qwen3-rerank | domain_out | 30 | 0.983 | 1.000 | 0.0345 |
| 本地 bge-reranker | all | 100 | 0.848 | 0.800 | 0.180 |
| 本地 bge-reranker | formal | 30 | 0.667 | 0.667 | 0.333 |

本地 rerank 不只会拉低检索 hit@1，也会让闸门更难：formal 正例接受率从 0.778 降到 0.667，负例漏过率从 0.190 升到 0.333。**闸门不能替代 reranker 的质量**。

注意：这里的 AUC 用三态决策 ordinal（full=1 / partial=0.5 / none=0）计算。直接把 `confidence` 当可答性概率会得到 **0.281** 的反向 AUC——`confidence` 表示“对该判定的置信度”，不是“证据足够回答的概率”，不能直接当闸门分数。

云端检索下，gate 对 45/50 条不可答判 none，但 formal 仍有 4/21 条负例漏过、2/9 条正例被拒；需要调整 prompt/阈值或引入证据覆盖度特征。报告：[l2_gate_calibration_2026-11-30.json](../bench/reports/l2_gate_calibration_2026-11-30.json) 与 [local 版](../bench/reports/l2_gate_calibration_local_2026-11-30.json)。

### M3 闸门/预算控制器与语料增长

交付：

- `gate_threshold` / `context_budget` 控制器；
- 语料增长触发器与探针集；
- 冷变更升级建议（chunk/embedding/parser campaign）（已完成）；
- `rag_rgb` 蓝绿重建流程（已完成命令，未做服务器演练）；
- 复核 CLI/最小可视化（已完成）；
- 服务器部署与定时任务（未完成）。

退出标准：

- 做一次"语料 ×3"演练：系统检测退化，自动调热参数或明确升级；
- 闸门控制器开启后泄漏率与回答率均达标；
- 自动回滚演练成功；
- 部署后 24/7 可访问，p95 达标。

---

## 15. 风险与开放问题

### 15.1 风险

| 风险 | 影响 | 缓解 |
|---|---|---|
| 低流量统计功效不足 | 自动调参把噪声当信号 | 死区、最小样本、永久对照、连续回滚降级人审 |
| 反馈有偏 | 只优化差评场景 | 随机对照 40% + 内部抽样 |
| 服务器 CPU 弱 | 入库慢、本地精排超时 | 离线在开发机；在线走云 API |
| 云 API 成本/出域 | 费用与合规 | 成本护栏、缓存、provider 可切 |
| OCR 天花板 | 扫描件答不准 | 置信度标记、显式降级、不假装能答 |
| HNSW 过滤衰减 | 召回静默下降 | `iterative_scan`、探针集、精确扫描对照 |
| 参数交互/振荡 | 越调越差 | 单参数变更、变更预算、冷却、回滚 |
| 冷变更耦合 | 重建后质量不确定 | `rag_rgb` 蓝绿、人审、A/B |
| 语料污染/重复 | 检索重复、答案拼接错 | 内容 hash 去重、near-dup 检测 |
| 密钥泄露 | 费用与安全 | 环境变量、`.gitignore`、日志脱敏 |
| 4 服务单机部署 | 资源竞争、单点故障 | 容器 `mem_limit`、健康检查、Ingest/Eval 错峰 |
| PG 队列锁竞争 | worker 饥饿或重复执行 | `SKIP LOCKED`、`job_runs` 状态机、消费幂等 |
| 过早引入 MQ | 运维复杂度上升 | v1 延后；`JobQueue` 端口隔离，满足触发条件再换 |

### 15.2 开放问题

1. `DASHSCOPE_API_KEY` / `DEEPSEEK_API_KEY` 是否可用？若不可用，M1 只能先跑本地 model-svc。
2. 在线精排默认用 bge 还是 Qwen3-Reranker？需要下载 Qwen3 权重并做 A/B。
3. LLM judge 的日预算上限是多少（元/天）？决定抽样量。
4. v1 是否需要最小 Web 页面，还是 CLI + API 即可？
5. 文档保留与删除策略：原件保留多久？是否支持用户删除？
6. 是否需要在 M3 之后做 embedding/reranker 微调？先用评测证明域差距再决定。
7. 语料增长到 10 万 chunk 时，是否接受"服务器只做服务、重建在开发机"的运维方式？
8. 什么时候引入 MQ？触发条件建议：任务量 > 500/天、需要多消费者并行、或需要跨机分发；届时只替换 `JobQueue` 实现，不改业务代码。

---

## 16. 附录

### A. 旧系统基线

| 指标 | 值 |
|---|---|
| 文档 / 页 / chunk | 33 / 331 / 1001 |
| 父 chunk | 160 |
| 解析失败 | 0 |
| 首次端到端耗时 | 2574.7 s |
| chunk token p50 / p95 | 475 / 607 |
| hit@1 / hit@5 / hit@10（无重排） | 0.533 / 0.850 / 0.917 |
| hit@1 / hit@5 / hit@10（重排后） | 0.767 / 0.953 / 0.983 |
| MRR（无重排 / 重排） | 0.678 / 0.851 |
| 真人 top-1 余弦 | 0.561 |
| 机器 top-1 余弦 | 0.693 |
| 单次重排（20 候选） | p50 0.20 s |
| 单次查询成本 | 约 ¥0.012 |

### B. 资产路径

```text
<legacy-ragagent>\bench\samples\real\zh       中文样本
<legacy-ragagent>\bench\samples\real\en       英文样本
<legacy-ragagent>\_archive\2026-11-25-clean-reset\bench\baseline\REPORT.md
<legacy-ragagent>\_archive\2026-11-25-clean-reset\bench\baseline\queries.jsonl
<legacy-ragagent>\_archive\2026-11-25-clean-reset\bench\baseline\human_queries.jsonl
<legacy-ragagent>\_archive\2026-11-25-clean-reset\bench\baseline\human_queries_hard.jsonl
<legacy-ragagent>\_archive\2026-11-25-clean-reset\bench\eval\l2_baseline.json
<legacy-ragagent>\_archive\2026-11-25-clean-reset\bench\eval\l3_baseline.json
```

### C. 术语

| 术语 | 含义 |
|---|---|
| 热参数 | 不需要重建索引、可在线生效的参数 |
| 温参数 | 需灰度但无需重建（prompt、RRF 权重） |
| 冷参数 | 需重解析/重切分/重嵌入/重建索引 |
| 反事实阶梯 | 通过逐层消融定位失败阶段的诊断流程 |
| 可答性闸门 | 独立判断证据是否足以回答问题的组件 |
| 对照流量 | 固定使用冻结配置的流量，用于测量真实提升 |
| 死区 | 指标未越过该范围时不触发调整 |
| 蓝绿切换 | 在 `rag_rgb` 建新索引，验证后切换 `active_index` |

### D. 参考资料

- Qwen3 Embedding: <https://arxiv.org/pdf/2506.05176>
- Qwen3 Embedding 官方博客: <https://qwen.ai/blog?id=qwen3-embedding>
- ConTEB / contextual embeddings: <https://huggingface.co/blog/manu/conteb>
- Late Chunking 评估: <https://arxiv.org/html/2504.19754>
- ParadeDB 混合检索: <https://www.paradedb.com/blog/hybrid-search-in-postgresql-the-missing-manual>
- TigerData pg_textsearch: <https://www.tigerdata.com/docs/deploy/tiger-cloud/tiger-cloud-azure/tiger-cloud-extensions/pg-textsearch>
- MonkeyOCR: <https://arxiv.org/pdf/2506.05218v1>
- RAG 错误分类: <https://arxiv.org/pdf/2510.13975v2>
- RAG 失败模式分类: <https://aclanthology.org/anthology-files/pdf/trustnlp/2026.trustnlp-main.27.pdf>
- AutoRAG: <https://arxiv.org/html/2410.20878>
- LinkedIn 自演化客服系统: <https://arxiv.org/html/2608.10224>
- ROZA Graphs: <https://arxiv.org/pdf/2604.07595v3>
- Ada-ef 自适应 HNSW: <https://arxiv.org/html/2512.06636>
- SIM-RAG: <https://arxiv.org/pdf/2505.02811>
