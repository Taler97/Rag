# 提案：去掉向量维度写死（L3）

> 状态：**已完成**（2026-12-10，PR #71 已合并）
> 日期：2026-12-10
> 来源：`docs/deployment-matrix.md` §1 第 3 行 —— `chunk_embeddings.embedding vector(1024)` 写死在迁移 `0001`
> 目标：让客户可以用任意维度的 embedding 模型，且**不需要改迁移、不需要改查询代码**。

---

## 0. 决策摘要

1. **一个库一个维度**（符合"单租户一个部署"的既有 ADR-0006），不做同库多维度共存。
2. 维度由**一条安装期命令**设定，不走参数化迁移。
3. 启动时**对比数据库实际列类型与配置**，不一致直接失败并给出修复命令（fail fast）。
4. 不改检索/写入 SQL：现有查询用的是 `%s::vector`（无维度 cast），列类型变了照样工作。

---

## 1. 问题

```sql
-- migrations/0001_init.sql:73
embedding  vector(1024) NOT NULL,
```

客户用 1536（OpenAI `text-embedding-3-small`）、768（jina-v3）、1024 之外的任何维度，建索引阶段就会失败。
这是**部署前的硬阻断**，不是运行期降级。

补充事实（决定了方案空间）：

- 写入：`INSERT ... VALUES (%s, %s, %s::vector)`（`store/documents.py:302`）；
- 查询：`e.embedding <=> %s::vector` 且 `WHERE e.spec_id = %s`（`store/search.py:39-51`）；
- 两处都不写死维度，所以**改列类型不需要改代码**；
- 迁移系统是静态 SQL + 校验和（`store/migrate.py`），不适合做"按配置生成 DDL"。

---

## 2. 方案对比

| 方案 | 做法 | 优点 | 缺点 | 结论 |
|---|---|---|---|---|
| **A. 安装期命令改列类型**（推荐） | `db set-embedding-dim --dim N`：删索引 → `ALTER TYPE vector(N)` → 重建 HNSW | 零迁移魔法、零查询改动、fail fast | 一个库一个维度 | ✅ 采用 |
| B. 无维度列 + 表达式/部分索引 | `vector` 不写维度，按 spec 建 `((embedding::vector(N)))` 索引 | 同库多维度 | 查询要内联 spec 字面量才能命中部分索引；planner 匹配脆弱 | 不做 |
| C. 每维度一张表 | `chunk_embeddings_1536`，按 spec 路由 | 索引标准 | 多一层路由 + 备份/迁移复杂 | 不做 |
| D. 参数化迁移（`current_setting`） | 在迁移里 `EXECUTE format('... vector(%s)', ...)` | 一次到位 | 迁移不再确定；校验和/重放/多环境混乱 | 不做 |
| E. 只支持 1024 | 写进交付说明 | 零成本 | 等于不解决 L3 | 不做 |

选 A 的理由：**真实使用模型是"一个部署一个 embedding"**。换模型本来就要重建索引（新 spec），换维度只是同一件事的 schema 部分；蓝绿用独立库（`rebuild --target-dsn`），不需要同库多维度。

---

## 3. 设计

### 3.1 命令

```bash
tracerag db set-embedding-dim --dim 1536 [--drop-embeddings] [--dry-run]
```

行为：

1. 校验 `--dim` 与 `models.embedding.dim` 一致（不一致直接拒绝，防止"配置写了 1536、表还是 1024"）；允许 `--force` 跳过（仅调试用）。
2. 读当前列类型（`format_type(atttypid, atttypmod)`），已一致则直接退出 0。
3. 统计 `rag.chunk_embeddings` 行数：
   - `0` 行 → 继续；
   - 有数据且未加 `--drop-embeddings` → **拒绝**，提示"换维度意味着旧向量全部失效，请先重建索引或加 `--drop-embeddings`"；
4. `DROP INDEX` 该列上已有的全部索引（打印名字，便于人工恢复自定义索引）；
5. `ALTER TABLE rag.chunk_embeddings ALTER COLUMN embedding TYPE vector(N) USING embedding::vector(N)`；
6. 重建标准 HNSW：`USING hnsw (embedding vector_cosine_ops) WITH (m=16, ef_construction=200)`；
7. `ANALYZE rag.chunk_embeddings`；
8. 打印"下一步：`tracerag ingest ... --activate` 重建向量"。

### 3.2 启动校验

新增 `store/schema.py::assert_embedding_dim(conn, dim)`：

```sql
SELECT format_type(atttypid, atttypmod)
FROM pg_attribute
WHERE attrelid = 'rag.chunk_embeddings'::regclass AND attname = 'embedding'
```

- 解析出 `vector(N)`；`N != settings.models.embedding.dim` → 抛错：

  > 数据库向量维度是 1024，配置是 1536。请运行 `tracerag db set-embedding-dim --dim 1536 --drop-embeddings` 后重建索引。

- 接入点：`query` 服务启动（lifespan）与 `ingest` 开始前；CLI 的 `migrate` 不管这件事（迁移与维度无关）。

### 3.3 边界

| 情况 | 处理 |
|---|---|
| `N > 2000` | pgvector 的 HNSW 上限是 2000 维 → 拒绝并提示：降维（Matryoshka/截断）或改用 `halfvec`（≤4000，需另立提案） |
| 已存在自定义索引（如 `chunk_emb_v4_idx`） | 命令会删掉并打印名字；文档说明需要手工重建 |
| 迁移 `0001` | **不改**（已合并迁移不可改），新装环境 = 先 `migrate`（建 1024 列）→ 再 `set-embedding-dim`（改成目标维度） |
| 老部署 | 列已是 `vector(1024)`，命令是幂等的（一致即退出） |

### 3.4 不做什么

- 不做同库多维度；
- 不做 `halfvec` / 3072 维支持（单独评估）；
- 不改 `0001` 与任何已合并迁移；
- 不改检索 SQL。

---

## 4. 工作内容

| ID | 任务 | 文件 | 验收 |
|---|---|---|---|
| W1 | 维度设置命令 | `src/tracerag/cli.py`（新增 `db` 子命令组）、`store/schema.py`（新增） | 四种路径：空表、有数据无 flag、有数据带 flag、已一致 |
| W2 | 启动校验 | `store/schema.py`、`api/app.py`（lifespan） | 维度不一致时服务拒绝启动，报错含修复命令 |
| W3 | 索引重建参数 | `core/config.py`（`retrieval.hnsw_m` / `hnsw_ef_construction`，默认 16/200） | 可用配置覆盖 |
| W4 | 测试 | `tests/` | 见 §5 |
| W5 | 文档 | `docs/getting-started.md`、`docs/operations.md`、`docs/deployment-matrix.md`（把第 3 行改成 L1） | 安装步骤有"非 1024 维怎么办" |

**预估**：1 人日（W1 0.4 / W2 0.15 / W3 0.05 / W4 0.25 / W5 0.15）。

---

## 5. 验证

| # | 验证 | 方式 | 通过标准 |
|---|---|---|---|
| V1 | 空表改维度 | 新建库 → migrate → `set-embedding-dim --dim 768` | 列类型变 `vector(768)`，索引存在 |
| V2 | 有数据保护 | 已有 1001 条 1024 维 → 不带 flag | 拒绝，退出码非 0，数据未动 |
| V3 | 有数据强改 | 同上 + `--drop-embeddings` | 清空 embeddings、改列、重建索引；chunks/documents 不动 |
| V4 | 幂等 | 重复执行同维度 | 退出 0，不做任何 DDL |
| V5 | 启动校验 | 配置 1536、库 1024 | 服务启动失败，错误信息含修复命令 |
| V6 | 全链路 | 768 维模型 + 语料入库 + 一次提问 | 检索命中正常，trace 里 `spec_id` 正确 |
| V7 | 回归 | `pytest` / `ruff` / `mypy` | 全绿 |

---

## 6. 风险与回滚

| 风险 | 影响 | 处置 |
|---|---|---|
| 误删自定义索引 | 需要手工重建 | 命令打印被删索引的 `pg_get_indexdef()`，文档说明 |
| `--drop-embeddings` 误用 | 向量全丢，需重跑 | 二次确认提示 + 默认拒绝；chunks/documents 不动，可重建 |
| 大表 ALTER 锁表 | 阻塞查询 | 客户端表通常小；文档注明"建议维护窗口执行" |
| 启动校验过严 | 老库没跑过命令也能启动（列就是 1024，配置也是 1024） | 一致时通过，无需额外记录 |

**回滚**：维度是可逆的（再跑一次命令）；数据回滚靠重新 ingest。无迁移，无 schema 版本变化。

---

## 7. 与交付矩阵的关系

改完后 `docs/deployment-matrix.md` 第 3 行从 **L3** 降为 **L1**：

> 维度差异：装的时候跑一条命令 + 重建索引，不需要改 schema 或迁移。

配套写进交付 checklist（§5）：**安装前确认客户 embedding 维度，先跑 `set-embedding-dim` 再入库。**

---

## 8. 实施记录（2026-12-10）

| 文件 | 改动 |
|---|---|
| `src/tracerag/store/schema.py`（新增） | `parse_vector_type` / `embedding_column_type` / `assert_embedding_dim` / `set_embedding_dim` |
| `src/tracerag/cli.py` | 新增 `db set-embedding-dim`；ingest / ingest-ir 入库前校验维度 |
| `src/tracerag/api/app.py` | lifespan 里校验列维度（库不可达只告警） |
| `src/tracerag/core/config.py` | `retrieval.hnsw_m` / `hnsw_ef_construction` |
| `tests/test_embedding_dim.py`（新增） | 10 条用例（4 条无 DSN 跳过） |
| `docs/`、`CHANGELOG.md` | getting-started / runbook / usage / deployment-matrix / 变更记录 |

验证结果：

```text
pytest tests/test_embedding_dim.py   → 10 passed（带 TRACERAG_TEST_DSN）
ruff check src tests                 → All checks passed!
mypy                                 → Success: no issues found in 109 source files
CLI 幂等路径（--dim 1024 --dry-run）  → "已是 vector(1024)，无需变更"，exit 0
CLI 防呆（--dim 768，未加 --force）   → 拒绝，exit 2
```

归档：随 PR #71 合入 main（2026-12-10）。

## 9. 未决问题

| # | 问题 | 建议 |
|---|---|---|
| Q1 | `halfvec`（≤4000 维）什么时候做？ | 等出现 3072 维客户再评估，单独提案 |
| Q2 | 是否把 `hnsw_m` / `ef_construction` 放进 `retrieval` 配置？ | 是（W3），但保持默认 16/200 不变 |
| Q3 | 启动校验失败时，是否允许 `TRACERAG_ALLOW_DIM_MISMATCH=1` 跳过？ | 不建议；维度不一致必然出错 |
