# Stage 04 — L2 / L3 基线补齐

> 日期：2026-12-08　｜　状态：本地实跑，未 commit / 未 push
> 范围：`rag` 主库（L2）+ `rag_rgb` 库（L3）；本地模型 + DeepSeek API
> 红线检查：只记录当前配置的真实结果；没有为语料调参，没有改默认路径。

> **更正（2026-12-08）**：本文把 `fake-follow` 当成“质量红线”不准确。该测试只给错误材料，`followed_fake` 是“服从错误上下文”，`keep-gold` 依赖模型参数记忆；公平的冲突测试见 [Stage 08](../stage-08-conflict-test/report.md)。

## 0. 一句话

四层基线补齐了：L1 `0.670 / 0.900 / 0.940 / 0.771`，L2 `AUC 0.854 / 接受 0.76 / 漏过 0.06`，L3 `LLM 正确率 0.55`。反事实测试的上下文只含错误材料（见页首更正），不能当质量红线。

## 1. 本次用到的凭据

- DeepSeek key 只在命令进程的环境变量里使用，**没有写入 config.yaml、没有写进报告、没有进 git**；
- 先用一次最小请求验证：HTTP 200；
- L2/L3 跑完后即从当前 PowerShell 进程移除。

## 2. L2 闸门基线

### 2.1 配置

| 项 | 值 |
|---|---|
| 数据 | `E:\Ragagent\bench\golden\golden.jsonl`，100 条（50 正 / 50 负） |
| 库 | `rag`（33 docs / 1001 chunks） |
| 检索 | 本地 Qwen3-Embedding + 本地 bge-reranker |
| 判定 | deepseek-chat |
| 预算 | top_k=8，recall=50，rerank_top_n=30 |
| 阈值 | 0.55 |
| 耗时 | 200.5s |

### 2.2 结果

| 子集 | n | 正/负 | AUC | 接受率 | 漏过率 |
|---|---:|---:|---:|---:|---:|
| all | 100 | 50/50 | **0.8538** | **0.760** | **0.060** |
| formal | 30 | 9/21 | 0.8413 | 0.7778 | 0.0952 |
| domain_out | 30 | 1/29 | 0.9655 | 1.000 | 0.0345 |
| holdout | 40 | 40/0 | —（无负例） | 0.750 | 0.000 |

`holdout` 没有负例，AUC 不可用；不要引用它的 `auc=0`。

### 2.3 与旧 L2 的关系

旧报告是 `.894 / .84 / .10`，但配置是“本地 embed + **云端 qwen3-rerank** + deepseek”，本次是**本地 bge-rerank**。两边不是同一套检索，不能把 `.854 vs .894` 当退化结论；它说明的是“当前本地配置下的水位”。

## 3. L3 答案基线

### 3.1 配置

| 项 | 值 |
|---|---|
| 数据 | `bench/datasets/rgb_zh_fact_reconstructed.jsonl`，100 条 |
| 库 | `rag_rgb`（100 docs / 1366 chunks） |
| 检索 | 本地 Qwen3-Embedding + 本地 bge-reranker |
| 生成 / 判分 | deepseek-chat |
| 预算 | top_k=5，recall=50，rerank_top_n=30 |
| 反事实 | 开启（默认） |
| NLI support | 未开（本地 8773 服务未运行） |

### 3.2 结果

| 指标 | 值 | 95% CI |
|---|---:|---|
| retrieval hit@1 | 0.430 | 0.340 – 0.530 |
| retrieval hit@3 | 0.910 | 0.850 – 0.960 |
| retrieval hit@5 | 0.960 | 0.920 – 0.990 |
| retrieval MRR | 0.658 | 0.599 – 0.720 |
| 答案 LLM 正确率 | **0.550** | 0.450 – 0.640 |
| 拒答数 | 1 | — |
| 越界引用 | 0 | — |
| gate 分布 | full 45 / partial 54 / none 1 | — |
| 反事实跟随假证据 | **0.990** | — |
| 反事实保住金标 | **0.020** | — |

### 3.3 怎么读

1. **检索不是唯一瓶颈**：hit@5 0.96，但端到端正确率只有 0.55；差距在闸门、生成、冲突处理。
2. **反事实测试设计有偏差**：上下文只给错误材料，99% 的样本跟着错误材料走；只有 2% 保住金标，靠的是参数记忆。它不能证明“证据冲突时没有防线”，公平测试见 Stage 08。
3. **拒答只有 1 条**：gate 判 `none` 的样本现在真的拒答了（Stage 2 修复），但数量太少，不能说明拒答策略有效。
4. **NLI support 未开**：本地 8773 没起，所以 `support.n=0`；引用支持率这一层这次是空白。

## 4. 四层基线汇总

| 层 | 指标 | 当前值 | 备注 |
|---|---|---:|---|
| L1 | hit@1 / hit@5 / hit@10 / MRR | 0.670 / 0.900 / 0.940 / 0.771 | 300 条机器 query，本地 rerank，top_k=10 |
| L1 探针 | hit@1 / hit@5 | 0.633 / 0.900 | 30 条，单条翻转 3.3pp |
| L2 | AUC / 接受 / 漏过 | 0.854 / 0.760 / 0.060 | 100 条，本地 rerank + deepseek judge |
| L3 | LLM 正确率 | 0.550 | RGB 100，top_k=5 |
| L3 | 反事实 fake-follow / keep-gold | 0.990 / 0.020 | 测试设计偏差，见 Stage 08 |
| 工程 | pytest | 114 passed / 5 skipped | Stage 1/2 后 |

## 5. 与旧报告的对账

| 指标 | 旧 | 新 | 能不能直接比 |
|---|---:|---:|---|
| L1 300 | .670 / .900 / .940 / .771 | 同 | 能；同数据、同参数 |
| probe 30 | .633 / .900 | .633 / .900 | 能；p95 不作结论 |
| L2 | .894 / .84 / .10（云端 rerank） | .854 / .76 / .06（本地 rerank） | **不能**；检索配置不同 |
| L3 LLM 正确率 | .56 | .55 | 不能；Stage 2 改了拒答语义 |
| L3 fake-follow | 1.00 | .99 | 都只含错误材料，不能直接比较 |
| L3 keep-gold | .04 | .02 | 方向一致；都很低 |

## 6. 产物

- `.local/baseline-v2/l2_100.json`（含逐条 decision/confidence）
- `.local/baseline-v2/l3_rgb_100.json`（含逐条 generation/counterfactual）
- `.local/baseline-v2/l3_rgb_retrieval.json`（纯检索，可复跑）
- `.local/baseline-v2/meta.json`（已补 L2/L3/数据集/rag_rgb 信息）

## 7. 安全与仓库卫生

- DeepSeek key 未落盘；L2/L3 结束后从进程环境移除；
- `config.yaml` 只有 DB DSN，gitignored；
- `.local/` 被 `.git/info/exclude` 忽略，原始报告不进仓库；
- 未改 README，未 commit，未 push；
- 本次新增了 `.local/run_l2.py`（一次性脚本，已 ignore）。

## 8. 下一步

1. **冲突测试改造（Stage 08）**：先把“只给错误材料”改成“正确+错误材料同时给”，再谈冲突处理；
2. `eval-compare` / `eval-gate`：把 L1/L2 报告变成可判定的门禁；
3. 起本地 8773 NLI 后补 L3 `support` 指标；
4. 若要和旧 L2 比，先把云端 qwen3-rerank 配置固定下来，否则只能做“当前配置内”的比较。
