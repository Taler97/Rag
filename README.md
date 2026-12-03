# RAG v1

[![CI](https://github.com/Taler97/Rag/actions/workflows/ci.yml/badge.svg)](https://github.com/Taler97/Rag/actions/workflows/ci.yml)

面向中文 / 英文文档的检索增强问答系统，目标是让每一层都**可回放、可归因、可评测**：请求留 trace，bad case 能定位到阶段，任何改动都有离线门槛和回滚点。

> 这是一个作品集项目，不是开箱即用的产品。评测数据、本地模型服务、部分 M2 功能目前不在仓库内，见 [已知缺口](#已知缺口)。

## 当前状态

| 里程碑 | 状态 | 证据 |
|---|---|---|
| M0 地基（配置、迁移、trace、任务队列） | 完成 | `pytest` 91 passed / 4 skipped |
| M1 检索与反馈 | 功能完成，质量门槛未达 | 33 文档 / 1001 chunk；hit@1 0.670、hit@5 0.900；验收线 hit@1 ≥ 0.75 |
| M2 闸门、生成、归因、日报告 | 代码闭环完成 | shadow / canary / 护栏 / 自动回滚 / APScheduler / 冷却 / 配置版本已接；运营退出标准待真实流量 |
| M3 控制器与语料增长 | 代码/部署验收基本完成 | 控制器、探针、蓝绿、动态面板；A 上 Eval 容器 24/7 健康，24h 长跑待观察 |

完整设计与实测记录见 [docs/development-guide.md](docs/development-guide.md)。

## 功能说明：M2 / M3

> M2 解决“改动怎么灰度、怎么发现变坏、怎么自动回滚”；M3 解决“闸门/预算怎么调、语料变多后怎么发现退化”。
> 两条线的默认开关都是关闭的，现有流量不受影响。

### M2：质量闭环

#### 1. Shadow 回放

作用：不服务真实流量，只用 `request_traces` 里已记录的候选集，比较“当前选择”和“替代排序”的 top-k 差异。

```powershell
rag shadow --limit 300 --top-k 8 --out bench/reports/shadow.json
```

效果：

| 数据 | 指标 | 当前 rerank | RRF |
|---|---|---:|---:|
| 300 条 benchmark trace | hit@1 | 0.670 | **0.683** |
| 300 条 benchmark trace | hit@5 | 0.900 | 0.900 |

300 条里 299 条 top8 顺序变化。注意：这是 benchmark trace，不是生产流量。

#### 2. Canary 分流

作用：按 `request_id + experiment_id` 稳定分桶，一小部分流量走 treatment，其余 control。

```yaml
canary:
  enabled: false
  experiment_id: ""
  ratio: 0.05
  treatment_rerank_fusion: rrf
```

- control：保持 `rerank_fusion: rerank`
- treatment：使用 `treatment_rerank_fusion`（默认 `rrf`）
- trace 记录 `arm` / `experiment_id`，迁移见 `migrations/0005_trace_arm.sql`

#### 3. 护栏与自动回滚

护栏只看 trace 里真实存在的指标：

| 护栏 | 来源 | 阈值 |
|---|---|---:|
| p95 延迟 | `latency_ms.total_ms` | 2000ms |
| 单次成本 | `cost_cny` | ¥0.03 |
| 回答率 | `answer` | ≥ 60% |

`ood_leak_rate`、`faithfulness`、`error_rate` 没有足够数据，明确列在 `skipped`，不伪造。

任一护栏越界：

```text
experiments.decision = rolled_back
experiments.rollback_version = 当前实验 config_version
```

API 下一次请求发现实验不是 `running`，自动回到 control。冒烟验证：treatment p95=5000ms → `rolled_back`。

#### 4. 定时任务与防振荡

Eval Worker 用 APScheduler：

| 任务 | 频率 | 作用 |
|---|---|---|
| `canary_tick` | 5 分钟 | 护栏检查、自动回滚 |
| `shadow_tick` | 6 小时 | 回放最近 500 条 trace |
| `controller_tick` | 6 小时 | 生成热参数建议 |

多副本用 PostgreSQL advisory lock 保证同一时刻只有一个 tick。

启动前还有三道检查：

- 同一参数 7 天冷却；
- 30 天回滚 2 次冻结转人审；
- 每周变更预算 `autopilot.max_changes_per_week`。

#### 5. 参数注册表与配置版本

```powershell
rag params seed
rag params list
rag config show
rag config create
rag config activate --version c-xxxx
rag config list
```

- `params` 记录 hot/warm 参数的范围、步长；
- `canary start` 先校验参数已注册、目标值在 min/max、落在 step 上；
- 实验的 `config_version` 指向 `config_versions`，作为回放/回滚锚点；
- 当前配置版本是审计锚点，API 仍从 YAML/env 加载，不做 DB 热切换。

#### 6. 显著性与控制器

- canary 的 answer_rate lift 用两个比例 z 检验，`p <= significance_alpha` 才 promoted，否则 inconclusive；
- 控制器只提案，不直接改配置：
  - p95 超限 → 降 `rerank_top_n`；
  - `retrieval/gold_not_*` 高 → 升 `recall_k` / `ef_search`；
  - `gate none` / `false_reject` 高 → 降 `gate.threshold`；
  - 平均成本超限 → 降 `context_budget`。

```powershell
rag autopilot propose
```

#### M2 推荐操作顺序

```powershell
# 1. 建参数与配置版本
rag params seed
rag config create

# 2. 建实验（会返回 experiment_id）
rag canary start --param retrieval.recall_k --from-value 50 --to-value 60

# 3. 把 experiment_id 填进配置并打开 canary（默认 false）
#    canary.enabled=true, canary.experiment_id=<id>, canary.ratio=0.05

# 4. 启动 worker
python -m rag.eval.worker

# 5. 随时手动检查
rag canary tick
rag autopilot propose
rag shadow --limit 300
```

**M2 默认值**：`canary.enabled=false`，不改变现有流量。
**M2 未完成**：真实流量下“两周至少 3 次自动变更”的运营退出标准。

### M3：闸门/预算控制器与语料增长

#### 1. 闸门/预算控制器

在 M2 控制器基础上补：

- `gate none` ≥ 0.20 或 `gate/false_reject` ≥ 0.02 → 建议降 `gate.threshold` 0.02（最低 0.45）；
- 平均单次成本超过护栏 → 建议降 `context_budget` 500（最低 4000）。

仍然只提案，是否进入 canary 由注册表、冷却、预算决定。

```powershell
rag autopilot propose
```

#### 2. 固定探针

`bench/datasets/probes_30.jsonl`：30 条 query + gold chunk。

```powershell
rag probe --queries bench/datasets/probes_30.jsonl --baseline bench/reports/probe_baseline_30.json --out bench/reports/probe_x3_30.json
```

判定规则：

- hit@1 下降 > 5pp；
- 或 p95 > baseline 的 1.5 倍。

满足任一即 `degraded`。

#### 3. 合成 ×3 演练

| 语料 | hit@1 | hit@5 | p95 | 判定 |
|---|---:|---:|---:|---|
| 33 文档 / 1001 chunk | 0.6333 | 0.9000 | 1363ms | baseline |
| 99 文档 / 3003 chunk（重复副本） | 0.0000 | 0.6333 | 1461ms | **degraded** |

探针正确报警。注意：这是重复副本的合成 ×3，不是新增真实文档；它验证的是报警链路，不代表真实语料语义退化。

#### 4. 入库后自动探针 + 阻断

```powershell
rag ingest-legacy --runs runs.jsonl --storage D:\legacy\storage --activate --probe-queries bench/datasets/probes_30.jsonl --probe-baseline bench/reports/probe_baseline_30.json --block-on-degraded
```

流程：

```text
入库 → 跑探针 → 与 baseline 比较
  → 正常：保留新增 doc
  → degraded + --block-on-degraded：删除本次新增 doc + 恢复之前的 active spec
```

限制：只能回滚本次新增 doc；如果覆盖已有 doc，旧版本无法用该机制恢复。`ingest-rgb` 也支持同一组参数。

#### M3 当前边界

动态面板：`uvicorn rag.eval.api:app --port 8083`，打开 `/v1/dashboard`，按 `dashboard.refresh_seconds` 自动刷新；`/v1/dashboard/data` 返回 JSON。

已完成：gate/context 控制器建议、30 条探针、合成 ×3、入库后探针阻断、静态/动态面板、蓝绿重建命令、冷变更升级建议、legacy 蓝绿演练（33/1001，promote=true）、RGB 蓝绿演练（100/1366，promote=true）、A 上 Eval 容器 24/7（restart unless-stopped + healthcheck）、部署后 5 分钟 soak（116/116 200，p95 88/157ms）。

未完成：

- 服务器 24/7 部署与 p95 验收。

## 架构

```text
Client ──> Gateway (Go) ──> Query (Python) ─┐
                       └──> Ingest (CLI)    ├──> PostgreSQL 16 + pgvector
                       └──> Eval / Autopilot┘
                                  │
                                  ▼
                     本地模型服务 :8770-8773
                Embedding / Rerank / NLI / LLM
```

- 在线链路：召回 → 精排 → 可答性闸门 → 带引用生成
- 离线链路：解析 → 父子块切分 → 子块向量化 → 同事务落库
- 闭环链路：trace → 抽样 → 归因 → 参数变更 → 灰度 → 采纳 / 回滚

## 快速开始

前置：Python 3.12、Docker（或可连的 pgvector 实例）、Git。跑本地模型服务另需 GPU 与约 10 GB 权重。

```powershell
# 1. 依赖
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"

# 2. 配置（config.yaml 与 .env 都不入库）
Copy-Item config.example.yaml config.yaml
Copy-Item .env.example .env

# 3. 数据库
docker compose up -d rag-postgres
.\.venv\Scripts\python.exe -m rag.cli migrate

# 4. 模型服务：见 docs/runbook.md#模型服务

# 5. 冒烟
.\.venv\Scripts\python.exe -m rag.cli config show
.\.venv\Scripts\python.exe -m rag.cli search "磷酸铁锂和三元锂怎么选？"
.\.venv\Scripts\python.exe -m pytest
```

没有数据库和模型服务时，`pytest` 仍应 **91 passed / 4 skipped**（跳过的是需要 `RAG_TEST_DSN` 的集成测试）。

也可以直接用统一入口：

```powershell
.\scripts\dev.ps1 setup     # 建 venv 并安装依赖
.\scripts\dev.ps1 migrate   # 执行迁移
.\scripts\dev.ps1 test      # 跑测试
.\scripts\dev.ps1 lint      # ruff + mypy
```

## 常用命令

| 命令 | 作用 |
|---|---|
| `rag config show` | 打印生效配置（DSN 已脱敏） |
| `rag migrate [--dry-run]` | 执行 `migrations/*.sql`，幂等 |
| `rag search "<query>" [--no-rerank] [--json]` | 检索证据 |
| `rag ingest-ir --ir <ir.json> [--source <pdf>] [--activate]` | 单份 IR 入库 |
| `rag ingest-legacy --runs runs.jsonl --storage <dir> [--activate]` | 批量导入旧项目 IR |
| `rag ingest-rgb --path <rgb.jsonl> [--limit N] [--activate]` | 导入 RGB 基准 |
| `rag eval-l1 --queries <queries.jsonl>` | L1 检索指标 |
| `rag eval-rgb --path <rgb.jsonl> [--llm-judge]` | RGB 检索 + 答案评测 |
| `rag oracle-rgb --rgb <rgb.jsonl>` | 金标上下文答案测试 |
| `rag eval-consistency --rgb <rgb.jsonl>` | 近重复冲突检测 |
| `rag eval-nli --rgb <rgb.jsonl>` | NLI / 规则 + NLI 冲突验证 |
| `rag shadow --limit 300` | 用 trace 候选集回放 RRF，不服务真实流量 |
| `rag canary start` / `rag canary tick` | 创建 canary 实验 / 手动跑一次护栏检查 |
| `rag params seed` / `rag params list` | 参数注册表初始化 / 查看 |
| `rag config show` / `create` / `activate` / `list` | 配置版本查看与激活 |
| `rag autopilot propose` | 查看热参数控制器建议 |
| `rag autopilot escalate` | 查看冷变更 campaign 建议 |
| `rag probe --queries bench/datasets/probes_30.jsonl` | 语料增长探针 |
| `rag dashboard --out bench/reports/dashboard.html` | 生成 M2/M3 单文件 HTML 面板 |
| `rag rebuild --target-dsn ... --runs ... --storage ...` | blue-green：新库入库 + 探针，不自动切线上 |
| `uvicorn rag.eval.api:app --port 8083` | 动态面板：`/v1/dashboard`，默认 10 秒刷新 |
| `rag ingest-legacy ... --probe-queries ... --block-on-degraded` | 入库后探针，退化则删新增 doc |
| `rag trace get <request_id>` | 查看单次请求链路 |
| `rag report daily` | 日报告与抽样 |
| `rag attribute --request-id <id> --gold <ids> --deep` | 单条 trace 失败归因（含反事实） |
| `rag jobs stats` / `rag jobs enqueue --kind eval` | 任务队列 |

## 目录结构

```text
src/rag/            # Python 业务代码（Query / Ingest / Eval 共用）
  core/             # 配置、契约、日志
  store/            # PostgreSQL 访问、迁移、任务队列
  providers/        # embedding / rerank / llm / nli 端口与适配器
  ingestion/        # 入库 pipeline、批量导入、RGB
  retrieval/        # 召回、精排、上下文装配
  answer/           # 闸门、生成、引用校验
  analysis/         # 近重复一致性、NLI
  eval/             # 数据集、指标、judge、归因、抽样
  api/              # Query HTTP / SSE
gateway/            # Go 网关（鉴权、限流、request_id、SSE 透传）
services/           # 本地模型服务（bge-m3 / qwen3-rerank / nli）
migrations/         # SQL 迁移
deploy/             # Dockerfile 与 Caddy
bench/              # 数据集、探针与评测报告
tests/              # pytest
docs/               # 设计与运行文档
```

## 文档

| 文档 | 回答什么 |
|---|---|
| [development-guide.md](docs/development-guide.md) | 为什么这样设计：架构、数据模型、评测门槛、调参闭环 |
| [runbook.md](docs/runbook.md) | 怎么跑起来：环境、数据库、模型服务、测试、常见报错 |
| [data.md](docs/data.md) | 用什么数据：资产清单、数据格式、缺失影响 |
| [adr/](docs/adr/README.md) | 为什么这样选：9 条架构决策记录 |

建议阅读顺序：README → runbook → data → 开发文档的「技术选型」（第 5 章）与「部署与运维」（第 13 章）→ `adr/`。模型对比与部署方式都在开发文档里，可直接分享。

## 协作

| 入口 | 内容 |
|---|---|
| [CONTRIBUTING.md](CONTRIBUTING.md) | 分支、commit、合并门禁、评测要求、数据与密钥规则 |
| [CODEOWNERS](.github/CODEOWNERS) | 分块评审范围（当前指向 @Taler97） |
| [ci.yml](.github/workflows/ci.yml) | ruff + mypy + pytest（带 pgvector）+ Go 测试 |
| [PR 模板](.github/pull_request_template.md) / [issue 模板](.github/ISSUE_TEMPLATE) | 统一描述与实验记录格式 |

要点：`main` 保持可运行；改动走分支 + PR，至少 1 人 approve 且 CI 全绿后合并；影响检索、生成、切分的 PR 必须附评测报告。

## 已知缺口

1. **默认配置指向的 `:8770` 模型服务不在本仓库**，它来自旧项目；仓库自带的是 `:8771` BGE-M3、`:8772` Qwen3-Reranker、`:8773` NLI。切换方式见 runbook。
2. **评测原始数据不在仓库**：33 份语料、300 条机器 query、RGB 100 条在外部目录（可向维护者获取），`bench/datasets/` 只有 3 条格式样例；评测报告已入库。
3. **Ingest HTTP 上传未实现**：`POST /v1/documents` 仍返回 501，入库走 CLI。
4. **M2 代码闭环完成，运营退出标准未达**：两周内 ≥3 次自动变更需要真实流量；当前默认 `canary.enabled=false`。
5. **CODEOWNERS 目前只有一位维护者**，第二位加入后按模块拆分；`main` 分支保护需在仓库设置里手动开启。
6. **模型服务依赖未锁定**：`services/` 下没有 requirements，需要现成的 torch + transformers 环境。
7. **长期部署是本地模型，云端仅作基线校准**：见 ADR-0010；默认配置仍是本地 `:8770`，不要把它误认为生产可用。
8. **本地 rerank 仍是主要质量缺口**：纯 rerank hit@1 0.667，dense+rerank RRF 提到 0.687（shadow 300 条 0.683），云端 qwen3-rerank 0.763；gate 层 RRF 差异 bootstrap CI 跨 0，默认仍 `rerank_fusion: rerank`。报告见 `bench/reports/rerank_hybrid_300.json`、`bench/reports/shadow_rrf_300.json`。
9. **NLI 已接入 claim 支持，但不能当判分器**：aggregate support AUC 0.702，条件支持 AUC 0.343（反向）；默认 `nli.online: false`，只作解释/复核辅助。见 `bench/reports/rgb_nli_support_100.json`。
10. **scope 方案已回退**：规则 frame 在 300 条真实 query 上覆盖率 0%，spaCy `zh_core_web_sm` 也只有 9.3%，两边可解析 0/300；代码、数据集与相关报告已移除，保留负结果记录。
11. **gate / query rewrite 实验均未采用**：scope-aware、facet-aware 的 formal 均变差，query rewrite 的 hit@1 不变；汇总见 `bench/reports/negative_experiments_2026-12-02.json`。
12. **M3 未完成**：24 小时长跑与外部告警尚未做；A 上 `rag-eval` 容器已 healthy（127.0.0.1:8083），5 分钟部署 soak 已通过。
