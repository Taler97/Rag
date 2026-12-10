# 提案：前端 demo 上传文档全链路（每用户每日 2 份）

> 状态：**待批准**
> 日期：2026-12-10
> 背景：Ingest HTTP 仍是 501 骨架；`documents` 无属主；demo 只有只读文档列表。
> 目标：访客在 demo 里上传自己的文档 → 解析 → 切块 → 向量化 → 立即可检索，每人每天限 2 份。

---

## 0. 决策摘要

1. **两个 PG 库**：公共语料留在原库；用户上传统一进第二个库（同一个 `rag` schema），
   单库内用 `documents.owner_id` 按用户隔离。
2. **异步链路**：上传只做校验、落盘、建 pending 行、入队；解析与向量化由 ingest worker 做，前端轮询 job。
3. **配额 2 份/天**：原子预占 + 失败回滚，和现有"每日提问 10 次"同一套模式。
4. **demo 前端不进仓库**：BFF 与页面在部署机（`demo/` 已 gitignore），仓库只放产品侧：迁移、ingest API、worker、多库检索、配额。
5. 用户文档立即进**用户库的当前生效索引**（同 spec），不新建 index_version。

---

## 1. 现状（证据）

| 位置 | 现状 |
|---|---|
| `src/tracerag/ingestion/api.py` | `/v1/documents`、`/v1/jobs/{id}` 都是 `501` 占位 |
| `src/tracerag/ingestion/worker.py` | 消费 `ingest` 任务，但 payload 是 **IR 文件路径**，不处理原始上传 |
| `migrations/0001_init.sql` | `documents` 无 `owner_id`；`status` 默认 `pending` |
| `store/search.py` | 只过滤 `d.status <> 'deleted'`，没有属主概念 |
| `demo/app.py` | 有 `/api/documents`（只读）、问答、历史；**没有上传** |
| `demosite/quota.py` | 已有"预占/结算/回滚"模式，可复用 |

---

## 2. 目标与非目标

### 目标

| ID | 目标 | 可验证标准 |
|---|---|---|
| G1 | 访客上传 PDF/docx 后能提问检索到自己的文档 | 上传 → 等 job 完成 → 提问命中新文档 |
| G2 | 只看到自己的 + 公共语料 | 用户 A 的文档不出现在 B 的列表/检索/下载里 |
| G3 | 每人每天 2 份 | 第 3 份上传返回 429，且**不产生任何解析/向量化调用** |
| G4 | 失败可诊断 | 超页数/超大小/不支持格式/解析失败各有明确错误码 |
| G5 | 不破坏现有语料 | 公共 33 篇照常检索；评测基线与上传前一致 |

### 非目标

- 不做多租户账号体系（仍是 demo 账号）；
- 不做客户自带 embedding（沿用部署配置）；
- 不做批量上传/文件夹上传（一次一份）；
- 不做文档编辑、版本管理、共享；
- 不做 OCR 默认开启（扫描件按现有 `--ocr` 规则，接口暂不支持）。

---

## 3. 设计

### 3.1 隔离模型

两个 PostgreSQL 库：

| 库 | 放什么 | 隔离方式 |
|---|---|---|
| 公共库（`database.dsn`） | 33 份公共语料、auth、demo 配额、trace | 不隔离，所有人可检索 |
| 用户库（`database.user_dsn`） | 用户上传的文档 / chunk / 向量 / job | `documents.owner_id`，只查本人 |

检索时**两个库分别召回、合并候选、只跑一次精排**：公共索引零改动，召回不受过滤影响；
用户库为空（还没人上传）时自动跳过，不影响公共检索。

### 3.2 上传链路

```text
浏览器 ──POST /api/upload（BFF，带 JWT）──> demo BFF
                                             │ 1. 校验 mime/大小/页数
                                             │ 2. 配额预占（2/天）
                                             │ 3. 落盘 uploads/<user>/<doc_id>.<ext>
                                             │ 4. INSERT documents(status=pending, owner_id=…)
                                             │ 5. enqueue job(kind=ingest_file)
                                             ▼
                                        ingest worker
                                             │ claim → parse_file → IR → ingest_ir
                                             │ 成功 status=indexed；失败 status=failed + error
                                             ▼
浏览器 ──GET /api/upload/<job_id>（轮询）──> 状态/错误
```

- 上传接口只做**轻校验**（5 秒内返回），重活全在 worker；
- `documents` 行先建 pending，保证列表里能看到"处理中"；
- job 失败时配额回滚（见 3.3）。

### 3.3 配额（每人每天 2 份）

沿用 `demosite/quota.py` 的 reserve/settle/cancel 模式，新增一张计数：

```sql
ALTER TABLE rag.demo_usage_daily ADD COLUMN docs int NOT NULL DEFAULT 0;
```

- `reserve_doc(user_id)`：`docs < 2` 才自增（单条 UPSERT，并发不超发）；
- 成功 → 结算；解析失败/超时 → `cancel_doc` 回滚；
- 重复内容（`content_hash` 相同）不消耗配额，直接返回"已存在"。

### 3.4 检索影响与缓解

`search_dense` 增加 `owner_id` 参数：

```sql
WHERE e.spec_id = %s AND c.is_parent = false AND d.status <> 'deleted'
  AND (d.owner_id IS NULL OR d.owner_id = %s)
```

HNSW 先取 top-N 再过滤会掉召回，所以查询时**过取 3 倍**（recall_k × 3）再截断到 recall_k；L1 静默对照验证公共语料指标不变（见 §5）。

### 3.5 存储与安全

- 允许类型：`.pdf` / `.docx` / `.md` / `.txt`（与 ingest 一致）；
- 单文件 ≤ 20 MB、PDF ≤ 50 页；超限直接 422；
- 文件名不落盘（用 `doc_id`），元数据写 DB；
- 下载走已有 BFF 鉴权 + owner 校验；
- 上传内容会进入检索证据，属于"用户数据"：不写入 trace 正文以外的日志，demo 隐私说明补一句。

### 3.6 前端

- 文档页加"上传"区：拖拽/选择、类型与大小提示、进度条（轮询 job）、失败原因；
- 额度徽章扩展：`今日文档 1/2`；
- 上传成功后条目置顶并高亮到最新，可直接"以此文档提问"。

---

## 4. 工作内容

### 仓库侧（入库）

| ID | 任务 | 文件 |
|---|---|---|
| W1 | 迁移：`documents.owner_id`、`demo_usage_daily.docs` | `migrations/0012_user_upload.sql` |
| W2 | 上传 API：校验 → 落盘 → 建 pending → 入队 | `ingestion/api.py`、`ingestion/upload.py`（新增） |
| W3 | worker 支持 `ingest_file`：原始文件 → parse → IR → ingest | `ingestion/worker.py` |
| W4 | 检索/列表/下载按 owner 过滤（含过取系数） | `store/search.py`、`store/documents.py`、`api/app.py` |
| W5 | 配额：reserve/settle/cancel + 每日 2 份 | `demosite/quota.py` |
| W6 | 测试 | `tests/` |

### demo 侧（部署机，不进仓库）

| ID | 任务 |
|---|---|
| W7 | BFF：`/api/upload`、`/api/upload/{job}`、额度展示、owner 过滤透传 |
| W8 | 页面：上传区、进度、失败提示、额度徽章 |

---

## 5. 验证

| # | 验证 | 方式 | 通过标准 |
|---|---|---|---|
| V1 | 上传→检索 | 真上传一份 PDF，等 indexed，提问 | 命中新文档，引用可回到原文 |
| V2 | 隔离 | A 上传后，B 列表/检索/下载 | 均不可见；直接猜 doc_id 下载返回 404 |
| V3 | 配额 | 连续上传 3 份 | 第 3 份 429，且无解析调用 |
| V4 | 失败回滚 | 上传损坏 PDF | 422/失败状态；配额回到 2 |
| V5 | 公共语料不受影响 | 上传前后 L1 300 | hit@1/hit@5 差值 ≤ 0.01 |
| V6 | 并发 | 10 线程同时上传同一用户 | 恰好 2 个成功 |
| V7 | 回归 | `pytest` / `ruff` / `mypy` | 全绿 |

---

## 6. 风险与回滚

| 风险 | 影响 | 处置 |
|---|---|---|
| owner 过滤掉召回 | 上传文档后公共检索变差 | 过取 3 倍 + V5 对照；必要时改为"公共/私有两次检索合并" |
| 公开 demo 被传大文件 | 磁盘/内存 | 20 MB / 50 页上限 + 每日 2 份 |
| 解析慢（扫描件） | 用户等待 | 异步 + 轮询；接口不默认 OCR |
| 上传内容不当 | 合规 | 仅私有可见；不公开列表；后续可加审核开关 |
| 存储增长 | 磁盘 | 上传目录按用户分；提供清理脚本 |

**回滚**：迁移可逆（新增列默认 NULL/0）；关闭上传入口即回到只读 demo，已上传文档可批量置 `deleted`。

---

## 7. 预估

| 部分 | 人日 |
|---|---|
| W1–W3（迁移 + 上传 API + worker） | 1.5 |
| W4（owner 过滤 + 过取） | 0.5 |
| W5（配额） | 0.5 |
| W6（测试） | 0.5 |
| W7–W8（demo BFF + 页面） | 1.5 |
| 部署与真机验收 | 0.5 |
| **合计** | **约 5** |

---

## 8. 未决问题

| # | 问题 | 建议 |
|---|---|---|
| Q1 | 上传后是否允许删除自己的文档？ | 先做软删（列表里"移除"），复用 `status=deleted` |
| Q2 | 每人文档总量是否也设上限（如 50）？ | 加在配额里，防长期占用 |
| Q3 | 扫描件要不要允许上传？ | 接口拒绝"无文本层"的 PDF 并提示，避免 30 秒/页 |
| Q4 | 公共语料是否也标记 owner_id=NULL？ | 是，天然兼容 |
| Q5 | demo 是否要展示"处理中"的临时文档？ | 是，pending 也列出但不可检索 |
