# 2026-12-09 formal 标签修正与重算

> 日期：2026-12-09　｜　分支：`feat/answerability-gate`
> 范围：只改 L2 标签与报告重算，不重跑模型、不改闸门代码
> 结论：修正 5 条 formal 标签后，formal 不再是“闸门误拒”的证据；结构化 v5 在修正标签上反而优于旧闸门（AUC +1.53pp，漏过 −6.85pp）。

## 1. 修正内容

| qid | 原标签 | 新标签 | 理由 |
|---|---|---|---|
| g0001 | partial | **unanswerable** | 证据只覆盖综述背景，未给出“技术路线与瓶颈”的关键事实 |
| g0002 | partial | **unanswerable** | 证据讲表面钝化/枝晶形貌，未回答“驱动机理与主要影响因素” |
| g0003 | partial | **unanswerable** | 只覆盖 X 射线断层/XRD，问题问的是“常用手段及适用场景”的完整集合 |
| g0006 | partial | **unanswerable** | 证据不包含产业链竞争格局与主要厂商 |
| g0019 | answerable | **unanswerable** | 证据只讨论“合金类负极”的通用体积膨胀，没有单列硅基；连“部分回答硅基”都不成立 |

维持不变：

- g0014：answerable，判定 full，一致；
- g0017：answerable，判定 partial——人工认为可答，属于判定口径偏严，但 partial 仍被算作接受；
- g0024：partial，判定 partial，一致；
- g0028：answerable，判定 partial——同 g0017，partial 仍被算作接受。

> g0019 选 `unanswerable` 而不是 `partial`：证据讨论的是“合金类负极”，不是硅基负极；问题问的是硅基的体积膨胀机制与应对，关键实体不在证据里。

## 2. 修正后的数据

文件：`.local/l2_combined_317_v2.jsonl`（315 条，qid 不变）

| 标签 | 修正前 | 修正后 |
|---|---:|---:|
| answerable | 167 | 167 |
| partial | 6 | 2 |
| unanswerable | 141 | 146 |
| 正例合计 | 174 | **169** |
| 负例合计 | 141 | **146** |

formal 组：

| 项 | 修正前 | 修正后 |
|---|---:|---:|
| 正例 | 9 | **4** |
| 负例 | 21 | **26** |

## 3. 重算结果（不重跑 LLM）

用已有 v5 raw decision / 旧闸门 decision 直接重算：

| 方案 | all AUC | all 接受 | all 漏过 | formal 接受 | formal 漏过 |
|---|---:|---:|---:|---:|---:|
| 旧闸门 + 修正标签 | 0.8935 | 0.8639 | 0.1507 | 1.0000（4/4） | 0.1538 |
| 结构化 v5 + 修正标签 | **0.9088** | 0.8580 | **0.0822** | 1.0000（4/4） | **0.1154** |

结论：

- 结构化 v5 比旧闸门 **AUC +1.53pp、漏过 −6.85pp**，接受率只降 0.59pp；
- 之前“formal 接受 44.4%”是标签错误造成的，不是闸门退化；
- formal 现在只剩 4 条正例，接受率 100% 的统计意义很弱，但至少不再是“大量误拒”。

## 4. 修正标签后的策略 sweep

`eval-gate` 对 v5 raw decision 重放：

| 覆盖率阈值 | all AUC | all 接受 | all 漏过 | formal 接受 | formal 漏过 |
|---:|---:|---:|---:|---:|---:|
| 0.0 | 0.9088 | 0.8580 | 0.0822 | 1.0000 | 0.1154 |
| 0.2 | 0.9059 | 0.8521 | 0.0822 | 1.0000 | 0.1154 |
| 0.3 | 0.9059 | 0.8521 | 0.0822 | 1.0000 | 0.1154 |
| 0.4 | 0.9068 | 0.8521 | 0.0753 | 1.0000 | 0.1154 |
| 0.5 | 0.9068 | 0.8521 | 0.0753 | 1.0000 | 0.1154 |
| 0.6 | **0.9097** | 0.8521 | **0.0548** | 1.0000 | **0.0385** |

取舍：

- 0.6 把 all 漏过压到 5.48%、formal 漏过压到 3.85%，代价是 all 接受率从 85.80% 降到 85.21%（−0.59pp）；
- 如果产品更怕“乱答”，0.6 是合理起点；如果更怕“误拒”，先保持 0.0。
- 但 formal 只有 4 条正例，formal 指标只能作方向参考，不能做精细调参。

## 5. 验证

```text
pytest（全量）  133 passed, 5 skipped
ruff            All checks passed
mypy            Success: no issues found
```

本次只改文档/标签和重算脚本，没有重跑模型。

## 6. 产物

- 修正后数据：`.local/l2_combined_317_v2.jsonl`
- 旧闸门重算：`.local/baseline-v2/cloud/l2_315_v1_relabeled.json`
- 结构化 v5 重算：`.local/baseline-v2/cloud/l2_315_v5_relabeled.json`
- 策略 sweep：`.local/baseline-v2/cloud/gate_sweep_v5_relabeled.json`
- 原复核清单：`.local/formal-review-2026-12-08.md`
- 相关报告：[Phase 1](../2026-12-08-gate-structured-phase1/report.md)、[L2 扩样](../2026-12-08-l2-expanded-baseline/report.md)

## 7. 下一步

1. 用修正后标签更新 L2 基线（Stage 07 已同步）；
2. 决定默认 `partial_min_coverage`：0.6 偏保守、0.0 偏宽松；
3. 策略定稿后再跑 L3，确认答案质量没有退化；
4. 仍然不合并 `main`，等策略评审。
