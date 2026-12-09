# Trace：一次请求留下了什么

> 目标：任何一次回答都能事后复盘——用了哪些候选、丢了哪些证据、闸门怎么判、花了多少钱。
> 对应实现：`rag.request_traces` 表、`TraceRecord`、`src/tracerag/api/app.py`。

## 1. 记录内容

每次 `/v1/query` 写一行 `request_traces`：

| 类别 | 字段 | 说明 |
|---|---|---|
| 输入 | `query`、`session_id` | 原始问题与会话标识（仅分组，不影响判定） |
| 版本 | `config_version`、`index_version` | 这次用的是哪套参数与哪个索引 |
| 检索 | `candidates` | 候选的 chunk / 文档 / 页码 + 向量、词法、RRF、精排分数 |
| 判定 | `gate` | 三态判决、置信度、required / covered / missing、conflict、degraded |
| 上下文 | `context` | 实际送进模型的证据、排名、父块 |
| 输出 | `answer`、`citations`、`support` | 答案、带页码的引用、逐句引用支持 |
| 成本 | `latency_ms`、`cost_cny` | 分阶段耗时（embed / search / rerank / gate / generate / support）与单次成本 |

## 2. 读取方式

```bash
# HTTP
curl http://127.0.0.1:8081/v1/traces/<request_id>

# CLI
tracerag trace get <request_id>
```

演示站里每个回答都带 `request_id`，把 `?request_id=...` 加到地址上即可分享回放（回放不再调用模型）。

## 3. 能用来做什么

| 用途 | 怎么用 |
|---|---|
| 排障 | 看候选里有没有正确证据、有没有被精排丢掉、闸门为什么拒 |
| 归因 | 规则归因直接消费 trace；提供 gold 后可定位到检索/排序层 |
| shadow 回放 | 用历史候选重放新的融合/排序策略，不改线上流量 |
| 评测取数 | 从 trace 采样，转成评测集或人工复核队列 |
| 成本核算 | 按 `cost_cny` 聚合到天/账号/配置版本 |

## 4. 边界与隐私

- **没有内置 TTL**：`request_traces` 默认永久保留，生产需要自己加清理策略；
- **存 query 原文**：涉及敏感语料时要评估留存与访问权限；
- **不是审计日志**：只记录问答链路，不记录谁调用了哪个接口（认证在 auth 服务）；
- **回放不等于重跑**：trace 里的候选和上下文是当时的快照，索引变化后不能用来复现“当时为什么这么答”。

## 相关文档

- [answerability.md](answerability.md)：`gate` 字段的语义；
- [evaluation.md](evaluation.md)：trace 如何用于 shadow / 探针；
- [architecture.md](architecture.md)：服务边界与数据模型。
