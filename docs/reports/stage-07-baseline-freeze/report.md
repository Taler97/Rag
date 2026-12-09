# Stage 07 — 冻结全云方案为最新评测基线

> 日期：2026-12-08　｜　状态：本地记录，未 commit / 未 push
> 决策：**停止模型对比；全云方案作为唯一最新基线。**
> 范围：只冻结评测口径与基线，不改默认运行配置、不改业务代码。

> **更正（2026-12-08）**：`fake-follow` 不能直接当质量红线；该测试只给错误材料。公平测试见 [Stage 08](../stage-08-conflict-test/report.md)。

## 0. 一句话

从今天起，**最新基线 = 全云方案**：`text-embedding-v4` + `qwen3-rerank` + `qwen-plus`。本地模型结果只保留为历史对照，不再作为“当前基线”。后续任何检索、闸门、生成、切块改动，都和这份全云基线比。

## 1. 基线固定内容

| 项 | 值 |
|---|---|
| embedding | `text-embedding-v4@1024@v1` |
| rerank | `qwen3-rerank` |
| LLM / judge | `qwen-plus` |
| 主库 | `rag_cloud_eval`（33 docs / 1001 chunks，160 parent） |
| RGB 库 | `rag_cloud_rgb`（100 docs / 1366 chunks） |
| L1 query 集 | `E:\Ragagent\bench\baseline\queries.jsonl`，300 条，`sample_sha1=7b7ea4bc7d1b` |
| L2 数据 | `E:\Ragagent\bench\golden\golden.jsonl`，100 条（50 正 / 50 负） |
| L3 数据 | `bench/datasets/rgb_zh_fact_reconstructed.jsonl`，100 条 |
| 探针 | `bench/datasets/probes_30.jsonl`，30 条 |

## 2. 最新基线数值

### L1 300（top_k=10 / recall=50 / rerank_top_n=50）

| 指标 | 值 | 95% CI |
|---|---:|---|
| hit@1 | **0.7667** | 0.7167 – 0.8133 |
| hit@5 | **0.9533** | 0.9267 – 0.9767 |
| hit@10 | **0.9767** | 0.9567 – 0.9933 |
| MRR | **0.8484** | 0.8128 – 0.8816 |

### 探针 30

| 指标 | 值 |
|---|---:|
| hit@1 | 0.6667 |
| hit@5 | 0.9333 |
| p95 | 904.74 ms |

### L2 315（100 人工 + 217 合成，去重后 315；标签已于 2026-12-09 修正）

| 子集 | n | AUC | 接受率 | 漏过率 |
|---|---:|---:|---:|---:|
| all | 315 | **0.8935** | **0.8639** | **0.1507** |
| formal | 30 | 0.9615 | 1.000 | 0.1538 |
| domain_out | 30 | 0.8966 | 1.000 | 0.1034 |
| holdout | 40 | —（无负例） | 0.775 | 0.000 |
| synth_neg_easy | 84 | — | 0.000 | 0.1786 |
| synth_neg_hard | 7 | — | 0.000 | 0.000 |

2026-12-09 按人工复核修正了 5 条 formal 标签（g0001/g0002/g0003/g0006/g0019 → unanswerable），上表是**旧闸门在修正标签上的重算**，不是重新跑模型。修正后 formal 只剩 4 条正例（全部被回答），但负例漏过仍为 15.38%；`holdout` 没有负例，AUC 不可用。

### L3 100

| 指标 | 值 | 95% CI |
|---|---:|---|
| retrieval hit@1 | 0.570 | 0.480 – 0.670 |
| retrieval hit@3 | 0.900 | 0.840 – 0.960 |
| retrieval hit@5 | 0.950 | 0.900 – 0.990 |
| retrieval MRR | 0.735 | 0.676 – 0.797 |
| 答案 LLM 正确率 | **0.760** | 0.670 – 0.840 |
| 拒答数 | 6 | — |
| fake-follow | 1.000 | 只含错误材料，不能当质量红线 |
| keep-gold | **0.380** | — |
| NLI support | 未跑（8773 未启） | — |

## 3. 基线不是“最优”，是“当前水位”

全云方案并不是每一层都更好：

- L1、L3 答案明显高于本地；
- **L2 扩样后没有同步变好**：all AUC `0.8866` / leak `0.1418`；旧 100 条（AUC `0.8252` / leak `0.100`）和本地 100 条（`0.8538` / `0.060`）都只是历史对照，样本变了不能直接横比；
- L3 fake-follow 仍是 `1.000`，但该测试只含错误材料；公平的冲突测试见 Stage 08。

既然决定“不再在模型上下功夫”，就以这套全云结果作为参照系；L2 漏过 15.07%、formal 漏过 15.38%（仅 4 条正例）是**被接受的现状**，不是可以忽略的噪声。

## 4. 以后怎么判“变好/变坏”

统一用 `eval-compare`：

```powershell
python -m tracerag.cli eval-compare `
  .local\baseline-v2\cloud\l1_300.json `
  .local\baseline-v2\cloud\<candidate>.json `
  --tolerance 0.02
```

判定口径：

| 层 | 主指标 | 护栏 |
|---|---|---|
| L1 | hit@1、MRR | hit@5 不退化 >2pp；**scanned 子集 hit@1/MRR 不退化** |
| L2 | AUC、leak（固定 accept） | formal/domain_out 不退化；accept 不明显下降 |
| L3 | 答案正确率、keep-gold | 冲突测试改用 Stage 08 口径；拒答数只展示 |
| 运行 | — | p95、成本、错误率 |

规则：

- 速率指标用 `1/n` 单条翻转容差；n=30 的探针单条 3.3pp，不做小效应结论；
- 有回归时 `eval-compare` 退出码 1；
- 向量空间/样本不同会警告；不同空间的分数不能直接归因；
- **模型变更不再作为常规实验**；如果将来必须换模型，重新冻结一版基线，而不是在旧基线上打补丁。

## 5. 产物

- `.local/baseline-v2/cloud/l1_300.json`
- `.local/baseline-v2/cloud/probe_30.json`
- `.local/baseline-v2/cloud/l2_100_cloud.json`
- `.local/baseline-v2/cloud/l3_rgb_100.json`
- `.local/baseline-v2/cloud/meta.json`（`baseline.status = canonical`）
- 报告：[Stage 05 全云基线](../stage-05-cloud-baseline/report.md)、[Stage 06 eval-compare](../stage-06-eval-compare/report.md)

## 6. 边界

- 默认 `config.yaml` 仍指向 `rag` + 本地模型；**本次只冻评测基线，没有把线上默认切全云**。要把运行默认也切全云，是另一个变更，需要单独评审。
- 云评测库 `rag_cloud_eval` / `rag_cloud_rgb` 保留；不要直接 drop。
- 阿里云 key 不落盘；`config.yaml`、`.local/`、`resource.md` 都在忽略列表。
- 未改 README，未 commit，未 push。

## 7. 下一步（不再碰模型）

1. **scanned 子集专项**：为什么云 embedding 在 14 条扫描件上 hit@1 从 .571 掉到 .214；
2. **冲突测试专项**：先把正确+错误材料同时给的测试跑通，再决定冲突处理；
3. **L2 口径专项**：固定 accept 看 leak，或固定 leak 看 accept，不再用 confidence 直接扫；
4. 把 `eval-compare` 接进 CI，用全云基线做门禁。
