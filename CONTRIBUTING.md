# 协作规范

> 目标：两个人并行改同一个仓库时，`main` 始终可运行、每个改动可追溯、质量不靠口头保证。

## 1. 基本流程

```text
Issue（说明要做什么）→ 分支 → 提交 → PR → 评审 → 合并
```

1. 先建 issue。小改动（错别字、单行修复）可以跳过，但涉及检索、生成、切分、迁移、参数默认值的改动必须有 issue。
2. 从最新 `main` 拉分支，不要直接在 `main` 上提交。
3. PR 描述里写清"改了什么、为什么、怎么验证"，关联 issue。
4. 至少 1 人 approve，CI 全绿后才能合并；合并用 squash，保持历史线性。

## 2. 分支命名

| 前缀 | 用途 | 示例 |
|---|---|---|
| `feat/` | 新功能 | `feat/rrf-fusion` |
| `fix/` | 修 bug | `fix/gate-threshold-rollback` |
| `refactor/` | 不改行为的重构 | `refactor/retrieval-ports` |
| `docs/` | 文档 | `docs/deploy-runbook` |
| `test/` | 测试 | `test/counterfactual-eval` |
| `exp/` | 实验性改动，允许不合入 | `exp/qwen3-reranker-ab` |

分支生命周期尽量 ≤ 3 天；超过就拆小或先合一部分。

## 3. 提交信息

遵循 Conventional Commits：

```text
<type>(<scope>): <subject>

<body 可选：为什么这么做>
```

- type：`feat` / `fix` / `docs` / `refactor` / `test` / `chore` / `perf`
- scope：`retrieval` / `answer` / `ingest` / `eval` / `gateway` / `db` / `deploy`
- 一次提交只做一件事；不要顺手格式化整个文件。

示例：

```text
fix(gate): 闸门阈值回滚后恢复上一版配置

rollback 只写了 config_versions 状态，没有把 active 指回父版本，
导致回滚后仍在使用新阈值。改为在同一事务里切换 active。
```

## 4. 合并门禁

CI 会跑：

| 检查 | 命令 | 要求 |
|---|---|---|
| Lint | `ruff check src tests` | 零告警 |
| 类型 | `mypy` | 零错误 |
| 测试 | `pytest` | 全绿（CI 带 PostgreSQL，集成测试不跳过） |
| 网关 | `go vet ./...` + `go test ./...` | 全绿 |

本地等价命令：

```powershell
.\scripts\dev.ps1 lint
.\scripts\dev.ps1 test
```

## 5. 什么改动必须附评测报告

只要改动影响"检索到什么、排成什么顺序、答成什么样"，就必须在 PR 里贴报告，否则不合并：

- 召回深度、RRF 权重、rerank 模型或 `rerank_top_n`
- 切分参数、父子块策略、contextual header
- embedding 模型 / 维度 / 前缀
- 闸门 prompt、阈值、上下文预算
- 生成 prompt、模型、温度
- 引用校验规则

报告至少包含：

| 项 | 要求 |
|---|---|
| 数据集 | 名称与版本（如 `rgb_zh_fact@100`） |
| 配置版本 | `config_version` |
| 索引版本 | `index_version` |
| 指标对比 | 改动前后同一数据集的关键指标（hit@k、MRR、faithfulness、gate AUC 等） |
| 结论 | 提升 / 持平 / 退化；退化必须说明是否可接受 |
| 报告文件 | 提交到 `bench/reports/`，PR 里给路径 |

只跑一个样例 query 不算验证；只报平均值不报分组也不算。

### 5.1 通用性红线（不为单一语料特调）

以下做法一律不接受，PR 直接拒：

- 为某一类语料（论文 / 合同 / FAQ / …）维护语义黑名单、固定表述排除、参考文献或短块过滤，并让它进入默认路径；
- 按语料类型写分支（`if paper` / `if contract`），或用“这个场景就是这样”解释默认值；
- 把在单份语料上调好的阈值、权重、prompt 片段写成全局默认；
- 只在单份语料上验证就宣称“提升”。

允许的做法：

- 结构 / 协议层面的通用规则（页、标题层级、页眉页脚作为版式角色），默认中性、可配置；
- 显式、默认关闭、由部署方选择的配置（不是代码里的语料画像）；
- 用评测集做校准（校准是测量，不是把语料写进产品）。

评审必须问：**换一种语料，这条规则会不会在没人注意时继续生效？** 如果是，且理由不是结构 / 协议层面的通用事实，就不进默认路径。相关评测至少覆盖两类语料形态（分页正文 + 非分页 / 表格）；只在单一语料上成立的改动不得进默认路径。

## 6. 代码约定

- 业务层只依赖 `src/tracerag/providers/*/base.py` 定义的端口，不直接调用厂商 SDK。
- 配置统一走 `tracerag.core.config.Settings`，不新增散落的 `os.getenv`。
- 迁移只增不改：已合并的 `migrations/*.sql` 不得修改，变更写新文件。
- 新增热参数必须同时登记到 `param_registry` 的默认值与护栏。
- 不要提交临时脚本；诊断代码放 `scripts/` 并在 PR 里说明用途，用完删除。
- 注释只解释"为什么"，不复述代码。

## 7. 数据、模型与密钥

- 原始语料、模型权重、`.env`、`config.yaml` 不入库。
- 评测报告与小型格式样例入库；大文件走私有 Release 或对象存储，仓库只留校验和与获取方法。
- 密钥各自申请，不通过聊天或代码传递；本地 `.env` 自己维护。
- 日志与评测报告里不得出现密钥、完整 DSN、服务器凭据。

## 8. 评审分工

见 [.github/CODEOWNERS](.github/CODEOWNERS)。

- 默认：至少 1 人 approve。
- 以下改动需要双方都同意：`migrations/`、`src/tracerag/providers/`、参数默认值、`docs/adr/`、部署配置。
- 评审只看三件事：**行为是否符合描述、边界是否覆盖、验证是否可信**。风格问题交给 ruff。

## 9. 文档纪律

- 改行为必须同步文档：跑法改 `docs/runbook.md`，数据改 `docs/data.md`。
- 做决策写 ADR（`docs/adr/`）：背景、选项、结论、代价。改主意时新增 ADR 作废旧的，不删除历史。
- 实验记录用 experiment issue 模板，保留假设与结论，失败也记录。

## 10. 节奏

- 每周一次 15 分钟同步：本周各自改哪块、有没有交叉文件。
- `main` 坏了由最近一次合并的人负责修复，优先于新功能。
- 长时间不合并的 `exp/` 分支要么转正，要么关闭并写结论。
