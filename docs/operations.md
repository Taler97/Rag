# 运维

## 本地/单机

```bash
docker compose up -d --build
docker compose ps
docker compose logs -f query eval
```

入口：`127.0.0.1:8080`。

## Eval API + Worker 24/7

Eval 服务单独部署，提供面板和定时任务：

```bash
bash deploy/run-eval.sh
```

脚本包含：

- `--restart unless-stopped`；
- `127.0.0.1:8083`；
- `mem_limit=640m`；
- healthcheck `/health`。

验证：

```bash
curl http://127.0.0.1:8083/health
curl http://127.0.0.1:8083/v1/dashboard/data
docker inspect --format '{{.State.Health.Status}}' tracerag-eval
```

细节见 [deploy/README.md](../deploy/README.md)。

## 日志与指标

- 容器日志：`docker logs --tail 200 tracerag-eval`；
- trace：`GET /v1/traces/{request_id}`；
- 成本 / p95 / answer rate：trace + 面板；
- 护栏越界：`experiments.decision=rolled_back`；
- 调度：APScheduler，canary 5 分钟、shadow/controller 6 小时。

## 升级

```bash
git pull
docker compose up -d --build
```

Eval 容器：

```bash
docker build --network=host -f deploy/Dockerfile.eval -t tracerag-eval:local .
bash deploy/run-eval.sh
```

数据库迁移：

```bash
tracerag migrate
```

容器内迁移：

```bash
docker exec tracerag-eval tracerag migrate --dir /app/migrations
```

生产库的 DDL 用有权限的 `rag` 角色执行；应用角色只保留读写权限。

## 回滚

- 代码：回滚镜像 tag 或 `git revert`；
- 配置：`tracerag config activate --version <old>`；
- 数据：蓝绿库保留旧版本，切回 `TRACERAG_DATABASE__DSN`；
- canary：护栏越界自动回 control。

## 安全

- 面板与数据库只绑定内网/本机；
- 不在日志、trace、报告中写密钥或完整 DSN；
- Gateway 必须设置 `GATEWAY_API_KEY`；
- 详见 [SECURITY.md](../SECURITY.md)。

## 排障

| 现象 | 检查 |
|---|---|
| 面板 503 | DSN、迁移、`request_traces.arm` |
| 查询模型失败 | 8770 服务、provider、key |
| 任务不执行 | worker 日志、advisory lock、canary disabled |
| 迁移无权限 | 用 `rag` 角色执行 DDL |
| Docker 访问宿主机模型失败 | `host-gateway` / 独立模型网关 |

更完整的命令见 [runbook.md](runbook.md)。
