# 提案：废弃成本判定（不做计价、不做熔断）

> 状态：**待批准**
> 日期：2026-12-10
> 决策：方案 A —— **不引入计价，也不保留金额熔断**；删除依赖成本的判定与展示。
> 取代：本文件上一版（"成本记账：usage 归一 + 价格快照 + 预算降级"），已放弃。

---

## 0. 决策摘要

1. **不做计价**：不维护厂商价目表，不把 `usage` 换算成钱。
2. **不做金额熔断**：删掉"当日花费 ≥ 预算就拒绝"这条路径。
3. **删掉所有"读成本做决策/展示"的地方**，避免出现永远通过的假护栏。
4. **保留 DB 列与 API 字段**（`cost_cny` 继续写 0），只为兼容已部署的 demo BFF；它们不再参与任何判定。
5. **公共 demo 的全局兜底改为运维手段**：在厂商控制台设账户消费上限，不在代码里做。

### 为什么不做

| 理由 | 说明 |
|---|---|
| 价格是会变的数据 | 每个厂商、每个型号、每次调价都要维护一张表；维护成本高于收益 |
| 收益场景很窄 | 只有一个公开 demo + 一个 autopilot 护栏；客户部署是私有化，成本由客户自己掌握 |
| 精度本来就不可信 | 厂商有缓存、赠送额度、合同折扣，估算永远对不上账单，做决定反而危险 |
| 假 0 比没有更糟 | 现在的"0 元"让护栏静默通过；删掉判定比留着假数字诚实 |

---

## 1. 现状（为什么这是个真问题）

`request_traces.cost_cny` 与 `demo_usage_daily.cost_cny` 恒为 `0.000000`（已核对线上 29 条 trace），导致三处判定事实上失效：

| 位置 | 行为 | 后果 |
|---|---|---|
| `eval/guardrails.py` `cost_per_query_cny` | `0 ≤ 0.03` → 永远 `ok=True` | 护栏报告里有一个永远通过的项 |
| `eval/controllers.py` | `avg_cost > cost_max` 永不成立 | 不会提出"降上下文预算"的建议 |
| `demosite/quota.py` | `spent >= daily_budget_cny` 永不成立 | "全站每日 50 元"是纸面配置 |

这三个不是"没生效"，是**看起来生效**——比缺失更危险。

---

## 2. 范围

### 做

| # | 改动 | 文件 |
|---|---|---|
| A1 | 删掉护栏里的成本检查 | `src/tracerag/eval/guardrails.py` |
| A2 | 删掉 autopilot 里基于成本的提案分支 | `src/tracerag/eval/controllers.py` |
| A3 | 删掉 `GuardrailConfig.cost_per_query_max_cny` | `src/tracerag/core/config.py`、`config.example.yaml` |
| A4 | 面板去掉"平均成本" | `src/tracerag/eval/dashboard.py` |
| A5 | 删掉 `reserve()` 里的预算分支；`daily_budget_cny` 标记废弃并忽略 | `src/tracerag/demosite/quota.py` |
| A6 | `settle()` 不再累加成本（`add_cost` 不再被调用） | `src/tracerag/demosite/quota.py` |
| A7 | 调整受影响的单测 | `tests/test_demo_quota.py` 等 |
| A8 | 更新文档 | `docs/development-guide.md`、本文 |

### 不做

- 不改 `request_traces` / `demo_usage_daily` / `demo_asks` 的表结构（不删列、不改可空）；
- 不改 `api/app.py` 的成本计算与 `cost_cny` 响应字段（写 0，不再被读取）；
- 不改部署（已注入的 `DEMO_DAILY_BUDGET_CNY` 会被忽略，无需改 compose）；
- 不做 `usage` 记录（`usage jsonb` 那一版方案整体不做）。

### 兼容性约束（关键）

`demo/` 不在仓库里（gitignored），但 A 机上的 BFF 仍是：

```python
QuotaPolicy(daily_asks=DAILY_ASKS, daily_budget_cny=DAILY_BUDGET_CNY)
```

因此 **`QuotaPolicy.daily_budget_cny` 字段必须保留**（默认值 + 明确废弃注释），否则下次重建镜像时 BFF 直接启动失败。同理 `QuotaDecision.spent_cny` 保留（恒 0）。

---

## 3. 具体行为变化

| 场景 | 改前 | 改后 |
|---|---|---|
| 普通用户第 11 次提问 | 429 `quota_exhausted` | 不变 |
| 全站当日花费超预算 | 永远不会发生 | 概念不存在 |
| 护栏报告 | 3 项（含永远通过的 cost） | 2 项（p95、回答率） |
| autopilot 建议 | 可能含"降上下文预算" | 不再产生该建议 |
| 面板 | 显示"平均成本 ¥0" | 不显示成本行 |
| `QueryResponse.cost_cny` | 0 | 0（不变，字段保留） |

---

## 4. 验证

| # | 验证 | 方式 | 通过标准 |
|---|---|---|---|
| V1 | 护栏 | 单测 | 报告只含 `p95_retrieval_ms`、`answer_rate`；无 cost 项 |
| V2 | autopilot | 单测 | `propose_controllers` 不再产生 `retrieval.context_budget` 的成本建议 |
| V3 | 配额 | 单测 | 第 N+1 次 429；`daily_budget_cny` 传入任意值不影响结果 |
| V4 | 兼容 | 本地起 demo（桩上游） | BFF 用 `QuotaPolicy(daily_budget_cny=50)` 正常启动 |
| V5 | 面板 | 导出 dashboard.html | 无"平均成本" |
| V6 | 回归 | `pytest` / `ruff` / `mypy` | 全绿 |
| V7 | 无副作用 | L1 300 冒烟 | 检索指标不变（本次不碰检索路径） |

---

## 5. 风险与回滚

| 风险 | 影响 | 处置 |
|---|---|---|
| 公开 demo 失去全局上限 | 被批量注册刷额度 | **写进交付说明**；在 SF 控制台设账户消费上限（运维 5 分钟）；保留每人每日 10 次 |
| 删除 `cost_per_query_max_cny` | 旧 YAML 里还有该键 | `extra="ignore"` 已允许，不会报错 |
| 删除预算分支 | 已部署的 `DEMO_DAILY_BUDGET_CNY` 被忽略 | 无害；下次部署时可清理 |
| 字段保留但恒 0 | 后来人误读 | 文档与代码注释明确"未计价" |

**回滚**：纯代码改动，无迁移；revert 提交 + 重建镜像即可，数据无影响。

---

## 6. 预估

| 项 | 人日 |
|---|---|
| A1–A4（护栏/控制器/配置/面板） | 0.25 |
| A5–A6（配额与记账调用） | 0.15 |
| A7（测试调整） | 0.15 |
| A8（文档） | 0.05 |
| **合计** | **约 0.5** |

---

## 7. 完成与归档

### 完成判据

1. 第 4 节 V1–V7 全绿，证据附 PR；
2. 全仓库 `grep -r "cost_per_query_max_cny\|daily_budget_cny" src/` 只剩废弃声明；
3. 面板无成本行，护栏报告只剩 2 项。

### 归档动作

- [ ] 本文状态改为 `已完成（YYYY-MM-DD）`，附实施 PR 编号；
- [ ] `CHANGELOG.md`「未发布」记录：删除成本判定，说明"不做计价"的理由；
- [ ] 文件移到 `docs/archive/proposal-cost-accounting.md`，`docs/README.md` 索引标注「已归档」；
- [ ] 在 `docs/runbook.md` 补一条：成本字段恒 0，不要用它做任何判断；
- [ ] 关闭对应 issue（若已开）。

> 归档不是删除：留下的目的是回答「当初为什么不做成本护栏」。

---

## 附录：被放弃的方案（C）

原方案是"usage 归一 + 价格快照 + `budget_mode=cny/requests/off`"，约 2 人日，设计要点：

- `usage` 由 provider 适配器归一（SF 的 embedding 在 `usage.prompt_tokens`，rerank 在 `meta.billed_units.input_tokens`）；
- 价格按 `(provider, model, unit, effective_from)` 配置，调价只追加；
- 没配价格时 `cost = NULL` 而非 0；
- trace 存 `usage` + `price` 快照，历史可复算。

放弃原因见第 0 节。若将来出现"按量计费的商业合同"或"多租户成本分摊"，再从此附录重启，而不是从头设计。
