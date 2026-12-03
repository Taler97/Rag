# 快速开始

本文从零启动一套可查询、可看面板的 RAG。

## 1. 前置条件

| 依赖 | 版本 | 说明 |
|---|---|---|
| Python | 3.12+ | Query / Ingest / Eval / CLI |
| PostgreSQL | 16 + pgvector | 默认 `127.0.0.1:15432` |
| Docker | 可选 | 启动数据库或整套服务 |
| 模型服务 | OpenAI 兼容 | embedding / rerank，默认 `127.0.0.1:8770` |
| LLM API | DeepSeek / DashScope | 生成答案 |

如果只想先跑检索，可以不配 LLM key；Query 的生成阶段需要它。

## 2. 方式一：本地开发

```bash
git clone https://github.com/Taler97/Rag.git
cd Rag
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
cp .env.example .env
cp config.example.yaml config.yaml
```

只启动数据库：

```bash
docker compose up -d rag-postgres
python -m rag.cli migrate
```

确认模型服务可用：

```bash
curl http://127.0.0.1:8770/health
```

导入一份 IR（解析产物）：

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

## 3. 方式二：Docker Compose

```bash
git clone https://github.com/Taler97/Rag.git
cd Rag
cp .env.example .env
# 编辑 .env：DASHSCOPE_API_KEY、GATEWAY_API_KEY
docker compose up -d --build
```

入口：`http://127.0.0.1:8080/health`。

注意：

- `ingest` 通过 `host.docker.internal:8770` 访问宿主机模型服务；Linux 需要在 compose 中加 `extra_hosts: ["host.docker.internal:host-gateway"]`；
- Compose 默认只暴露 Gateway 的 `8080`；面板需要在 `eval` 服务加 `ports: ["127.0.0.1:8083:8083"]`；
- `caddy` 会占用 80/443，已有 Web 服务时先改端口或删掉该服务；
- 生产环境把模型服务换成独立网关。

## 4. 配置

常用变量见 [configuration.md](configuration.md)。最小配置：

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
```

完整字段见仓库根目录 `config.example.yaml`。

## 5. 验证

```bash
curl http://127.0.0.1:8081/health
curl http://127.0.0.1:8083/v1/dashboard/data
```

预期：`/health` 返回 200；面板数据包含 trace、gate、实验与探针。

## 6. 常见启动问题

| 现象 | 处理 |
|---|---|
| `pgvector` 不存在 | 使用 `pgvector/pgvector:pg16` 镜像，或安装扩展后 `CREATE EXTENSION vector` |
| 迁移失败 | 检查 DSN、数据库权限、`migrations/` 路径 |
| 查询报模型连接失败 | 确认 8770 服务已启动，或切换云端 provider |
| 面板 503 | 检查 DB、迁移 0005、`request_traces.arm` 列 |

更多排障见 [operations.md](operations.md) 和 [runbook.md](runbook.md)。
