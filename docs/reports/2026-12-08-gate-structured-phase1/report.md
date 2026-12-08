# 2026-12-08 可答性闸门 Phase 1：结构化判定与策略层

> 日期：2026-12-08　｜　分支：`feat/answerability-gate`
> 范围：`answer/gate.py`、`core/contracts.py`、`core/config.py`、`api/app.py`、`cli.py`
> 结论：结构化判定能提高 AUC/接受率，但当前策略在“漏过”和“formal 误拒”之间没有免费午餐；覆盖率阈值还没有完成离线 sweep，暂不启用。

> **更正（2026-12-09）**：人工复核后，g0001/g0002/g0003/g0006/g0019 这 5 条 formal 正例改为 `unanswerable`。按修正标签重算：旧闸门 `all 0.8935 / 0.8639 / 0.1507`，当前结构化 v5 `all 0.9088 / 0.8580 / 0.0822`；formal 正例只剩 4 条，旧闸门和新闸门都全部回答，formal leak 从 0.1538 降到 0.1154。下面表格里的旧标签数字保留作历史，不要和新数字混用。

## 0. 一句话

把闸门从“full/partial/none + confidence 阈值”改成“要素核对 + decision + 策略层”，并跑了 315 条 L2。当前代码（收紧 partial、覆盖率过滤关闭）是 **AUC 0.8951 / 接受 0.8333 / 漏过 0.0851**；formal 只有 **0.4444 接受 / 0.1429 漏过**。离线 sweep 到覆盖率 0.6 能把漏过压到 **0.0567**，但 formal 接受率仍是 **0.4444**——没有一版同时满足“formal 接受不降 + 漏过下降”。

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
| **当前代码 v5（raw，过滤 0）** | 0.8951 | 0.8333 | 0.0851 | 0.4444 | 0.1429 |
| v5 + 覆盖率 0.6（离线重放） | 0.8965 | 0.8276 | **0.0567** | 0.4444 | 0.0476 |

分桶（当前 v5）：

| 子集 | AUC | 接受 | 漏过 |
|---|---:|---:|---:|
| all | 0.8951 | 0.8333 | 0.0851 |
| formal | 0.6587 | 0.4444 | 0.1429 |
| domain_out | 0.9310 | 1.000 | 0.1034 |
| synth_neg_easy | — | 0.000 | 0.0714 |
| synth_neg_hard | — | 0.000 | 0.000 |

## 3. 怎么读

1. **结构化判定能提升区分度**：v2 的 AUC 到 0.9305，但代价是更愿意答（leak 17.73%）。
2. **收紧 partial 能压漏过**：v5 当前代码 leak 8.51%，覆盖率 0.6 时 5.67%；但 formal 接受率一直只有 44.44%。
3. **formal 洼地不是策略能单独修的**：9 条能答题里，5 条被 raw judge 判成 none（例如“正极材料能量密度提升的主要技术路线与瓶颈”）；这些题的标签本身可能偏乐观，或者需要跨段推理。
4. **没有免费午餐**：目前没有一版同时做到“formal 接受 ≥66.7% + leak ≤9.5%”。要选工作点，需要先确认 formal 的 9 条正例是否真的可答。

## 4. 离线 sweep（`eval-gate`）

新增 `eval-gate`：用已有 raw decision 重放策略，不重跑 LLM。

```powershell
python -m tracerag.cli eval-gate `
  --report .local/baseline-v2/cloud/l2_315_v5_raw.json `
  --sweep `
  --out .local/baseline-v2/cloud/gate_sweep_v5.json
```

| 覆盖率阈值 | all AUC | all 接受 | all 漏过 | formal 接受 | formal 漏过 |
|---:|---:|---:|---:|---:|---:|
| 0.0 | 0.8951 | 0.8333 | 0.0851 | 0.4444 | 0.1429 |
| 0.2 | 0.8923 | 0.8276 | 0.0851 | 0.4444 | 0.1429 |
| 0.3 | 0.8923 | 0.8276 | 0.0851 | 0.4444 | 0.1429 |
| 0.4 | 0.8933 | 0.8276 | 0.0780 | 0.4444 | 0.1429 |
| 0.5 | 0.8933 | 0.8276 | 0.0780 | 0.4444 | 0.1429 |
| 0.6 | **0.8965** | 0.8276 | **0.0567** | 0.4444 | **0.0476** |

覆盖率阈值主要压的是负例里的 partial；formal 的 5 条正例 raw decision 已经是 none，策略层救不回来。所以下一步不是继续扫阈值，而是复核这 5 条到底该不该算“能答”。

> v4 raw 跑批曾因阿里云 `Arrearage` 中断（293/315 失败）；v5 在额度恢复后重跑成功。

## 5. 验证

```text
pytest（全量）  133 passed, 5 skipped
ruff            All checks passed
mypy            Success: no issues found
```

## 6. 产物

- v2（结构化 + balanced）：`.local/baseline-v2/cloud/l2_315_v2.json`
- v3（收紧 partial + 覆盖 0.5）：`.local/baseline-v2/cloud/l2_315_v3.json`
- v5（raw，当前代码）：`.local/baseline-v2/cloud/l2_315_v5_raw.json`
- sweep：`.local/baseline-v2/cloud/gate_sweep_v5.json`
- 代码：`src/tracerag/answer/gate.py`、`core/contracts.py`、`core/config.py`、`api/app.py`、`cli.py`
- 测试：`tests/test_answer.py`、`tests/test_l2_eval.py`

## 7. 下一步

1. **人工复核 formal 的 9 条正例**：5 条被 raw judge 判 none，先确认标签和证据是否真的支持；
2. 复核后再决定 `partial_min_coverage`：目前 0.6 只在负例上有效，formal 没改善；
3. 选好策略后跑 L3，看答案质量和冲突处理是否退化；
4. 如果 formal 标签确实不合理，先修考卷，不要为了 9 条题调 prompt。

**当前状态：Phase 1 代码完成，`eval-gate` 已可用；策略未定稿，不合并到 `main`。**

## 8. 2026-12-09 标签修正后的重算（当前有效口径）

人工复核结果（详见 [标签修正报告](../2026-12-09-label-correction/report.md)）：

- g0001 / g0002 / g0003 / g0006：`partial → unanswerable`；
- g0019：`answerable → unanswerable`（证据只讨论“合金类负极”，没有单列硅基）；
- g0014 / g0017 / g0024 / g0028：维持原标签。

修正后 formal 只剩 **4 条正例 / 26 条负例**。用 v5 raw decision 直接重算（不重跑 LLM）：

| 方案 | all AUC | all 接受 | all 漏过 | formal 接受 | formal 漏过 |
|---|---:|---:|---:|---:|---:|
| 旧闸门 + 修正标签 | 0.8935 | 0.8639 | 0.1507 | 1.0000（4/4） | 0.1538 |
| 结构化 v5 + 修正标签 | **0.9088** | 0.8580 | **0.0822** | 1.0000（4/4） | **0.1154** |

这才是当前有效的比较：结构化闸门在修正标签上 **AUC +1.53pp、漏过 −6.85pp**，接受率几乎不变；之前“formal 接受 44.4%”是标签错误造成的，不是闸门退化。
