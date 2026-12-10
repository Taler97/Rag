# 提案：初始化向导与配置自检（`tracerag init` / `config check`）

> 状态：**已完成**（2026-12-10，PR #71 已合并）
> 日期：2026-12-10
> 来源：客户拿到项目后"不知道要配什么"（配置散落在 `.env`、`config.yaml`、compose、DB 四处）
> 目标：把"配什么"从口头知识变成一条命令；把"配错了"从运行期故障变成启动前可查。

---

## 0. 决策摘要

1. 新增 `tracerag init`：交互式问 8 个问题，生成 `.env` / `config.yaml`（必要时 `docker-compose.override.yml`），
   并**探测模型与数据库**、对齐维度、执行迁移。
2. 新增 `tracerag config check`：只读校验"当前生效配置 vs 真实环境"，输出 ✅/⚠️/❌ 表格。
3. **不引入 `rag.yaml` 单一来源**（本期不做）：向导已经能生成且可重跑，手改场景少，收益低于复杂度。
4. 向导**不替你启动容器**、不替你装模型：只写配置、探测可达性、打印下一步命令。

---

## 1. 背景

客户要配的东西分布在四个地方（见 `docs/configuration.md` 与上一轮盘点）：

| 位置 | 内容 | 客户怎么知道要改 |
|---|---|---|
| `.env` | 三个密钥、模型 key、provider | 只有报错时才知道（`${VAR:?}`） |
| `config.yaml` | DSN、模型细节、切分、时区 | 默认值在代码里，客户看不到 |
| `docker-compose.yml` | 端口、内存、卷 | 一般不敢改 |
| 数据库 | 向量列维度 | 报错信息里才有 |

结果：接入靠人问、靠试错，而试错的代价是“建了一半的索引”。

---

## 2. 目标与非目标

### 目标

| ID | 目标 | 可验证标准 |
|---|---|---|
| G1 | 10 分钟内从空目录到"配置齐全" | 交互回答 8 题后 `.env`/`config.yaml` 就绪 |
| G2 | 配错在启动前暴露 | 模型不可达 / 维度不一致 / 缺密钥 → 当场报错 |
| G3 | 不静默覆盖 | 已有文件默认拒绝写；覆盖前备份 |
| G4 | 可脚本化 | `--answers init.yaml --yes` 非交互，供交付脚本用 |
| G5 | 事后可自检 | `config check` 一条命令给出环境健康表 |

### 非目标

- 不自动 `docker compose up`（不假设有 docker 守护进程）；
- 不自动下载/启动模型服务；
- 不自动清空已有向量：维度变更必须显式确认（`--fix-dim` 或交互确认）；
- 不做多环境 profile 管理（dev/prod 两套 yaml）；
- 不做 Web UI 向导。

---

## 3. 设计

### 3.1 命令

```bash
tracerag init                       # 交互
tracerag init --answers init.yaml   # 非交互（CI / 交付脚本）
tracerag init --dry-run             # 只打印将写入的内容，不落盘
tracerag config check [--json]      # 只读自检
```

### 3.2 问题集（8 题，均有默认值）

| # | 问题 | 影响 |
|---|---|---|
| 1 | 部署形态：全云 / 全本地 / 混合 | provider 组合 |
| 2 | 模型供应商：SiliconFlow / 百炼 / 自建（OpenAI 兼容） | `provider` + `base_url` |
| 3 | API Key（`getpass` 输入，不回显） | 只写 `.env` |
| 4 | embedding 模型名 / 维度 | `models.embedding.*` + 探测校验 |
| 5 | rerank 模型名（可跳过） | `models.rerank.*` |
| 6 | LLM 模型名 | `models.llm.*` |
| 7 | 语料目录（可空） | 只用于打印下一步命令 |
| 8 | 时区（默认 `Asia/Shanghai`） | `app.timezone` |

### 3.3 生成物

| 文件 | 内容 | 规则 |
|---|---|---|
| `.env` | 三个必需密钥（`secrets.token_hex`）、模型 key、provider/base_url | 权限 `0600`；已存在则拒绝，`--force` 时先备份 `.env.bak.<ts>` |
| `config.yaml` | `database.dsn`、`models.*`、`chunking.*` 默认值、`app.timezone` | 同上；带注释说明每段含义 |
| `docker-compose.override.yml` | 仅当端口/内存非默认时生成 | compose 自动加载，不污染基础文件 |

写文件前打印 diff 摘要（`--dry-run` 只打印）。

### 3.4 探测与对齐（向导的核心价值）

1. **embedding 探测**：用配置的 provider 发一次 `["ping"]`：
   - 连通失败 → 报错并给出可能原因（key/URL/服务未启动）；
   - 返回维度 ≠ 配置 `dim` → 报错并以返回值修正建议。
2. **数据库探测**：连接 DSN，检查：
   - 迁移是否已应用（`schema_migrations`）；
   - 列类型 `vector(N)` 是否等于配置维度。
3. **维度对齐**：不一致时，
   - 交互：明确提示"将清空 N 条向量并重建索引"，确认后调用 `db set-embedding-dim`；
   - 非交互：默认只报错不动手，需 `--fix-dim` 才执行。
4. **迁移**：`migrate` 幂等执行（失败即退出，不继续）。

### 3.5 `config check` 校验矩阵

| 检查 | 失败级别 |
|---|---|
| 必需密钥存在（compose 模式） | ❌ |
| 模型端点可达 + 维度一致 | ❌ |
| 数据库可达 + 迁移齐全 | ❌ |
| 列维度 = 配置维度 | ❌ |
| `active_spec` = 当前模型 spec | ⚠️（会提示"索引不是这个模型建的"） |
| 语料/索引是否为空 | ⚠️ |
| `config.yaml` 与 `.env` 的模型配置是否冲突 | ⚠️ |

输出：

```text
✅ 密钥         GATEWAY_API_KEY / POSTGRES_PASSWORD / AUTH_JWT_SECRET
✅ 模型          qwen3-embedding-0.6b @ siliconflow，1024 维，延迟 210ms
✅ 数据库        rag @ 127.0.0.1:15432，迁移 11 个
⚠️ 生效 spec    active_spec=qwen3-embedding-0.6b@1024@v1，与配置一致但索引为空
建议：tracerag ingest /data/corpus --activate
```

有 ❌ 时退出码 1；`--json` 供脚本消费。

### 3.6 安全

- 密钥只经 `getpass` 或 `--answers` 文件读入，**不进命令行参数**（避免 shell history）；
- 生成文件权限 `0600`；日志与终端输出不回显密钥；
- 默认不覆盖任何已有文件；覆盖前备份；
- 维度变更（会清数据）必须显式确认。

---

## 4. 工作内容

| ID | 任务 | 文件 | 验收 |
|---|---|---|---|
| W1 | `init` 命令骨架 + 问题集 + `--answers` 解析 | `cli.py`、`onboarding/init.py`（新增） | 交互/非交互/dry-run 三条路径 |
| W2 | 三份文件生成 + 安全写入（备份、0600） | `onboarding/render.py`（新增） | 已存在文件不覆盖；`--force` 备份 |
| W3 | 探测（embedding/DB）+ 维度对齐 + migrate | `onboarding/probe.py`（新增） | 三类失败各有明确报错 |
| W4 | `config check` | `onboarding/check.py`（新增） | ✅/⚠️/❌ 分类正确，退出码正确 |
| W5 | 测试 | `tests/` | 见 §5 |
| W6 | 文档 | `docs/getting-started.md`、`docs/configuration.md`、本文 | 文档里的"第一步"改成 `tracerag init` |

**预估**：2 人日（W1 0.5 / W2 0.4 / W3 0.4 / W4 0.3 / W5 0.25 / W6 0.15）。

---

## 5. 验证

| # | 验证 | 方式 | 通过标准 |
|---|---|---|---|
| V1 | 交互路径 | 临时目录 + 全部默认 | 三份文件生成，权限 600 |
| V2 | 非交互 | `--answers` 固定文件 | 结果与交互一致 |
| V3 | 防覆盖 | 已有 `.env` | 拒绝；`--force` 生成 `.bak` |
| V4 | 探测失败 | 指向不存在的端点 | 报错含 key/URL/服务三类提示 |
| V5 | 维度不一致 | 配置 768、DB 1024 | 默认拒绝；`--fix-dim` 后列变 768 且索引重建 |
| V6 | `config check` | 健康栈 / 拔掉模型 / 改错维度 | 三种结果与退出码符合矩阵 |
| V7 | 密钥不回显 | 抓 stdout | 不含密钥原文 |
| V8 | 回归 | `pytest` / `ruff` / `mypy` | 全绿 |

测试用 `tmp_path` + `respx` 桩模型；数据库相关用例走 `TRACERAG_TEST_DSN`，不碰真实库。

---

## 6. 风险与回滚

| 风险 | 影响 | 处置 |
|---|---|---|
| 向导生成半套配置 | 服务起不来 | 先写临时文件，全部成功后原子替换；失败不落盘 |
| 客户手改生成物后重跑 | 覆盖手改内容 | 默认拒绝 + 备份 + diff 摘要 |
| 维度变更误清向量 | 数据丢失 | 必须显式 `--fix-dim`/交互确认；只清 embeddings |
| 运维习惯差异（k8s 注入 env） | 向导无用 | 保留 env 覆盖层；`config check` 对两种来源都成立 |

**回滚**：纯新增命令，不改现有行为；删掉生成的文件即回到手工配置。

---

## 7. 与现有文件的关系

- `.env.example` / `config.example.yaml` 保留为"字段参考"，向导生成的是**填充后的实例**；
- `scripts/gen_env.py` 被 `tracerag init` 取代（保留一个版本做弃用提示，避免破坏已有脚本）；
- 不引入 `rag.yaml`：本期先验证"向导够不够"，不够再加单一来源。

---

## 8. 未决问题

| # | 问题 | 建议 |
|---|---|---|
| Q1 | 向导要不要顺便跑 `profile`？ | 跑，但只对客户指定的语料目录，输出摘要，不阻塞 |
| Q2 | 是否生成 `.env` 之外的环境变量文件（k8s）？ | 本期不做；`--answers` 已可喂给外部模板 |
| Q3 | `docker-compose.override.yml` 默认生成还是按需？ | 按需（端口/内存非默认时） |
| Q4 | `config check` 是否作为容器 healthcheck 的一部分？ | 不；healthcheck 要快，自检是运维命令 |

---

## 9. 实施记录（2026-12-10）

| 文件 | 改动 |
|---|---|
| `src/tracerag/onboarding/{answers,render,probe,check}.py`（新增） | 答案模型与预设、文件渲染、探测/对齐、自检 |
| `src/tracerag/cli.py` | 新增 `init`；`config` 增加 `check` 子命令 |
| `src/tracerag/core/config.py` | `load_settings()` 读取 `.env`（不覆盖已有环境变量） |
| `tests/test_onboarding.py`（新增） | 13 条用例 |
| `docs/`、`CHANGELOG.md`、`scripts/gen_env.py` | 文档与弃用提示 |

与提案的两处偏差：

- 状态标记用 `[ok]/[warn]/[fail]` 而不是 ✅/⚠️/❌——Windows 控制台是 GBK，emoji 会直接抛 `UnicodeEncodeError`；
- 非交互 `--yes` 使用 `Answers()` 默认值（云模式），因此仍要求 key；CI 场景应使用 `--answers`。

验证结果：

```text
pytest tests/test_onboarding.py           → 13 passed / 1 skipped（Windows chmod 无语义）
pytest（带 TRACERAG_TEST_DSN，全量）      → exit 0
ruff / mypy                               → 全绿（117 文件）
tracerag init --answers … --dry-run       → 生成内容正确，密钥打码，exit 0
tracerag init --dsn rag_test              → 写文件 + 迁移 ok；模型不可达时 exit 1 且给出原因
tracerag config check --skip-models       → 迁移/列/语料 [ok]，llm 缺 key 与 spec [warn]，exit 0
```

归档：随 PR #71 合入 main（2026-12-10）。
