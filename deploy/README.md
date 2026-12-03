# Eval 24/7 部署

本目录只覆盖 Eval API + Eval Worker（`8083`）。Query/Ingest 的模型服务仍在开发机 GPU 上，不在这里。

## 1. 构建镜像

在仓库根目录：

```bash
docker build --network=host -f deploy/Dockerfile.eval -t tracerag-eval:local .
```

## 2. 准备 DB 环境

`/opt/tracerag-eval/.env`，权限 `600`：

```text
TRACERAG_DATABASE__DSN=postgresql://rag_app:<password>@<postgres-host>:5432/rag
```

容器与 `rag-postgres` 同在默认 bridge 时，用容器 IP（例如 `172.17.0.2:5432`），不要用宿主 `127.0.0.1:15432`。

角色只需：

```sql
GRANT CONNECT ON DATABASE rag TO rag_app;
GRANT USAGE ON SCHEMA rag TO rag_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA rag TO rag_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA rag TO rag_app;
```

## 3. 启动

```bash
bash deploy/run-eval.sh
```

包含：

- `--restart unless-stopped`
- `127.0.0.1:8083`
- `mem_limit=640m`
- healthcheck `/health`

## 4. 验证

```bash
curl -s http://127.0.0.1:8083/health
curl -s http://127.0.0.1:8083/v1/dashboard | head
docker logs --tail 50 tracerag-eval
docker inspect --format '{{.State.Health.Status}}' tracerag-eval
```

## 5. 升级 / 回滚

```bash
# 升级
docker build --network=host -f deploy/Dockerfile.eval -t tracerag-eval:local .
bash deploy/run-eval.sh

# 回滚镜像
docker run ... tracerag-eval:<old-tag>
```

数据库迁移：

```bash
docker exec tracerag-eval tracerag migrate --dir /app/migrations
```

注意：`rag_app` 没有 DDL 权限；迁移要用 `rag` 超级用户或在发布前执行。

## 6. 当前部署

A 服务器：

```text
container: tracerag-eval
port:      127.0.0.1:8083
image:     tracerag-eval:local
health:    healthy
restart:   unless-stopped
```

部署后 5 分钟 soak：116/116 请求 200，0 错误，health p95 88.74ms，dashboard p95 157.04ms。

## 7. 验收边界

24/7 指的是容器 `restart unless-stopped` + 宿主 Docker 自启；真正的 24 小时可用性仍需外部监控/告警。
