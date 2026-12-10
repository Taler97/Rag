# 快速开始

本文从零启动一套可查询、可看面板的 RAG。

## 1. 前置条件

| 依赖 | 版本 | 说明 |
|---|---|---|
| Python | 3.12+ | Query / Ingest / Eval / CLI |
| PostgreSQL | 16 + pgvector | 默认 `127.0.0.1:15432` |
| Docker | 推荐 | 一条命令起全栈；也可只起数据库 |
| 模型服务 | OpenAI 兼容 | embedding / rerank，默认 `127.0.0.1:8770` |
| LLM API | DeepSeek / DashScope | 生成答案 |

如果只想先跑检索，可以不配 LLM key；Query 的生成阶段需要它。

完全不想配模型：用 `docker-compose.demo.yml` 覆盖层（hash embedding + echo 生成器）。

## 0. 一条命令初始化（推荐）

```bash
tracerag init
```

向导会问 8 个问题（部署形态、供应商、key、模型、维度、时区、语料目录），然后：

1. 生成 `.env`（密钥，权限 600）、`config.yaml`；
2. 执行迁移；
3. **探测 embedding 端点**并校验真实返回维度；
4. 维度与数据库列不一致时提示，确认后才改列（会清空旧向量）。

事后随时可自检：

```bash
tracerag config check          # 有 ❌ 时退出码 1；--skip-models 跳过模型探测
```

## 2. 方式一：本地开发

```bash
git clone https://github.com/Taler97/traceRag.git
cd traceRag
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev,ingest]"
tracerag init                # 或手工：python scripts/gen_env.py && cp config.example.yaml config.yaml
```

> `[ingest]` 装的是 PDF 解析（pdfplumber）。只处理 `.txt` / `.md` 时可以不装。

只启动数据库：

```bash
docker compose up -d rag-postgres
tracerag migrate
```

> **embedding 不是 1024 维？** 数据库列默认是 `vector(1024)`。用 768 / 1536 等模型时，**入库前**先跑一次
> `tracerag db set-embedding-dim --dim <N>`（会重建 HNSW 索引；表里已有向量时需要加 `--drop-embeddings`）。
> 维度与配置不一致时，query / ingest 会直接报错并给出这条命令，不会静默写错库。

确认模型服务可用：

```bash
curl http://127.0.0.1:8770/health
```

导入文档（目录递归，`.pdf` / `.docx` / `.md` / `.txt`）：

```bash
tracerag ingest ./docs --dry-run     # 先看会处理哪些文件、多少块
tracerag ingest ./docs --activate
```

已经有解析产物 IR 时，仍可用 `tracerag ingest-ir --ir <ir.json> --activate`。

解析器可以选：

| 参数 | 行为 |
|---|---|
| `--parser auto`（默认） | `.pdf` → pdfplumber，`.docx` → python-docx，`.md`/`.txt` → 纯文本解析器 |
| `--parser docx` | 强制 Word 解析：按标题样式还原层级，表格保留为二维行列；不需要版面推断 |
| `--parser pdf` | 强制 pdfplumber：只读文本层，快，适合制度/报告；双栏会自动按栏切分 |
| `--parser docling` | 版面/表格模型（`pip install "tracerag[docling]"`，带 torch）。已在 docling 2.157.0 + 真实论文上验证：能出结构化表格，但 CPU 约 10 秒/页，首次还要下载模型 |
| `--ocr` | 对没有文本层的页面（扫描件）OCR，默认关闭；本地 RapidOCR，**约 30 秒/页**（CPU），是一次性入库成本 |
| `--require tables` | 明确要求能力；当前实现不支持时**直接报错**，不会静默给你一堆正文行 |

能力名：`text_layer` / `columns` / `tables` / `ocr`。不加 `--ocr` 时，扫描件会明确报
`empty_text_layer` 并在错误里给出该敲的命令。

> 云 OCR 只留了端口（`--ocr-provider cloud` 会明确报"尚未实现"）：接入前要先决定厂商、
> 密钥管理，以及是否接受扫描件正文离开本机。本地引擎零边际成本、数据不出域。

启动 Query API：

```bash
python -m uvicorn tracerag.api.app:app --host 127.0.0.1 --port 8081
```

第一次提问：

```bash
curl -X POST http://127.0.0.1:8081/v1/query \
  -H "Content-Type: application/json" \
  -d '{"query":"这份制度适用于哪些人？"}'
```

启动质量面板：

```bash
python -m uvicorn tracerag.eval.api:app --host 127.0.0.1 --port 8083
```

打开 `http://127.0.0.1:8083/v1/dashboard`。

## 3. 方式二：Docker Compose（推荐）

```bash
git clone https://github.com/Taler97/traceRag.git
cd traceRag
python scripts/gen_env.py          # 从 .env.example 生成 .env，填入随机密钥
docker compose up -d --build
```

`gen_env.py` 填的是三个**必需**变量：`GATEWAY_API_KEY`、`POSTGRES_PASSWORD`、`AUTH_JWT_SECRET`。
compose 对它们使用 `${VAR:?}` 语法，缺失时在 `docker compose config` 阶段就失败，不会静默用 dev 默认值。

入口：`http://127.0.0.1:8080`（只有网关发布端口）。

```bash
curl http://127.0.0.1:8080/health
KEY=$(grep ^GATEWAY_API_KEY .env | cut -d= -f2)
curl -X POST http://127.0.0.1:8080/v1/query \
  -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"query":"这份制度适用于哪些人？"}'
```

导入文档（端到端：解析 → 切块 → 向量 → 探针 → 激活）：

```bash
docker compose run --rm -v "$PWD/docs:/data:ro" ingest tracerag ingest /data --activate
```

### 3.1 服务与端口

| 服务 | 是否发布端口 | 说明 |
|---|---|---|
| gateway | `127.0.0.1:8080` | 唯一入口：鉴权、限流、路由、request_id |
| query / ingest / eval / auth | 否 | 只能经网关访问，避免绕过鉴权 |
| rag-postgres | `127.0.0.1:15432` | 仅供宿主机上的 CLI 使用 |
| migrate | 否 | 一次性任务；不成功则其余服务不启动 |
| caddy | 仅 `--profile tls` | 需要 HTTPS 时启用 |

### 3.2 完全离线

没有云 key、也没有本地模型服务时，用覆盖层跑通链路（hash embedding + echo 生成器）：

```bash
docker compose -f docker-compose.yml -f docker-compose.demo.yml up -d --build
```

它只证明管道通，**不评估答案质量**。

### 3.3 注意

- `ingest` / `query` 通过 `host.docker.internal:8770` 访问宿主机模型服务，compose 已加 `extra_hosts`（Linux 也适用）；
- 面板目前没有对外端口：需要时执行 `docker compose exec eval curl -s localhost:8083/v1/dashboard | head`；
- `caddy` 默认不启动（在 `tls` profile 里），需要域名与证书时用 `docker compose --profile tls up -d`；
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
