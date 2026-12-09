# 能答与能拒

> 目标：回答之前先判断“资料够不够”，不够就明确拒答，而不是让生成模型编。
> 对应代码：`src/tracerag/answer/gate.py`、`src/tracerag/api/app.py`。

## 1. 判决契约

闸门不是给一个 0–1 的分数，而是输出结构化判决：

```json
{
  "decision": "partial",
  "confidence": 0.72,
  "required": ["钝化膜不均匀性的表现", "与枝晶成核的关系", "抑制策略"],
  "covered": ["钝化膜不均匀性的表现", "与枝晶成核的关系"],
  "missing": ["抑制策略"],
  "conflict": false,
  "conflict_pairs": [],
  "degraded": false
}
```

| 字段 | 含义 |
|---|---|
| `decision` | `full` / `partial` / `none` |
| `required` | 判定器认为回答该问题需要覆盖的要素 |
| `covered` | 现有证据能覆盖的要素 |
| `missing` | 没覆盖的要素；`partial` 时**应非空**（判定器漏填时保留 `partial`，不据此拒答） |
| `conflict` | 证据之间是否矛盾；`conflict_pairs` 指向冲突的候选 |
| `degraded` | 判定器不可用；表示“无意见”，不是“不可答” |

## 2. 三态语义

| 判决 | 行为 | 生成模型 |
|---|---|---|
| `full` | 正常生成，引用全部证据 | 调用 |
| `partial` | 生成时明确标注“证据只覆盖部分内容”，并列出缺口（如有） | 调用 |
| `none` | 直接返回固定拒答语 `根据当前资料无法回答这个问题。` | **不调用** |

`none` 的路径不产生 token 成本，也不会有幻觉；trace 仍会记录候选和判决，便于事后复盘。

## 3. 策略层

判决之上还有一层策略（`GatePolicy`），由 `gate.*` 配置控制：

| 配置 | 默认 | 作用 |
|---|---|---|
| `response_mode` | `balanced` | `strict`：`partial` 也拒答；`balanced`：回答并标注缺口；`helpful`：保留给退避回答 |
| `partial_min_coverage` | `0.0` | `partial` 的覆盖率下限，低于它降级为 `none` |
| `refuse_on_conflict` | `false` | 证据冲突时是否直接拒答 |
| `degraded_action` | `answer` | 判定器不可用时：`answer`（退避回答）或 `refuse`（保守拒答） |
| `evidence_max_items` | `8` | 送进判定的证据条数上限 |
| `evidence_budget_tokens` | `3000` | 送进判定的证据预算 |

策略层还做一致性校验：`partial` 但 `missing` 为空 → 保留 `partial`（生成时提示只覆盖部分），不再据此拒答；`degraded` 且策略要求拒答 → 转 `none` 并写入原因。

## 4. 在请求链路中的位置

```text
检索 → 精排 → 组装上下文 → 闸门 → full/partial: 生成 → 引用校验 → 写 trace
                              └─ none: 固定拒答 ─────────────→ 写 trace
```

闸门只看**本次检索到的证据**，不读会话历史，也不读 gold。gold 只用于离线衡量“判得准不准”。

## 5. 如何衡量

- 数据集：L2 315 条（100 人工 + 217 合成，去重后 315；正例 169 / 负例 146）。
- 指标：`AUC`（三态序数）、`accept_rate`（正例被判可答的比例）、`leak_rate`（负例被硬答的比例）。
- 修正标签后的基线：`AUC 0.9088 / 接受率 85.8% / 漏过率 8.2%`。
- 命令：`tracerag eval-l2 --dataset <jsonl> --out <json>`；策略重放用 `tracerag eval-gate --report <json> --sweep`。

指标只适合同集比较，不代表线上分布；分桶样本量小时 CI 会很宽。

## 6. 常见取舍

- **怕乱答**：提高 `partial_min_coverage`（如 0.6），漏过率下降、接受率略降；
- **怕误拒**：保持 0.0，或改 `strict → balanced`；
- **判定器不稳定**：先看 `degraded` 比例，再决定 `degraded_action`；
- **冲突多**：打开 `refuse_on_conflict` 只解决表面，根因通常是语料版本不一致。

## 相关文档

- [trace.md](trace.md)：判决在 trace 里长什么样；
- [gold.md](gold.md)：gold 如何用于评估闸门；
- [evaluation.md](evaluation.md)：指标与命令。
