# 首次可用路径补齐计划（提案）

- **状态**：提案，**未批准**。本文只描述计划与验收，不含任何代码、配置或部署改动。
- **基线**：`pyproject.toml` 版本 `0.1.0`；仓库无 git tag；PyPI 无 `tracerag`（`pypi.org/pypi/tracerag/json` → 404）；`docker-compose.yml` 当前**无法通过解析**。
- **证据分级**：文件内容、PyPI 404、`git tag`、CI 配置均为本机实测。**"compose 解析失败"未在本机执行**（该环境无 docker），依据是 YAML 规范禁止同一 mapping 的重复 key、而 compose v2 用 yaml.v3 解析。P0 的第一条动作就是在 CI 上用 `docker compose config -q` 证实或推翻它。
- **依据**：2026-12-09 对 `docker-compose.yml`、`gateway/`、`src/tracerag/{cli,ingestion,answer,providers}`、`migrations/`、`docs/`、`.github/workflows/` 的只读核查。
- **规则**：按 [AGENTS.md](../AGENTS.md) 第 0 条，**每个阶段开工前需单独批准**；对本文某一段的批准不覆盖后续阶段。

## 实施状态（随 PR 更新）

| 阶段 | 状态 | 说明 |
|---|---|---|
| P0 让 compose 起得来 | **完成** | 四个 bug 全部修复；补齐 healthcheck、一次性 `migrate`、密钥强制化、storage 对称；CI 新增门禁 G1 |
| 门禁 G1 | **完成** | `docker compose config -q` + 启动 + 全服务健康 + 无 key 必 401 |
| 门禁 G2 | **完成** | 用 demo 覆盖层导入 `docs/` 后断言 `/v1/query` 返回 200、引用非空、判决非 `none`。实测：41 份文档入库，8 条引用，`citation_check.ok=true` |
| P0.5 发布 | **部分** | pyproject 元数据、`--version`、`release.yml`、CHANGELOG 就绪；**未打 tag、未发 PyPI**（需在 PyPI 配置 trusted publisher） |
| P1 ingest 端到端 | **完成（docling 为实验性）** | `Parser` 端口 + pdfplumber 实现 + `tracerag ingest`（递归、dry-run、幂等、批量容错）；双栏切分、页眉页脚降级、真实 PDF 校验通过；docling 适配器已接线但**未在真实 docling 输出上验证**；OCR 未做 |
| P2 主路径走网关 | **完成** | 快速开始改走网关；后端端口全部收回；网关支持 `X-API-Key` 与 Bearer JWT |
| P2 网关限流 | **完成** | 令牌桶 + `429`/`Retry-After`，鉴权先于限流 |
| P2 离线 profile | **完成** | `docker-compose.demo.yml`（hash embedding + echo 生成器） |
| P2 OpenAI 兼容 | **未做** | 按 D3 决定放 `examples/` 薄适配 |
| 迁移器加固 | **完成** | 会话级 advisory lock 串行化并发迁移；记录每个已应用文件的 sha256，历史文件被改直接报错（见 `store/migrate.py`） |
| P3 用下去 | **未开始** | 逐项提案 |

---

## 0. 问题定义

系统在"仓库内自洽"的部分（trace、闸门、蓝绿、评测、归因，只依赖 PostgreSQL）做得深；在"需要仓库外之物"的三个边界上全断：

| 边界 | 需要仓库外的东西 | 现状 |
|---|---|---|
| 数据入口 | 一个 PDF 解析器 | 仓库内**零 PDF 解析代码**，docling 只是未接线的可选依赖 |
| 启动 | 两个模型服务 + 一个云 key | 模型服务在开发机 GPU 上，compose 未引用 |
| 接入 | 调用方自己写多轮与适配层 | 只有裸 `/v1/query`，无兼容层、无 SDK、无发布物 |

结论沿用前一轮判断：**当前产物是给同行看的架构文档，不是给用户用的软件**。本计划的目标不是加功能，而是把这条最短路径补成"任何一台干净机器都能走完"。

---

## 1. 完成定义（DoD）

一份"补齐完成"的判定，必须是外部可执行、不依赖作者机器：

1. 干净机器上 `git clone` + `cp .env.example .env` + 一行生成密钥的命令 + `docker compose up -d`，**15 分钟内** `/health` 全绿、`/v1/query` 返回带引用的答案；
2. `pip install tracerag` 可装，`tracerag --version` 可用，版本可锁；
3. `tracerag ingest ./some/pdfs/ --activate` 一条命令完成 PDF → IR → chunk → embed → 探针 → 激活；
4. 上述 1、3 由 **CI 在 GitHub runner 上自动跑通**（不是本地截图）；
5. 默认配置下，网关先生效再放流量：无 API key 不发包、缺密钥启动即失败；
6. 文档承诺的能力与代码一致（当前架构图写的"限流"并不存在）；
7. 所有改动满足 [CONTRIBUTING.md](../CONTRIBUTING.md) §5（影响检索/切分/embedding/闸门的改动附评测报告）。

---

## 2. 非目标

- 不上 K8s、不做多租户、SSO、在线 bandit（沿用 [ADR-0006](adr/0006-no-multi-tenancy.md) 与 README 限制）；
- 不把 Query 改成有状态多轮（单轮无状态是可回放性的前提，见 README "Query 服务是单轮无状态"）；
- 不把 `demo/`、`space/` 或 BFF 代码入库（AGENTS.md 第 1 条红线）；
- 不修改已合并的 `migrations/*.sql`（CONTRIBUTING §6：迁移只增不改）；
- 不为单一语料做语义特调（CONTRIBUTING §5.1 通用性红线）；
- 不重写 Gateway、不换数据库、不动 trace schema 语义。

---

## 3. 阶段计划

```mermaid
flowchart LR
    P0["P0 让 compose 真的能起<br/>1 人日"] --> G1["门禁 G1<br/>config · up · 401"]
    P05["P0.5 可安装 / 可锁版本<br/>0.5 人日"] -.可并行.-> P0
    P0 --> P1["P1 ingest 端到端<br/>6 人日"]
    P05 -.-> P1
    P1 --> P2["P2 接得上<br/>3 人日"]
    P0 --> P2
    P1 --> G2["门禁 G2<br/>ingest · query · 引用"]
    P2 --> G2
    P2 --> P3["P3 用下去<br/>6 人日，可分项"]
```

总工时约 **17 人日**，含缓冲按 **20 人日** 计。P0 与 P0.5 无依赖，可两人并行。

---

### P0 · 让 `docker compose up` 真的能起（1 人日）

#### 现状四个 bug（均为实测文件内容）

| # | 位置 | 现象 | 后果 |
|---|---|---|---|
| 1 | `docker-compose.yml:87-88` | `restart: unless-stopped` 同一 key 写两遍 | compose v2 用 yaml.v3 解析，`docker compose config` 即报 `mapping key "restart" already defined`。该文件从未被任何工具解析过 |
| 2 | `docker-compose.yml:70-79` | `rag-postgres` 只有 `POSTGRES_USER` / `POSTGRES_DB` | 缺 `POSTGRES_PASSWORD` 且未设 `POSTGRES_HOST_AUTH_METHOD`，pgvector 镜像 entrypoint 在空数据目录下拒绝初始化。对照 `ci.yml` 同一镜像写了 `POSTGRES_HOST_AUTH_METHOD: trust` |
| 3 | `getting-started.md:70-80` + compose | 没有任何 migrate 步骤 | `/health` 不查库 → 返回 200（假阳性），`/v1/query` 因表不存在 500 |
| 4 | `docker-compose.yml:20,44` | `query`/`eval` 被钉成 `TRACERAG_MODELS__LLM__PROVIDER: dashscope`，而代码默认是 `deepseek`（`core/config.py:63`） | 用户配了 DeepSeek 反被覆盖 → 生成器拿不到 key → 首个 `/v1/query` 直接 5xx。注意 `app.state.generator` 在**启动时**构建（`api/app.py:103`），所以 `/health` 仍然 200，故障只在业务请求上暴露——又一个假阳性 |

#### 任务

- [ ] **P0-1** 删除重复的 `restart` 键。
- [ ] **P0-2** `rag-postgres` 补 `POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:?}`，DSN 改为带密码形式（密钥用 `openssl rand -hex 16` 生成，避免 URL 编码问题）；加 `healthcheck`（`pg_isready -U rag`）。
- [ ] **P0-3** 新增一次性 `migrate` 服务（`restart: "no"`，跑 `tracerag migrate --dir /app/migrations`）；`query`/`ingest`/`eval` 改为 `depends_on: { rag-postgres: {condition: service_healthy}, migrate: {condition: service_completed_successfully} }`。
- [ ] **P0-4** 所有服务补 `healthcheck`；`gateway` 的 `depends_on` 改为 `service_healthy`。`gateway` 另加 DB 无关的存活检查即可（`GET /health`）。
- [ ] **P0-5** 密钥强制化：`GATEWAY_API_KEY: ${GATEWAY_API_KEY:?GATEWAY_API_KEY 未设置}`、`AUTH_JWT_SECRET: ${AUTH_JWT_SECRET:?}`；`.env.example` 去掉 `dev-key` / `dev-only-change-me-please` 可用默认值，改为空占位 + 注释指向生成命令。
- [ ] **P0-6** `ingest` 加 `extra_hosts: ["host.docker.internal:host-gateway"]`（修 Linux 下 `host.docker.internal` 不存在）。
- [ ] **P0-7** storage 读写对称：`query` 与 `ingest` 都挂同一个命名卷到 `/app/storage`（`query: ro`、`ingest: rw`），并显式设 `TRACERAG_STORAGE__ROOT=/app/storage`。当前 `ingest` 没挂载，`storage.root` 默认相对路径落在容器内，与 `query` 挂载的宿主目录不是同一个。
- [ ] **P0-8** `caddy`：`deploy/Caddyfile` 只有 `:80 { reverse_proxy gateway:8080 }`，没有 HTTPS 站点。二选一——补 `{$TRACERAG_DOMAIN}` + `tls` 的站点块，或把 `caddy` 移出默认 profile。不允许保留"起了个 80 端口"的误导状态。
- [ ] **P0-9** CI 新增 `compose` job 的**第一级**（G1）：`docker compose config -q` + `docker compose up -d --build` + 全部 `healthy` + `/health` 200 + 无 key 时 401。真实 `/v1/query` 断言归入 G2，需要 P2-3 的离线 profile，见第 4 节。

#### 验收

```bash
docker compose config -q                                  # 期望：无输出、退出码 0
cp .env.example .env && printf 'GATEWAY_API_KEY=%s\nPOSTGRES_PASSWORD=%s\n' "$(openssl rand -hex 16)" "$(openssl rand -hex 16)" >> .env
docker compose up -d --build
docker compose ps --format '{{.Service}} {{.State}} {{.Health}}'   # 期望：全部 running / healthy
curl -sf localhost:8080/health
curl -s -o /dev/null -w '%{http_code}\n' -X POST localhost:8080/v1/query \
  -H "X-API-Key: $GATEWAY_API_KEY" -H 'Content-Type: application/json' \
  -d '{"query":"这份制度适用于哪些人？"}'                  # 期望：200（不再是 500/502）
curl -s -o /dev/null -w '%{http_code}\n' -X POST localhost:8080/v1/query \
  -d '{"query":"x"}'                                      # 期望：401（无 key 必须被拒）
```

#### 风险与回滚

- 风险：`depends_on` 的健康检查条件会让启动顺序更严格，若有服务长期 unhealthy 会阻塞；`migrate` 失败会挡住全部服务（这是**期望行为**，优于静默空库）。
- 回滚：仅改 `docker-compose.yml` / `.env.example` / `deploy/Caddyfile` / CI，不涉及镜像与数据库；`git revert` 单次提交即可，零数据影响。
- 审批：部署配置变更按 CONTRIBUTING §8 **需双方同意**。

---

### P0.5 · 可安装 + 可锁版本（0.5 人日，可与 P0 并行）

- [ ] **P05-1** `pyproject.toml` 补 `readme`、`license = {text = "MIT"}`、`authors`、`[project.urls]`、`classifiers`（当前全缺，PyPI 页面会为空）。
- [ ] **P05-2** 新增 `tracerag --version`（读 `importlib.metadata.version`），当前只能 `--help`。
- [ ] **P05-3** 新增 `.github/workflows/release.yml`：`push tag v*` → `python -m build` → TestPyPI → PyPI，用 OIDC trusted publishing（不存 token secret）。
- [ ] **P05-4** 打 tag `v0.1.0`，补 `CHANGELOG.md`。
- [ ] **P05-5** 容器镜像打 tag：`ghcr.io/<owner>/tracerag-{gateway,query,ingest,eval}:0.1.0`，解决"用户锁不住版本"。
- [ ] **P05-6** 干净 venv 验证 extras：`pip install 'tracerag[ingest]'` 能装（docling 含 torch，体积需实测；若不可接受，见 P1 的"解析器拆包"决策）。

#### 验收

```bash
python -m venv /tmp/v && /tmp/v/bin/pip install tracerag
/tmp/v/bin/tracerag --version            # 期望：0.1.0
docker run --rm tracerag-query:0.1.0 python -c 'import tracerag; print(tracerag.__name__)'
```

#### 风险与回滚

- 风险：PyPI 包名已确认可用（404），但需占用一次不可撤销的发布；OIDC 需仓库配置 trusted publisher 权限。
- 回滚：`pip yank` + 撤回 tag；已发布版本无法真正删除，故先在 TestPyPI 全流程演练。

---

### P1 · `tracerag ingest ./pdfs/` 端到端（6 人日）

这是唯一决定"能不能用"的阶段，也是最贵的。

#### 前置发现

- 仓库里**没有 Parser 端口**：`ir/` 下只有 `models.py`（数据契约）；`docs/development-guide.md` 已画出 `parser/{base,docling,mineru}.py` 的规划布局，但目录不存在。所以本阶段第一步是补端口，而不是"接个库"。
- 现有契约（`ir/models.py`）比想象的严：`page_count` 必须等于 `len(pages)`、每页 block id 唯一、`order` 页内递增、`bbox` 必须归一化到 `[0,1]` 且 `x0<x1 / y0<y1`、`title` 必须带 `level`、`table` 必须带二维行列、`figure` 必须带 `asset_ref`。docling 输出到这套契约的映射是主要工作量。
- 现有编排已存在：`ingestion/pipeline.py`（单份）与 `ingestion/batch.py`（批量），**复用，不重写**。
- 幂等与去重比预想便宜：`rag.documents.content_hash` 已在 `0001_init.sql` 定义（`char(64) NOT NULL`），`store/documents.replace_document()` 也已实现"按 `doc_id` 单事务替换"。缺的只是"内容未变则跳过"这一层判断，**不需要新迁移**。

#### 任务

- [ ] **P1-1** 新增 `src/tracerag/ir/parser.py`：`Parser` Protocol（`parser_id` / `parser_version` / `parse(data: bytes, *, doc_id: str, mime: str) -> DocumentIR`），与 `providers/*/base.py` 同风格。
- [ ] **P1-2** 新增 `src/tracerag/ir/docling_parser.py`：`DoclingDocument` → `DocumentIR` 映射。重点：
  - 页码从 1 起、`Page.width/height` 用原始 PDF 页尺寸，`BBox` 除以页宽高归一化；
  - `text`/`section_header` → `TEXT` + `Role`；标题 → `TITLE` + `level`；表格 → `TABLE` + `table: list[list[str]]`；图片 → `FIGURE` + `asset_ref`（落盘 `<storage>/<doc_id>/assets/`）；
  - 无法映射的内容一律 `EXTENSION`（`namespace="docling.*"`）并**保留文本兜底**（契约强制）；
  - `provenance` 填 `parser_id="docling"`、真实 `parser_version`、`ir_version`、`raw_key`。
- [ ] **P1-3** 新增 CLI `tracerag ingest PATH...`：目录递归、`--glob`、`--limit`、`--dry-run`、`--activate`、`--archive`、`--probe-queries` / `--probe-baseline`（复用 `ingest-ir` 已有的探针与阻断逻辑）、**幂等**（复用现有 `content_hash`：未变更则 `skipped`，变更则按 `doc_id` 替换）。
- [ ] **P1-4** 缺依赖时的明确失败：未安装 docling 时输出 `pip install "tracerag[ingest]"`，不抛 traceback。
- [ ] **P1-5** 空文本层兜底：扫描件解析出 0 字符时**显式失败**并报 `empty_text_layer`，禁止静默写入空 IR。OCR 作为 `--ocr` 选项，**默认关闭**（属通用能力，但默认开启会把所有语料拖进 OCR 成本，且违反 §5.1 对默认路径的克制）。
- [ ] **P1-6** （可选）迁移 `migrations/0011_ingest_runs.sql`：仅当需要"每次解析的可观测记录"（parser / version / 耗时 / 失败原因）时才加；**幂等本身不需要迁移**。
- [ ] **P1-7** `deploy/Dockerfile.ingest` 从 `pip install .` 改为安装 `[ingest]` extra（当前第 5 行不带 extra，容器里根本没有 docling）。docling 依赖 torch，镜像体积与 `mem_limit: 2560m` 需实测，必要时拆成独立的 `parse` 服务。
- [ ] **P1-8** 文档：把 `ingest-ir` 在 README 快速开始里的位置换成 `tracerag ingest ./docs/`，`ingest-ir` 降级为"已有 IR 的场景"；同步 `docs/data.md` §4 的"最小可复现路径"——当前它教用户"以 `tests/test_ingest_retrieval.py` 的 `_make_ir()` 为模板"，这是把测试夹具当入门教程，必须删掉。

#### 验收

```bash
tracerag ingest ./sample/ --dry-run            # 期望：列出 N 份、预估 chunk 数、不写库
tracerag ingest ./sample/ --activate           # 期望：逐份输出 doc_id / pages / chunks / index_version
tracerag search "甲烷控排新政的核心要求"         # 期望：命中且引用页码正确
tracerag ingest ./sample/                      # 期望：全部 skipped（幂等）
tracerag ingest ./sample/broken.pdf            # 期望：明确报失败原因，不影响其他文件
```

- 新增测试 `tests/test_ingest_e2e.py`，标 `@pytest.mark.slow`，CI 默认 `-m "not slow"` 跳过。
- **评测报告（CONTRIBUTING §5 强制）**：在两类语料形态（分页正文 / 双栏论文）上，给 `hit@1`/`hit@5`、引用页码准确率 `page_accuracy`（人工标注 20 个块的页码为准）、以及相对于当前 `ingest-ir` 手写 IR 的基线对照。报告落 `bench/reports/` 并在 PR 里给路径。
- **新指标必须先定义再实现**：`page_accuracy` 的分母是"有页码的引用"，不是"全部引用"。

#### 风险与回滚

- 风险 1：docling 版本漂移导致映射行为变化 → pin 精确版本，并把 `parser_version` 写进 `provenance`（已有字段，天然可归因）。
- 风险 2：torch 让 ingest 镜像膨胀到 GB 级，与 `mem_limit 2560m` 冲突 → 先实测；不达标就拆 `parse` 服务（ADR-0008 已允许"故障隔离"作为拆分理由）。
- 风险 3：扫描件期望管理——默认不 OCR 会被解读为"不支持扫描件"，需在文档与 CLI 输出里明确。
- 风险 4：`store/documents.replace_document()` 是**先 `DELETE FROM rag.documents` 再 INSERT**，级联删除旧 chunks。批量重入同 `doc_id` 会让历史 trace 里的 `chunk_id` 失联，直接断掉"引用可查"这条卖点。缓解：`ingest` 默认"未变更跳过"，替换必须显式 `--force`；并在 P1 之前评估是否把 P3-1 的软删（`status='deleted'` + 检索时排除）前移。
- 回滚：`tracerag ingest` 是**新增入口**，`ingest-ir` / `ingest-legacy` / `ingest-rgb` 全部保留不动，回滚只需删除新命令；若加过 `parse_runs` 表，它是纯增表，可安全保留（回滚代码不回滚表）。

---

### P2 · 接得上（3 人日）

- [ ] **P2-1** **主路径改走网关**：README 与 `docs/getting-started.md` 的第一条命令改为 `curl localhost:8080/v1/query -H "X-API-Key: $KEY"`；`uvicorn ... --port 8081` 移入"开发调试"小节，并标注"无鉴权、无 TLS，勿对公网"。当前 README 快速开始直连 8081，照做会得到一个无鉴权、能把 LLM 账单刷爆的端点。
- [ ] **P2-2** **网关补限流**（兑现文档与 ADR）：`gateway/internal/middleware` 加基于 API key 的 token bucket，`429 + Retry-After`，配置项 `rate_limit.rps` / `rate_limit.burst`，默认开启且保守（如 5 rps / burst 10）。这是当前"文档承诺 > 代码实现"的**唯一一处硬伤**——README 架构图写着"Gateway：鉴权 · 限流 · 路由"，而 `middleware.go` 只有 `APIKey` / `Logger` / `RequestID`。
- [ ] **P2-3** **离线 demo profile**：新增 `docker-compose.demo.yml`（或 profile），用 `embedding.provider=hash` + `rerank.provider=none`（两者都已存在且可用）跑通全链路。**注意**：LLM 没有任何离线实现（只有 dashscope / siliconflow / deepseek / OpenAI 兼容），所以这个 profile 还必须补一个 `providers/llm/echo.py`（固定模板作答，或接一个本地小模型服务）。"hash embedding 就够"的判断差这一个 stub。
- [ ] **P2-4** **OpenAI 兼容不进核心**：新增 `examples/openai_shim/`（约 50 行 FastAPI）：`POST /v1/chat/completions` → 取最后一条 `user` message → 调 `/v1/query` → `answer` 作为 `choices[0].message.content`，把 `citations` / `gate` / `trace_id` 放进 `choices[0].message.tracerag` 扩展字段与 `X-Trace-Id` 响应头；`stream: true` 返回明确的不支持错误，不假装支持。理由：一旦把它做进核心，就必须回答多轮、流式、`model` 字段映射，并把你最值钱的可验证性设计藏进一个"我就是 OpenAI"的壳里。
- [ ] **P2-5** **多轮不改造 Query**：交付"查询改写契约"文档 + shim 示例（把历史拼进 `query`），而不是给 Query 加会话状态。改成有状态会破坏"单轮无状态 → 可回放"这个前提。
- [ ] **P2-6** **不写 SDK**：给 `curl` 与 `Python requests` 两个 10 行示例即可，SDK 是维护负担而不是缺口。

#### 验收

```bash
# 无 key 必须 401；连打超过 burst 必须 429 且带 Retry-After
for i in $(seq 1 30); do curl -s -o /dev/null -w '%{http_code} ' \
  -X POST localhost:8080/v1/query -H "X-API-Key: $KEY" -d '{"query":"x"}'; done; echo
# shim 可被 OpenAI SDK 直接调通
python -c "from openai import OpenAI; print(OpenAI(base_url='http://127.0.0.1:8099/v1', api_key='k').chat.completions.create(model='tracerag', messages=[{'role':'user','content':'这份制度适用于哪些人？'}]).choices[0].message.content[:40])"
```

#### 风险与回滚

- 风险：默认开启限流可能挡住既有调用方 → 配置可关，且默认阈值明显高于"低到中等 QPS"的目标场景（README 自述）。
- 回滚：限流是 middleware 内一层，出问题可由配置关闭而无需回滚代码；shim 在 `examples/`，与主链路完全解耦。

---

### P3 · 用下去（6 人日，可分项独立批准）

按性价比排序，**每项可单独提案、单独批准**。

| 项 | 做什么 | 工时 | 关键约束 |
|---|---|---|---|
| P3-1 文档生命周期 | `tracerag documents list / delete / reindex`；删除走软删，复用**已有** `documents.status` 列（`'deleted'`）+ 检索侧排除，不物理删（保留 trace 可回查） | 2 | 复用蓝绿机制；`status` 列已存在于 `0001_init.sql:35`，不需要新列 |
| P3-2 闸门可解释 | 结构化判定与策略层已合并（#49 + [ADR-0011](adr/0011-structured-answerability-gate.md)）：`gate.degraded`、`required/covered/missing_facts` 都在响应里。剩下两件——① 新增 `explain` 把判决翻译成人话；② 决定判定器不可用时默认照答还是默认拒答 | 1 | ② 改的是在线行为，按 CONTRIBUTING §5 必须附 L2 评测报告；① 纯表述，可先做 |
| P3-3 成本护栏 | 把"按调用方的日预算/次数"做成 query 侧通用能力，配置默认关闭（`quota.enabled: false`），新增 `migrations/0011_quota.sql`（序号顺延，见 P1-6） | 1.5 | **不许把 `demo/` BFF 搬进仓库**（AGENTS.md 第 1 条）；`src/tracerag/demosite/quota.py` 属产品代码，可复用逻辑但不得引入 BFF |
| P3-4 可观测 | gateway 暴露 `GET /metrics`（Prometheus 文本格式：请求数、延迟直方图、429 计数、闸门分布、`cost_cny` 累计）；`query` 暴露 `/metrics`；新增 `deploy/alerts.yml`（不含凭据） | 1.5 | 作者自认"外部告警待做"，这是补它的最小闭环 |
| P3-5 首答引导 | 新增单文件 `docs/quickstart-15min.md` 作为唯一主线；把 `docs/development-guide.md`（90KB）明确标注为"给贡献者"，README 顶部只留主线链接 | 1 | 直接解决"19 份文档、90KB 开发指南"的信息过载 |

---

## 4. 冷启动门禁（0.5 人日，建议与 P0 同期）

**这是整个计划里最能防止复发的一项**：在 GitHub runner（干净机器、无作者环境）上跑，分两级。

**G1（P0 完成后即可上线）**

1. `docker compose config -q`；
2. `docker compose up -d --build`，等待全部 `healthy`；
3. `/health` 返回 200；
4. 不带 `X-API-Key` 请求 `/v1/query` 必须 401。

**G2（P1 + P2-3 完成后）**

5. 用离线 profile（`hash` embedding + `rerank.provider=none` + `echo` LLM）跑一次 `tracerag ingest`；
6. 断言 `/v1/query` 返回 200、`citations` 非空、`gate.verdict != "none"`。

P0 的四个 bug 全部会被这两级抓住：**G1 抓 1（解析失败）和 2（postgres 起不来）；G2 抓 3（缺 migrate → 500）和 4（provider 被覆盖 → 503）**。在此之前，任何"我本地能跑"的声明都不算数。

> **实际战果**：门禁上线后连抓两个真 bug，都不在本计划的问题清单里——
> ① 缺 LLM key 时 `query` 在 lifespan 里抛异常退出（容器 exited，用户看不出原因）；
> ② 装成 wheel 后 `migrations/` 按 `__file__` 推算到 `site-packages` 之外，
>    容器里任何自动迁移的命令都跑不了。两者都是"在作者机器上永远不会出现"的问题。

---

## 5. 决策待定（需拍板，影响计划形态）

| # | 问题 | 选项 | 我的建议 |
|---|---|---|---|
| D1 | 解析器依赖 | (a) docling 唯一；(b) docling + PyMuPDF 轻量兜底 | (b)：`[ingest]` 带 torch 会让镜像到 GB 级，而 PyMuPDF 能覆盖"有文本层的普通 PDF"，docling 只在需要版面/表格时启用 |
| D2 | OCR 默认 | (a) 默认关 + 显式 `--ocr`；(b) 默认开 | (a)：与 CONTRIBUTING §5.1 的克制一致，且扫描件比例未知 |
| D3 | OpenAI 兼容 | (a) `examples/` 薄适配；(b) 做进核心 | (a)：避免把引用/闸门/trace 设计降级成 OpenAI 语义的子集 |
| D4 | 多轮 | (a) 提供改写契约 + 示例；(b) Query 加会话状态 | (a)：保住"单轮无状态 → 可回放" |
| D5 | 配额位置 | (a) query 侧默认关闭的通用能力；(b) 依赖 demo BFF | (a)：(b) 违反 AGENTS.md 第 1 条 |
| D6 | 版本节奏 | (a) 先发 `0.1.0` 再补 P1；(b) 补完 P1 再发首个版本 | (a)：先发版才能让外部用户锁版本、让 issue 有版本号可指 |

---

## 6. 与既有约束的冲突检查

| 约束 | 本计划是否触碰 | 处理 |
|---|---|---|
| AGENTS.md §0 先提案后开工 | 是 | 本文即提案；**每阶段单独批准**，批准不跨阶段 |
| AGENTS.md §1 demo 不入库 | 是（P3-3） | 只在 `src/tracerag/demosite/` 产品代码层复用逻辑，不引入 BFF 与页面；提交前 `git ls-files demo space` 必须为空 |
| CONTRIBUTING §5 评测报告 | 是（P1、P3-2） | P1 与任何闸门/切分改动必须在 PR 附 `bench/reports/` 报告 |
| CONTRIBUTING §5.1 不为单语料特调 | 是（P1-5 OCR、D1 解析器） | OCR 默认关；解析器规则限定在"结构/协议层面"（页、标题层级、页眉页脚作为版式角色） |
| CONTRIBUTING §6 迁移只增不改 | 是（P1-6 可选、P3-3） | 新增 `0011`，不动既有文件；P1 的幂等复用已有 `content_hash`，不新增迁移 |
| CONTRIBUTING §8 部署配置需双方同意 | 是（P0） | P0 的 PR 按"双方都同意"流程走 |
| ADR-0008 Gateway 含限流 | 是（P2-2） | 本计划正是补齐该 ADR 的承诺 |
| ADR-0010 本地优先 | 是（P2-3） | 离线 profile 是本地优先的落地，不引入云端默认 |

---

## 7. 审批点

按 AGENTS.md §0，本计划**不构成任何开工授权**。建议按以下粒度逐个提案：

1. **P0 + 门禁 G1**（1.5 人日）——收益即时、回滚成本零、不碰数据库；
2. **P0.5 发布**（0.5 人日）——需先定 D6；
3. **P1 ingest 端到端**（6 人日）——需先定 D1、D2，且必须先出评测口径（`page_accuracy` 定义）；
4. **P2 接得上**（3 人日）——P2-1/P2-2 可先于 P1 单独批；P2-3 完成后才能接门禁 G2；
5. **P3 各项**——逐项提案。

---

## 附录 A · 建议的端到端验收脚本（P0+P1 完成后）

```bash
# 干净机器，从零到问出带引用的答案
git clone <repo> && cd traceRag
cp .env.example .env
printf 'GATEWAY_API_KEY=%s\nPOSTGRES_PASSWORD=%s\n' "$(openssl rand -hex 16)" "$(openssl rand -hex 16)" >> .env
docker compose up -d --build
until [ "$(docker compose ps --format '{{.Health}}' | sort -u)" = "healthy" ]; do sleep 2; done

docker compose exec ingest tracerag ingest /app/sample --activate
curl -s -X POST localhost:8080/v1/query \
  -H "X-API-Key: $(grep ^GATEWAY_API_KEY .env | cut -d= -f2)" \
  -H 'Content-Type: application/json' \
  -d '{"query":"这份制度适用于哪些人？"}' | python -m json.tool
```

预期：`gate.verdict` 为 `full` 或 `partial`，`citations` 非空且页码可回溯；全程不出现 5xx。

---

## 附录 B · 本计划不解决的事（明确写出来）

- 单机 2C 上"模型进 compose"的真实资源账（P2-3 只保证**能跑通**，不保证**跑得好**）；
- 现有 `docs/` 历史报告与 `.local/` 基线数据的可复现性（数据不入库是既定策略）；
- 生产级告警通道（P3-4 只做 `/metrics` 与规则文件，不含告警投递）；
- 云端/本地模型质量差距（ADR-0010 的遗留问题，与本文无关）。
