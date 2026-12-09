# 架构

![architecture](architecture-v1.png)

## 服务边界

```mermaid
flowchart LR
  Client[Client / Web] --> Gateway[Go Gateway :8080]
  Gateway --> Query[Query Service :8081]
  Gateway --> Ingest[Ingest Service :8082]
  Gateway --> Auth[Auth Service :8084]
  Query --> PG[(PostgreSQL 16 + pgvector)]
  Ingest --> PG
  EvalAPI[Eval API :8083] --> PG
  EvalWorker[Eval Worker] --> PG
  Auth --> PG
  Query --> Models[Embedding / Rerank / LLM]
  Ingest --> Models
```

| 服务 | 职责 |
|---|---|
| Gateway | 鉴权、路由、统一入口 |
| Query | 检索、闸门、生成、引用校验、trace |
| Ingest | 解析、切分、向量化、入库、蓝绿重建 |
| Eval | 评测、shadow、canary、护栏、控制器、探针、面板 |
| Auth | 注册、登录、验证码、JWT / 刷新令牌 |
| PostgreSQL | 文档、chunk、embedding、trace、实验、配置版本 |
| 模型服务 | embedding / rerank / LLM，可本地可云端 |

## 请求链路

```text
1. Gateway 鉴权并生成 request_id
2. Query 读取 active spec / index version
3. embedding 召回 top-k
4. rerank 精排
5. 可答性闸门判断 full / partial / none
6. 组装上下文，调用 LLM 生成
7. 引用校验 + 可选 NLI 支持检查
8. 写 trace、成本、延迟、失败阶段
9. 返回答案、引用、gate、request_id
```

## 数据模型

| 表 | 用途 |
|---|---|
| `rag.documents` | 文档元数据 |
| `rag.chunks` | chunk 文本、父块、页码、字符区间 |
| `rag.embeddings` | 向量、spec_id、index_version |
| `rag.embedding_specs` | 向量空间指纹 |
| `rag.index_versions` | 索引版本与状态 |
| `rag.request_traces` | 每次请求的链路、成本、gate、arm |
| `rag.failure_cases` | 失败样本与阶段 |
| `rag.experiments` | canary 实验与决策 |
| `rag.param_registry` | 热参数范围、步长、默认值 |
| `rag.config_versions` | 配置版本与审计 |

## 关键设计

- **单库优先**：v1 不引入向量库、MQ、Redis；用 PG + pgvector 降低运维面；
- **端口适配**：业务层依赖 `providers/*/base.py`，不直接调用厂商 SDK；
- **迁移只增不改**：已合并的 SQL 不修改，变更写新文件；
- **trace 先行**：没有 trace 指标就不做自动决策；
- **实验锚点**：实验关联 `config_version`，回滚有明确目标；
- **冷热分离**：热参数自动调，冷变更（chunk/embedding/parser）走 campaign + 人审。

## 相关文档

- [trace.md](trace.md)：一次请求留下什么、怎么回查；
- [answerability.md](answerability.md)：闸门判决与拒答；
- [development-guide.md](development-guide.md)：设计决策与历史实验；
- [evaluation.md](evaluation.md)：指标与评测；
- [operations.md](operations.md)：部署与运行。
