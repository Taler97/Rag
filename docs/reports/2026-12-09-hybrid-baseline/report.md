# 2026-12-09 Hybrid-v1 基线与新旧门闸对照

> 分支：`feat/answerability-gate`　｜　日期：2026-12-09
> 数据：L1 300 / L2 315（修正标签）/ L3 100
> 结论：hybrid-v1 定为当前检索与闸门基线；LLM 先用 Qwen2.5-32B，72B 不采用。闸门策略层已修复“partial + 空 missing 误拒”，L3 从 0.65 回到 0.75。

## 0. 一句话

新门闸在**同一 Hybrid 栈**上把 L2 漏过率从 **45.89%** 压到 **15.75%**，接受率还高了 1.77pp；L1 也优于旧 DashScope 基线。L3 修前 0.65，修复“partial + 空 missing 误拒”后回到 **0.75**，与旧门闸 **0.78** 无显著差异（p=0.55）。72B 不采用：共同作答样本无提升，成本更高，规则性拒答更多。

## 1. 模型栈

```text
Embedding : 本地 Qwen3-Embedding-0.6B @ 8770，1024d
Rerank    : 云端级联
              Qwen3-Reranker-0.6B  50 → 20
              Qwen3-Reranker-8B    20 → 8/10
LLM       : SiliconFlow Qwen2.5-32B-Instruct
Gate      : 结构化 balanced，partial_min_coverage=0
```

- L1/L2：`rag` 库
- L3：`rag_rgb` 库
- 索引沿用 `qwen3-embedding-0.6b@1024@v1`，不重建
- 本地只启 embedding；bge 不启动；本地 rerank 关闭

## 2. 新旧门闸 2×2

L2 315，指标顺序：AUC / 接受率 / 漏过率。

|  | 旧门闸 | 新门闸 |
|---|---|---|
| **旧 DashScope 栈** | OO `0.8935 / 0.8639 / 0.1507` | OH `0.9088 / 0.8580 / 0.0822` |
| **新 Hybrid 栈** | HO `0.8810 / 0.9231 / 0.4589` | HH `0.9491 / 0.9408 / 0.1575` |

### 同栈对比

旧栈 OH − OO：

- AUC +1.53pp
- 接受率 −0.59pp
- 漏过率 −6.85pp

Hybrid HH − HO：

- AUC **+6.81pp**
- 接受率 **+1.77pp**
- 漏过率 **−30.14pp**

分桶（Hybrid）：

| 子集 | 旧门闸 HO | 新门闸 HH |
|---|---:|---:|
| formal 漏过 | 0.3462 | **0.1923** |
| domain_out 漏过 | 0.2759 | **0.1379** |
| synth_neg_easy 漏过 | 0.5119 | **0.1429** |
| synth_neg_hard 漏过 | 1.0000 | **0.2857** |

结论：之前的 HH vs OO 是混杂对比；补 HO 后，新门闸在同栈上的优势明确。旧门闸对 judge 模型更敏感：在 32B judge 下，146 条负例里有 67 条被判可答（66 条 `partial`、1 条 `full`），旧策略不会把 `partial` 降成 `none`。

## 3. L1 300

| 指标 | Hybrid-v1 | 旧 DashScope |
|---|---:|---:|
| hit@1 | **0.7867** | 0.7667 |
| hit@5 | **0.9633** | 0.9533 |
| hit@10 | 0.9700 | **0.9767** |
| MRR | **0.8676** | 0.8484 |

- `sample_sha1=7b7ea4bc7d1b`
- unresolved 0
- 分桶：zh hit@1 0.8475；scanned 0.3571（n=14，仍弱）

## 4. L3 100

### 4.1 旧门闸 vs 新门闸（同栈）

同一 Hybrid 检索、同一 32B LLM，只换门闸；新门闸分“修前/修后”两列。

| 指标 | C 旧门闸 | F 新门闸（修前） | P 新门闸（修后） |
|---|---:|---:|---:|
| 答案正确率 | **0.78** | 0.65 | **0.75** |
| 拒答数 | 0 | 19 | **3** |
| gate none/full/partial | 0 / 64 / 36 | 19 / 66 / 15 | 3 / 64 / 33 |
| retrieval hit@1 | 0.58 | 0.57 | 0.59 |
| fake-follow / keep-gold | 0.96 / 0.20 | 0.98 / 0.19 | 0.97 / 0.14 |

- C vs F：78 vs 65，discordant 17/4，McNemar **p=0.0072**（修前显著退化）；
- F vs P：65 vs 75，discordant 4/14，**p=0.0309**（修复显著恢复）；
- C vs P：78 vs 75，discordant 7/4，**p=0.5488**（无显著差异）；
- 共同作答 97 条：C 77 对 / P 75 对（差 2 条，噪声）。

P 只剩 3 条拒答，都是真缺要素（CBA2019-2020 总冠军、总决赛、2014 年冬奥会举办地）；旧门闸这 3 条都答了，只对 1 条，拒掉不亏。

修前 19 条拒答里 16 条来自 `GatePolicy` 的“partial 且 missing 为空 → none”规则；这些样本 `covered >= required` 且 `conflict=True`。修复后该规则不再拒答，保留 `partial` 由生成层提示“只覆盖部分”。

检索仍有跑批漂移：C vs P 同序 66/100、同集合 89/100；但拒答 19→3、正确 +10 的效应远大于这点噪声。

### 4.2 32B vs 72B

固定同一 Hybrid 检索与结构化门闸，只换 LLM；32B 为 11:26 跑批（0.63），72B 为 15:40 跑批。

| 指标 | 32B | 72B |
|---|---:|---:|
| 答案正确率（总） | 0.63 | 0.52 |
| 拒答数 | 22 | 43 |
| gate none/full/partial | 22 / 62 / 16 | 43 / 49 / 8 |
| 共同作答 | 48 条 | 48 条 |
| 共同作答正确率 | **91.7%** | **93.8%** |
| fake-follow / keep-gold | 0.94 / 0.14 | 0.99 / 0.36 |

- 总准确率不能直接比：72B 的 43 条拒答里 41 条是同一条空 missing 规则；
- 在两边都作答的 48 条上，32B 44/48、72B 45/48，McNemar **p=1.0**，生成质量无显著差异；
- 72B 的总分下降来自拒答构成，不是“答得更差”；
- 72B keep-gold 更高（0.36 vs 0.14），但 fake-follow 也更高（0.99 vs 0.94），且成本更高；
- 两次跑批检索非完全固定：top_ids 同序 67/100、同集合 87/100、Jaccard 0.957，配对仅用共同作答样本。

**决定：LLM 保持 32B，不切 72B。** 理由：共同作答无显著提升、成本更高、规则性拒答更多；不是“答案准确率反而降”。

## 5. 成本与资源

Rerank 成本（按 30 条 pilot token 均值估算）：

| 阶段 | 成本 |
|---|---:|
| L1 300 | ¥1.21 |
| L2 315 ×2 | ¥2.54 |
| L3 100（32B）×3 | ¥1.20 |
| L3 100（72B） | ¥0.40 |
| **rerank 合计** | **约 ¥5.35** |

不含 LLM。72B 的 LLM 成本未单独计量，按 token 计会明显高于 32B。

本地资源：

```text
GPU 已用    约 1582 MiB
GPU 剩余    约 6376 MiB
本地 rerank 关闭
bge 未启动
```

云端级联 pilot：p50 2.22s、p95 3.72s。

## 6. 最终基线

**hybrid-v1**：

```text
Embedding : 本地 Qwen3-Embedding-0.6B
Rerank    : SF Qwen3-Reranker-0.6B 50→20
            SF Qwen3-Reranker-8B   20→8/10
LLM       : SF Qwen2.5-32B-Instruct
Gate      : 结构化 balanced，coverage=0
```

定性：

- 检索层：可用，优于旧基线；
- 门闸层：新门闸明显优于旧门闸；
- 答案层：修后 0.75，与旧门闸 0.78 无显著差异；此前的 0.63 是策略规则误拒，不是答案层或模型大小问题。

## 7. 下一步

1. 不再重跑 L1/L2；
2. 不再切 72B；
3. L3 的 22 条拒答已查清：19 条由空 missing 规则造成，已修；修后 3 条为真缺要素；
4. 如需进一步压 L2 漏过，再评估 `partial_min_coverage`（0.4/0.6），并补 L3 复测；
5. 下一步是 rebase、ADR、PR 与灰度；上线前补一次同栈 L3 复测。

## 8. 验证与产物

```text
pytest  168 passed, 6 skipped
```

产物：

- `.local/baseline-hybrid/l1_300_cloud.json`
- `.local/baseline-hybrid/l2_315_cloud.json`
- `.local/baseline-hybrid/l2_315_hybrid_legacy_gate.json`
- `.local/baseline-hybrid/l3_100_cloud.json`
- `.local/baseline-hybrid/l3_100_cloud_72b.json`
- `.local/baseline-hybrid/l3_100_oldgate.json`
- `.local/baseline-hybrid/l3_100_structured_v2.json`
- `.local/baseline-hybrid/l3_100_policyfix.json`
- `.local/baseline-hybrid/GATE_COMPARISON.md`
- `.local/baseline-hybrid/meta.json`

本次基线跑批没有改检索/生成代码；门闸策略修复（`GatePolicy` 空 missing 规则）为单独改动，已在分支内验证，未 commit / push。
