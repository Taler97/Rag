# ADR-0009: 延后消息队列，保留 JobQueue 端口

- 状态：已采纳
- 日期：2026-11-25

## 背景

当前任务量是每天几十到几百个入库 / 评测任务，单机 2 核，worker 并发固定 1。引入 RabbitMQ / Kafka 需要额外的部署、监控与运维知识，但并不能提升当前吞吐。

## 决策

- v1 用 PostgreSQL `job_runs` 表 + `SELECT ... FOR UPDATE SKIP LOCKED` 做任务分发；
- 业务代码只依赖 `JobQueue` 端口（`enqueue` / `claim` / `ack` / `fail`）；
- 定时任务用 APScheduler 触发后写 `job_runs`，不自研 cron；
- 满足以下任一条件时，替换 `JobQueue` 适配器为 RabbitMQ：任务量 > 500/天、需要多消费者并行、需要跨机分发。

## 后果

- 正面：零新组件；任务状态与业务数据同库，排查简单；队列实现可替换。
- 负面：PG 承担队列职责，锁竞争与表膨胀需要监控；不适合高吞吐。
- 约束：消费必须幂等；失败按指数退避写 `run_after`；超过 `max_attempts` 置 `dead` 并保留错误。

## 备选方案

- Celery + Redis：多两个组件，当前任务量不需要；
- 直接 RabbitMQ：运维成本与收益不匹配。
