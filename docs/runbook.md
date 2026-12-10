# 运行手册

> 面向"把仓库跑起来的人"。设计原因见 [development-guide.md](development-guide.md)，数据来源见 [data.md](data.md)。
> 命令以 Windows PowerShell 5 为例，Linux / macOS 把路径分隔符和激活命令换掉即可。

## 1. 环境

| 组件 | 版本 / 要求 | 说明 |
|---|---|---|
| Python | 3.12+ | 仅支持 3.12 及以上 |
| Go | 1.22+ | 只编译 `gateway/` |
| Docker | 任意近期版本 | 起 PostgreSQL；本机没有 Docker 时需自备 pgvector 实例 |
| PostgreSQL | 16 + `vector` 0.8.x | `docker compose` 里已带 `pgvector/pgvector:pg16` |
| GPU | 可选，8 GB 显存 | 跑本地模型服务；没有 GPU 时用云 API 或 CPU（很慢） |

依赖安装：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -U pip
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

`ingest` 与 `eval` 是可选依赖组，需要 Docling 或 IR 指标时再装：

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev,ingest,eval]"
```

## 2. 配置

```powershell
Copy-Item config.example.yaml config.yaml
Copy-Item .env.example .env
```

`config.yaml` 与 `.env` 都不入库。配置优先级：**显式入参 > 环境变量 > YAML > 默认值**；环境变量前缀 `TRACERAG_`，嵌套用 `__`，例如：

```powershell
$env:TRACERAG_RETRIEVAL__RECALL_K = "80"     # 覆盖 retrieval.recall_k
$env:TRACERAG_DATABASE__DSN = "postgresql://rag@127.0.0.1:15432/rag"
```

主要环境变量：

| 变量 | 作用 |
|---|---|
| `TRACERAG_CONFIG` | YAML 路径，默认 `config.yaml` |
| `TRACERAG_DATABASE__DSN` | 数据库连接串 |
| `DASHSCOPE_API_KEY` | 百炼 embedding / 生成 |
| `DEEPSEEK_API_KEY` | DeepSeek 生成 |
| `GATEWAY_API_KEY` | 网关鉴权 key |
| `GATEWAY_ADDR` / `QUERY_URL` / `INGEST_URL` | 网关监听与上游地址 |

检查生效配置：

```powershell
.\.venv\Scripts\python.exe -m tracerag.cli config show
```

## 3. 数据库

```powershell
docker compose up -d rag-postgres
.\.venv\Scripts\python.exe -m tracerag.cli migrate
```

- 默认端口 `127.0.0.1:15432`，库名 `rag`，用户 `rag`。
- `migrate` 按文件名顺序执行 `migrations/*.sql`，用 `rag.schema_migrations` 记录版本，**可重复执行**。
- 只做演练不落库：`tracerag migrate --dry-run`。
- 如果已有同名容器 `rag-postgres`，不要重复 `up`，直接连现有实例。
- **换 embedding 维度**（768/1536…）时，入库前执行一次：

  ```powershell
  .\.venv\Scripts\python.exe -m tracerag.cli db set-embedding-dim --dim 1536 --drop-embeddings
  ```

  它会删掉依赖 embedding 列的索引、清空旧向量、改列类型、重建 HNSW（`chunks`/`documents` 不动），
  之后必须重新 `ingest --activate`。`--dry-run` 只看计划；`--dim` 必须与 `models.embedding.dim` 一致。

测试需要独立可写库（测试会自己跑迁移并写数据，**不要指向主库**）：

```powershell
docker exec rag-postgres createdb -U rag rag_test
$env:TRACERAG_TEST_DSN = "postgresql://rag@127.0.0.1:15432/rag_test"
.\.venv\Scripts\python.exe -m pytest
```

## 4. 模型服务

本仓库的 Python 侧通过 HTTP 调用模型，**不直接加载权重**。默认配置指向 `127.0.0.1:8770`，但 `:8770` 的服务不在本仓库。

| 端口 | 服务 | 模型 | 是否在仓库 |
|---|---|---|---|
| 8770 | model-svc（旧项目） | Qwen3-Embedding-0.6B + bge-reranker-v2-m3 | 否 |
| 8771 | `services/model-svc-bge` | BGE-M3 embedding | 是 |
| 8772 | `services/model-svc-qwen3-rerank` | Qwen3-Reranker-0.6B | 是 |
| 8773 | `services/model-svc-nli` | Erlangshen-Roberta-330M-NLI | 是 |

权重路径通过环境变量覆盖（默认值写的是作者本机路径）：

```powershell
$env:BGE_M3_PATH = "D:\models\bge-m3"
$env:QWEN3_RERANK_PATH = "D:\models\Qwen3-Reranker-0.6B"
$env:NLI_MODEL_PATH = "D:\models\Erlangshen-Roberta-330M-NLI"
```

### 路径 A：复现默认配置

启动旧项目的 `model-svc`（提供 `/embed` 与 `/rerank`）到 `:8770`，然后保持 `config.yaml` 不变。

### 路径 B：只用本仓库自带服务

```powershell
# 三个进程各开一个终端
.\.venv\Scripts\python.exe services\model-svc-bge\app.py           # :8771
.\.venv\Scripts\python.exe services\model-svc-qwen3-rerank\app.py  # :8772
.\.venv\Scripts\python.exe services\model-svc-nli\app.py           # :8773
```

并把 embedding / rerank 指到新端口：

```powershell
$env:TRACERAG_MODELS__EMBEDDING__BASE_URL = "http://127.0.0.1:8771"
$env:TRACERAG_MODELS__EMBEDDING__MODEL = "bge-m3"
$env:TRACERAG_MODELS__RERANK__BASE_URL = "http://127.0.0.1:8772"
$env:TRACERAG_MODELS__RERANK__MODEL = "Qwen3-Reranker-0.6B"
```

须知：

- 换 embedding 模型会改变 `spec_id`，必须**重新入库**并 `tracerag activate-spec --spec-id <new>`。
- 三个服务都要 `torch` + `transformers`；仓库暂未锁定版本，用现成环境启动即可。
- 8 GB 显存同时加载三个模型可能不足，按需只起当前要用的那个。

健康检查：`curl.exe http://127.0.0.1:8771/health`、`/health` on 8772 / 8773。

### NLI 在线 claim 支持（可选）

NLI 默认只用于离线实验，`nli.online: false`。需要在线逐句支持时显式开启：

```powershell
$env:TRACERAG_NLI__ONLINE = "true"
$env:TRACERAG_NLI__SUPPORT_THRESHOLD = "0.5"
```

开启后 Query 会在生成后多一次本地 NLI 调用，并把 `support` 写入响应和 trace；NLI 服务不可用时 fail-open，不阻断回答。离线批量评测用 `tracerag eval-rgb --nli-support`。

### 路径 C：本地 LLM（可选）

生成层支持任何 OpenAI 兼容的本地端点（vLLM / Ollama / llama.cpp server）：

```powershell
$env:TRACERAG_MODELS__LLM__PROVIDER = "local"
$env:TRACERAG_MODELS__LLM__BASE_URL = "http://127.0.0.1:8001/v1"
$env:TRACERAG_MODELS__LLM__MODEL = "<本地模型名>"
```

本地 LLM 不需要 API key；质量与 p95 必须在目标硬件上实测，不能默认认为与云端等价。

### 云端 rerank 校准（仅基线，不是默认部署）

```powershell
$env:DASHSCOPE_API_KEY = "<key>"
$env:TRACERAG_MODELS__RERANK__PROVIDER = "bailian"
$env:TRACERAG_MODELS__RERANK__MODEL = "qwen3-rerank"
```

这组配置只用于复现旧项目 0.767 基线；长期部署目标见 ADR-0010，默认仍是本地 `bge-reranker-v2-m3`。

## 5. 冒烟与测试

```powershell
.\.venv\Scripts\python.exe -m pytest
```

- 没有 `TRACERAG_TEST_DSN`：**99 passed / 5 skipped**；有 DB：**104 passed**。
- 有 `TRACERAG_TEST_DSN`：集成测试会自己跑迁移，使用 `HashEmbedder`，**不需要模型服务**。

静态检查：

```powershell
.\.venv\Scripts\python.exe -m ruff check src tests
.\.venv\Scripts\python.exe -m mypy
```

## 6. 启动服务

| 服务 | 命令 | 端口 |
|---|---|---|
| Query API | `python -m uvicorn tracerag.api.app:app --port 8081` | 8081 |
| Ingest API | `python -m uvicorn tracerag.ingestion.api:app --port 8082` | 8082（上传仍为 501） |
| Eval API | `python -m uvicorn tracerag.eval.api:app --port 8083` | 8083 |
| Gateway | `cd gateway; $env:GATEWAY_ADDR=":8080"; go run ./cmd/gateway` | 8080 |
| 全部容器 | `docker compose up -d --build` | 8080 / 8081 / 8082 / 8083 |

Query API 端点：`POST /v1/query`、`POST /v1/feedback`、`GET /v1/traces/{request_id}`、`GET /health`。
Eval API 面板：`GET /v1/dashboard`（HTML，按 `dashboard.refresh_seconds` 自动刷新）、`GET /v1/dashboard/data`（JSON）。

生产 Eval（API + Worker，24/7 容器）：

```bash
bash deploy/run-eval.sh
```

DSN 放 `/opt/tracerag-eval/.env`，容器与 `rag-postgres` 同 bridge 时用容器 IP；详见 [deploy/README.md](../deploy/README.md)。

Compose 里 Ingest 的 embedding 指向 `http://host.docker.internal:8770`，容器内访问宿主机服务需要这个地址；Linux 下要自行配置等效网关地址。

## 7. 入库与评测

```powershell
# 单份 IR
.\.venv\Scripts\python.exe -m tracerag.cli ingest-ir --ir path\to\ir.json --activate

# 旧项目批量 IR
.\.venv\Scripts\python.exe -m tracerag.cli ingest-legacy --runs runs.jsonl --storage D:\legacy\storage --activate

# RGB 基准
.\.venv\Scripts\python.exe -m tracerag.cli ingest-rgb --path rgb_zh_fact.jsonl --limit 100 --activate

# 评测
.\.venv\Scripts\python.exe -m tracerag.cli eval-l1 --queries queries.jsonl
.\.venv\Scripts\python.exe -m tracerag.cli eval-rgb --path rgb_zh_fact.jsonl --limit 100 --llm-judge
.\.venv\Scripts\python.exe -m tracerag.cli oracle-rgb --rgb rgb_zh_fact.jsonl
.\.venv\Scripts\python.exe -m tracerag.cli eval-consistency --rgb rgb_zh_fact.jsonl
.\.venv\Scripts\python.exe -m tracerag.cli eval-nli --rgb rgb_zh_fact.jsonl
```

语料增长与闭环：

```powershell
# 固定探针 baseline
tracerag probe --queries bench/datasets/probes_30.jsonl --out bench/reports/probe_baseline_30.json

# 入库后自动探针，退化则删除本次新增 doc 并恢复 active spec
tracerag ingest-legacy --runs runs.jsonl --storage D:\legacy\storage --activate `
  --probe-queries bench/datasets/probes_30.jsonl `
  --probe-baseline bench/reports/probe_baseline_30.json `
  --block-on-degraded

# canary / 配置 / 控制器
tracerag params seed
tracerag config create
tracerag canary start --param retrieval.recall_k --from-value 50 --to-value 60
tracerag autopilot propose
tracerag autopilot escalate
tracerag rebuild --target-dsn <green_dsn> --runs runs.jsonl --storage D:\legacy\storage --probe-queries bench/datasets/probes_30.jsonl --probe-baseline bench/reports/probe_baseline_30.json
tracerag dashboard --out bench/reports/dashboard.html
```

报告默认写入 `bench/reports/`，作为评测证据随 PR 提交。数据格式见 [data.md](data.md)。

## 8. 常见报错

| 现象 | 原因 | 处理 |
|---|---|---|
| `本地模型服务不可达；请先启动 services/model-svc` | `:8770` 未启动 | 按第 4 节启动，或改 `base_url` |
| `psycopg.OperationalError` | PostgreSQL 未启动 / 端口不对 | `docker compose up -d rag-postgres`；核对 `TRACERAG_DATABASE__DSN` |
| `pytest` 有 4 个 skipped | 未设置 `TRACERAG_TEST_DSN` | 正常现象；需要时按第 3 节建测试库 |
| `relation "rag.xxx" does not exist` | 未执行迁移 | `tracerag migrate` |
| `rag: command not found` | 未安装可编辑包 | `pip install -e .` 或改用 `tracerag` |
| 显存不足 `/507` | 多个模型同时加载 | 只起一个服务，或换 CPU（慢一个数量级） |
| 生成报 401 / 余额不足 | 未配置 API Key | 在 `.env` 填 `DEEPSEEK_API_KEY` / `DASHSCOPE_API_KEY` |
| 入库后检索为空 | 向量空间未激活 | `tracerag activate-spec --spec-id <spec_id>`，或用 `--activate` 入库 |
| Docker 里连不到宿主机模型 | `127.0.0.1` 在容器内指向容器自己 | 用 `host.docker.internal` 或宿主机内网 IP |

## 9. 红线

- 只操作本项目自己的 PostgreSQL 实例；不要连接、修改、停止其他业务容器。
- 密钥只放 `.env` 或环境变量，不写进 `config.yaml`，不提交仓库，不打印到日志。
- 任何冷参数变更（chunk / embedding / parser / 索引类型）都要走独立实验库并重跑评测，不在主库上直接改。
