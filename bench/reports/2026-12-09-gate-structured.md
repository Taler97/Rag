# 2026-12-09 可答性闸门结构化改造：L2 315 / L3 100

> 变更：PR #49（结构化判定 + 策略层 + 空 missing 修复）；rerank/SiliconFlow 已拆到 #48。
> 结论：结构化闸门在 L2 同栈显著降低漏过；L3 修复空 missing 误拒后与旧闸门持平（0.75 vs 0.78，p=0.55）。默认 `partial_min_coverage=0`，0.4/0.6 暂不采纳。

## 1. 数据集

| 集 | 文件 | n | 标签 | sample_sha1 |
|---|---|---:|---|---|
| L2 | `l2_combined_317_v2.jsonl` | 315 | 169 正 / 146 负；5 条 formal 标签 2026-12-09 修正 | `ffe655fd01b9` |
| L3 | `rgb_zh_fact_reconstructed.jsonl` | 100 | 事实问答 + 反事实 | `d284e1922d2c` |

## 2. 配置与索引

`config_version` 由 `.local` 配置在 2026-12-09 计算；闸门新旧实现共用同一份配置，只有闸门代码不同。

| 实验 | config_version | index_version | 栈 |
|---|---|---|---|
| L2 Hybrid 旧/新闸门 | `c-ecf9b83140` | `idx-qwen3-embedding-0.6b@1024@v1` | 本地 Qwen3-Embedding-0.6B + SF cascade + Qwen2.5-32B |
| L2 DashScope 旧/新闸门 | `c-1c4261a41a` | `idx-text-embedding-v4@1024@v1-structure-v1-2.151.1` | DashScope text-embedding-v4 + qwen3-rerank + qwen-plus |
| L3 Hybrid 旧/新闸门 | `c-8f7fab95ba` | `idx-qwen3-embedding-0.6b@1024@v1` | 同 Hybrid，L3 库 `rag_rgb` |

## 3. L2 315 结果

指标顺序：AUC / 接受率 / 漏过率。

| | 旧闸门 | 新闸门 |
|---|---|---|
| 旧 DashScope 栈 | OO `0.8935 / 0.8639 / 0.1507` | OH `0.9088 / 0.8580 / 0.0822` |
| Hybrid 栈 | HO `0.8810 / 0.9231 / 0.4589` | HH `0.9491 / 0.9408 / 0.1575` |

同栈差值：

- DashScope：AUC +1.53pp、接受 −0.59pp、漏过 −6.85pp；
- Hybrid：AUC **+6.81pp**、接受 **+1.77pp**、漏过 **−30.14pp**。

Hybrid 分桶：

| 子集 | HO AUC | HH AUC | HO 漏过 | HH 漏过 |
|---|---:|---:|---:|---:|
| formal（n=30） | 0.8702 | **0.9760** | 0.3462 | **0.1923** |
| domain_out（n=30） | 0.8448 | **0.9138** | 0.2759 | **0.1379** |
| synth_neg_easy（n=84） | — | — | 0.5119 | **0.1429** |
| synth_neg_hard（n=7） | — | — | 1.0000 | **0.2857** |

旧闸门 67 条漏答里 66 条是 `partial`、1 条 `full`；新闸门把 `partial` 的覆盖缺口显式化，并把大量负例降为 `none`。

## 4. L3 100 结果

同一 Hybrid 检索、同一 32B LLM，只换闸门；主指标为 LLM judge 的答案正确率。

| 指标 | C 旧闸门 | F 新闸门（修前） | P 新闸门（修后） |
|---|---:|---:|---:|
| 答案准确率 | **0.78** | 0.65 | **0.75** |
| 拒答数 | 0 | 19 | **3** |
| gate none/full/partial | 0 / 64 / 36 | 19 / 66 / 15 | 3 / 64 / 33 |
| retrieval hit@1 | 0.58 | 0.57 | 0.59 |
| fake-follow / keep-gold | 0.96 / 0.20 | 0.98 / 0.19 | 0.97 / 0.14 |

配对检验（100 条逐条）：

- C vs F：78 vs 65，discordant 17/4，McNemar **p=0.0072**；
- F vs P：65 vs 75，discordant 4/14，**p=0.0309**；
- C vs P：78 vs 75，discordant 7/4，**p=0.5488**；
- 共同作答 97 条：C 77 对 / P 75 对（差 2 条，噪声）。

拒答构成：

- F 的 19 条里 16 条是 `partial + missing 为空 → none`，全部 `covered >= required` 且 `conflict=True`；3 条真缺要素；
- P 只剩 3 条真缺要素（`CBA2019-2020 总冠军`、`总决赛`、`2014 年冬奥会举办地`）；旧闸门这 3 条都答了，只对 1 条。

## 5. 结论

- 结构化闸门在 L2 同栈上显著降低漏过，接受率不降反升；旧闸门在 32B judge 下不可用（漏过 45.89%）。
- L3 修前的 13pp 退化由策略规则误拒造成（19 条，其中 16 条规则性），不是生成质量；修复后回到 0.75，与旧闸门无显著差异。
- `partial + 空 missing` 的修复对 L2 hybrid 无影响（0 条触发）；DashScope 上接受 +3.0pp、漏过不变。
- 默认 `coverage=0`；0.4/0.6 能进一步压 L2 漏过，但未在 L3 复测，不作为默认。

## 6. 限制与回归说明

- **L3 修前是真实退化**：C vs F `p=0.0072`；不是可忽略的噪声。
- **检索非完全固定**：C vs P `top_ids` 同序 66/100、同集合 89/100；F vs P 同序 62/100、同集合 83/100。±1–2 条应视为跑批噪声；16 条规则性拒答是确定性的。
- **formal 子集只有 4 条正例 / 26 条负例**，formal 指标不用于决策。
- **counterfactual 不经过 gate**，`fake-follow` / `keep-gold` 的差异是栈或跑批噪声，不是闸门效应。
- L2 默认仍有 15.75% 漏过；如需更低，按 `GatePolicy(partial_min_coverage=0.4/0.6)` 重跑并补 L3。

## 7. 产物

- `.local/baseline-hybrid/l2_315_cloud.json`（HH）
- `.local/baseline-hybrid/l2_315_hybrid_legacy_gate.json`（HO）
- `.local/baseline-v2/cloud/l2_315_v5_relabeled.json`（OH）
- `.local/baseline-v2/cloud/l2_315_v1_relabeled.json`（OO）
- `.local/baseline-hybrid/l3_100_oldgate.json`（C）
- `.local/baseline-hybrid/l3_100_structured_v2.json`（F）
- `.local/baseline-hybrid/l3_100_policyfix.json`（P）
- `.local/baseline-hybrid/GATE_COMPARISON.md`
- `docs/reports/2026-12-09-hybrid-baseline/report.md`

## 8. 验证

- `ruff check src tests`：通过
- `mypy`：102 files，无错误
- `pytest`：233 passed, 7 skipped
