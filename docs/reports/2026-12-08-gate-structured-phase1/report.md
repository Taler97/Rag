# 2026-12-08 可答性闸门 Phase 1：结构化判定与策略层

> 日期：2026-12-08　｜　分支：`feat/answerability-gate`
> 范围：`answer/gate.py`、`core/contracts.py`、`core/config.py`、`api/app.py`、`cli.py`
> 结论：结构化判定能提高 AUC/接受率，但当前策略在“漏过”和“formal 误拒”之间没有免费午餐；覆盖率阈值还没有完成离线 sweep，暂不启用。

## 0. 一句话

把闸门从“full/partial/none + confidence 阈值”改成“要素核对 + decision + 策略层”，并跑了 315 条 L2。结构化判定让 AUC 从 **0.8866 升到 0.9305**，但漏过从 **14.2% 升到 17.7%**；加覆盖率过滤后漏过降到 **8.5%**，但 formal 接受率从 **66.7% 掉到 33.3%**。目前没有一版全面胜出。

## 1. 改了什么

### 1.1 结构化判定

`judge_answerability()` 的新输出：

```json
{
  "decision": "full|partial|none",
  "required": ["回答所需的要素"],
  "covered": [{"fact": "要素", "evidence": [1, 2]}],
  "missing": ["缺少的要素"],
  "conflict": {"present": false, "pairs": []}
}
```

变化：

- `decision` 是主信号，不再用 `confidence` 当概率阈值；
- `confidence` 只保留为 telemetry（旧调用传 `threshold` 也不再生效）；
- 判定器失败 → `partial + degraded=True`，不再静默当“部分可答”；
- 输出 `required / covered / missing`，为后续覆盖率策略留数据；
- 输出 `conflict` / `conflict_pairs`，冲突题可以显式策略处理。

### 1.2 证据窗口

旧实现：前 5 条 × 每块 1400 字符。

新实现：

- 默认 **8 条**；
- 总预算 **3000 token**（不是每块 2500）；
- 子块优先，父块只在剩余预算内补充；
- 所有条目都有机会进入判定，不再硬编码截断到 5 条。

### 1.3 策略层

新增 `GatePolicy`：

| 配置 | 作用 |
|---|---|
| `response_mode=strict` | `partial` 也拒答 |
| `response_mode=balanced` | `partial` 回答并标注（默认） |
| `response_mode=helpful` | 保留给退避回答 |
| `refuse_on_conflict` | 证据冲突时拒答 |
| `degraded_action` | judge 不可用时放行还是拒答 |
| `partial_min_coverage` | `partial` 的要素覆盖率低于该值就拒答（默认 0，先关闭） |

配置新增字段在 `GateConfig` 和 `config.example.yaml`。

### 1.4 契约

`GateDecision` 新增：

- `required_facts`
- `conflict`
- `conflict_pairs`
- `degraded`

旧字段 `verdict/confidence/covered_facts/missing_facts` 保留，API 兼容。

## 2. 实测（315 条 L2，全云）

| 方案 | AUC | 接受率 | 漏过率 | formal 接受 | formal 漏过 |
|---|---:|---:|---:|---:|---:|
| 旧闸门（baseline） | 0.8866 | 0.8506 | **0.1418** | **0.6667** | 0.0952 |
| 结构化 + balanced（v2） | **0.9305** | **0.9195** | 0.1773 | 0.6667 | 0.2381 |
| 结构化 + 收紧 partial + 覆盖 0.5（v3） | 0.8833 | 0.8103 | **0.0851** | 0.3333 | 0.1429 |

分桶（v3）：

| 子集 | AUC | 接受 | 漏过 |
|---|---:|---:|---:|
| all | 0.8833 | 0.8103 | 0.0851 |
| formal | 0.5952 | 0.3333 | 0.1429 |
| domain_out | 0.9310 | 1.000 | 0.1034 |
| synth_neg_easy | — | 0.000 | 0.0714 |
| synth_neg_hard | — | 0.000 | 0.000 |

## 3. 怎么读

1. **结构化判定本身是有效的**：AUC 从 0.8866 到 0.9305，说明“拆要素再核对”比“直接给三分类”更能区分。
2. **但它更愿意答**：balanced 下接受率 91.95%，漏过 17.73%；比旧闸门更“敢答”。
3. **收紧 partial 能降漏过**：覆盖 0.5 + 更严格的 partial 定义，漏过降到 8.51%，但 formal 接受率崩到 33.33%。
4. **formal 仍是洼地**：9 条能答题里只有 3 条被回答；21 条不能答题里还有 3 条被回答。两边都不够。
5. **没有免费午餐**：目前没有一版同时做到“formal 接受 ≥66.7% + leak ≤9.5%”。要选工作点，需要产品定误拒/误答的相对成本。

## 4. 没完成的部分

原本要跑“raw decision + 离线策略 sweep”（不重跑 LLM，只改 `partial_min_coverage`/strict），但阿里云账户再次欠费：

```text
HTTP 400 Arrearage / overdue-payment
```

315 条里 293 条失败，`l2_315_v4_raw.json` 不可用。因此：

- 没有完成 0 / 0.2 / 0.3 / 0.4 / 0.5 / strict 的完整 sweep；
- 没有把 `partial_min_coverage` 设成 0.5 作为默认；
- 默认仍是 `partial_min_coverage=0.0`（关闭覆盖率过滤），等额度恢复后重跑。

## 5. 验证

```text
pytest（全量）  131 passed, 5 skipped
ruff            All checks passed
mypy            Success: no issues found
```

## 6. 产物

- v2（结构化 + balanced）：`.local/baseline-v2/cloud/l2_315_v2.json`
- v3（收紧 partial + 覆盖 0.5）：`.local/baseline-v2/cloud/l2_315_v3.json`
- v4（raw，失败）：`.local/baseline-v2/cloud/l2_315_v4_raw.json`
- 代码：`src/tracerag/answer/gate.py`、`core/contracts.py`、`core/config.py`、`api/app.py`、`cli.py`
- 测试：`tests/test_answer.py`、`tests/test_l2_eval.py`

## 7. 下一步

1. 恢复阿里云额度，重跑一次 315 条，保留 `raw_decision`；
2. 离线 sweep `partial_min_coverage` 与 strict/balanced，选一个 formal 可接受的工作点；
3. 把 sweep 做成 `eval-gate` 命令，不重跑 LLM；
4. 选好策略后再跑 L3，看答案质量和冲突处理是否退化。

**当前状态：Phase 1 代码完成，但策略未定稿；不把 v2/v3 的数字当最终方案，也不合并到 `main`。**
