# 状态与 Roadmap

## 里程碑

| 里程碑 | 内容 | 状态 |
|---|---|---|
| M0 | 配置、迁移、trace、任务队列 | 完成 |
| M1 | 检索、生成、反馈、评测 | 完成 |
| M2 | shadow、canary、护栏、自动回滚、参数注册表 | 完成 |
| M3 | 闸门/上下文控制器、探针、蓝绿重建 | 代码完成；24h 长跑待观察 |
| M4 | 生产化：认证中心、监控、告警、真实流量验收 | 进行中；认证中心已实现 |

当前部署：

- Eval API + Worker 已 24/7 容器化（`restart unless-stopped` + healthcheck）；
- 部署后 5 分钟 soak：116/116 请求 200，health p95 88.74ms，dashboard p95 157.04ms；
- 24 小时长跑和外部告警尚未完成。

## 已完成的质量演练

| 演练 | 结果 |
|---|---|
| legacy 蓝绿 | 33 文档 / 1001 chunk；hit@1 0.6333；promote=true |
| RGB 蓝绿 | 100 文档 / 1366 chunk；hit@1 0.4333；promote=true |
| 语料 ×3 | 识别退化；hit@5 0.6333；未 promote |
| RRF shadow | 300 trace：hit@1 0.670 → 0.683 |
| 部署 soak | 116/116 200，0 错误 |

## 限制

- benchmark 是机器 query，不代表生产分布；
- 本地 reranker 与云端仍有差距；
- Ingest HTTP 上传仍是骨架，生产导入优先 CLI；
- 不做多租户、SSO、审计合规；
- 不做 GraphRAG / RAPTOR / 多轮 agentic 检索；
- 不做低流量 bandit；
- 不做 6+ 服务，不上 K8s；
- v1 不引入 RabbitMQ / Kafka / Redis。

## FAQ

### 面板返回 503

检查数据库 DSN、`tracerag migrate` 是否执行、`request_traces` 是否有 `arm` 列（迁移 0005）。

### 查询时报模型连接失败

确认 `http://127.0.0.1:8770` 的 embedding / rerank 服务已启动；或把 `models.*.provider` 改为云端并配置 key。

### Docker 里访问不到宿主机模型

Linux 增加 `extra_hosts: ["host.docker.internal:host-gateway"]`；生产环境改为独立模型网关。

### 为什么测试有 skipped

没有设置 `TRACERAG_TEST_DSN` 时，需要 PostgreSQL 的集成测试会跳过；设置后应全部通过。

### 支持多少文档 / 多少 QPS

当前验证规模是 100 文档 / 1366 chunk，适合低到中等 QPS。更大规模需要先做容量测试和蓝绿演练。

## 相关文档

- [evaluation.md](evaluation.md)；
- [operations.md](operations.md)；
- [development-guide.md](development-guide.md)。
