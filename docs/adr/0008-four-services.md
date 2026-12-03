# ADR-0008: 4 服务拆分（Go Gateway + Query / Ingest / Eval）

- 状态：已采纳
- 日期：2026-11-25

## 背景

单进程 CLI 把入库、检索、生成耦合在一起：一次大批量解析会拖慢在线请求，评测任务也会争抢内存；同时缺少统一的鉴权、限流与 request_id。

## 决策

| 服务 | 职责 | 写库 |
|---|---|---|
| Gateway（Go） | 鉴权、限流、`request_id`、SSE 透传、路由 | 不写库 |
| Query（Python） | 召回、精排、闸门、生成、引用校验 | `request_traces`、`feedback_events` |
| Ingest（Python） | 解析、切分、向量化、落库 | 语料表、`job_runs`、`index_versions` |
| Eval / Autopilot（Python） | 抽样、judge、归因、实验、控制器 | 评测、实验、配置表 |

- Query 内部不拆检索与生成：共享请求上下文和延迟预算，低 QPS 下拆开无收益；
- Ingest 与 Eval 必须独立：一个吃内存、一个离线批处理，故障不能影响在线；
- 单机 Docker Compose 部署，不上 K8s；
- 写归属通过数据库用户权限约束，禁止跨服务写表。

## 后果

- 正面：故障隔离、可独立发布、资源限额清晰（`mem_limit`）。
- 负面：跨服务调试成本上升；共享代码需要 monorepo（同一 `src/tracerag` 包，不同 entrypoint）。
- 约束：Gateway 不碰数据库，避免把业务逻辑漏进网关。

## 备选方案

- 单体 + worker：M0 阶段用过，无法隔离解析内存峰值；
- 6+ 微服务：2 核机器上运维成本超过收益。
