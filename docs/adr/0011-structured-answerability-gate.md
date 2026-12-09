# ADR-0011: 结构化可答性判定与策略层

- 状态：已采纳（扩展 ADR-0003；替代其 v1 阈值判决）
- 日期：2026-12-09

## 背景

ADR-0003 把闸门从检索分数里独立出来：v1 输出 `verdict + confidence`，再用 `confidence < threshold` 把 `full` 降成 `partial`。这个方案在 qwen-plus 上还能用，换到 hybrid 栈的 32B judge 后失效：

- L2 315（修正标签）上旧闸门 AUC `0.8810` / 接受 `0.9231` / 漏过 `0.4589`；
- 146 条负例里 67 条被判可答，其中 66 条是 `partial`；
- `partial` 不会被降成 `none`，所以检索越好它越敢答；
- `threshold` 是置信度阈值，不是覆盖度信号，跨 judge 模型不可比。

同时 L3 100 暴露了反向问题：判定器偶尔给 `partial` 却不填 `missing`；旧策略把“`partial` + 空 `missing`”直接升级成 `none`，导致 19/100 被误拒，L3 准确率从 `0.78` 掉到 `0.65`。

## 决策

1. 闸门输出结构化判决：`decision` / `required` / `covered` / `missing` / `conflict` / `degraded`；`confidence` 只作 telemetry，不参与决策。
2. `decision` 是主信号：`full` 正常生成；`partial` 生成并标注覆盖不全；`none` 固定拒答。
3. 策略层 `GatePolicy` 负责产品行为：`response_mode`（strict/balanced/helpful）、`refuse_on_conflict`、`degraded_action`、`partial_min_coverage`。默认 `balanced`、`coverage=0`、冲突不拒答、judge 失败退避回答。
4. `partial` 且 `missing` 为空时保留 `partial`，不再据此拒答；`strict` 和 `partial_min_coverage` 仍然可以拒答。
5. 证据窗口默认 8 条 / 3000 token；父块只补剩余预算。
6. `threshold` 字段保留兼容，但不再参与决策；配置与文档标注已废弃。

## 后果

正面：

- L2 hybrid 同栈：AUC `0.8810→0.9491`，接受 `0.9231→0.9408`，漏过 `0.4589→0.1575`；
- L2 DashScope 同栈：AUC `0.8935→0.9088`，接受 `0.8639→0.8580`，漏过 `0.1507→0.0822`；
- L3 hybrid 同栈：旧 `0.78` / 0 拒答、修前 `0.65` / 19、修后 `0.75` / 3；修后 vs 旧 McNemar `p=0.55`，无显著差异。

负面：

- 多一次 judge 调用；判定质量依赖 judge 模型；
- 默认 `coverage=0` 时 hybrid 栈仍有 `15.75%` 漏过；`0.4/0.6` 的覆盖阈值尚未在 L3 复测，暂不设为默认；
- 结构化输出更长，需要 JSON 解析兜底（`degraded`）。

约束：

- 不能把 `rerank_score` 或 `confidence` 当概率阈值复用；
- 改 gate prompt / 证据窗口 / 默认值必须附 L2 报告；
- 语料特调规则不得进入默认路径（CONTRIBUTING §5.1）。

## 备选方案

- 保留 confidence 阈值：在 32B judge 上漏过 `45.89%`，跨模型不可比，放弃；
- 只调 `partial_min_coverage`：压不住旧闸门的 `partial` 漏答，且会把大量正例一起拒掉；
- 训练专用分类器：标注量不足，v1 不做。

## 与 ADR-0003 的关系

ADR-0003 的“闸门独立于检索分数”仍然有效；本 ADR 只替代它的 v1 阈值判决与输出契约。旧 ADR 保留作历史。

## 参考

- `bench/reports/2026-12-09-gate-structured.md`
- `docs/reports/2026-12-09-hybrid-baseline/report.md`
- PR #49（闸门）、#48（rerank/SiliconFlow）
