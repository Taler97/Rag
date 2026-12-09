# Stage 05 — 全云模型基线（阿里云百炼）

> 日期：2026-12-08　｜　状态：本地/云端实跑，未 commit / 未 push
> 范围：阿里云百炼 `text-embedding-v4` + `qwen3-rerank` + `qwen-plus`；新建两个评测库
> 红线检查：没有改代码、没有改生产库；只新增评测库和 `.local/` 配置。

> **更正（2026-12-08）**：`fake-follow` 不是公平的质量指标。该测试只给错误材料，跟着错误材料回答是“服从上下文”；`keep-gold` 是参数记忆。见 [Stage 08](../stage-08-conflict-test/report.md)。

## 0. 一句话

全云链路跑通了 L1、探针、L2、L3。云 L1 和 L3 答案明显高于本地，但 L2 没有同步变好，说明“换云”不是单一变量的提升；L3 的 fake-follow 仍然是 100%。

## 1. 做了什么

1. 新建两个评测库（不改 `rag` / `rag_rgb` 原有数据）：
   - `rag_cloud_eval`：33 docs / 1001 chunks，active spec `text-embedding-v4@1024@v1`；
   - `rag_cloud_rgb`：100 docs / 1366 chunks，同一 spec。
2. 用 `rebuild --target-dsn` 把 legacy IR / RGB 数据重新嵌入到这两个库；
3. 用 `.local/config.cloud.yaml` / `.local/config.cloud_rgb.yaml` 指定：
   - embedding：`text-embedding-v4`，1024 维，空 query prefix；
   - rerank：`qwen3-rerank`；
   - LLM / judge：`qwen-plus`，DashScope 兼容端点。
4. 所有跑批结束后，key 从进程环境移除。

## 2. L1 与探针

### L1 300（top_k=10 / recall=50 / rerank_top_n=50）

| 指标 | 本地 | 全云 | Δ |
|---|---:|---:|---:|
| hit@1 | 0.670 | **0.7667** | +9.67pp |
| hit@5 | 0.900 | **0.9533** | +5.33pp |
| hit@10 | 0.940 | **0.9767** | +3.67pp |
| MRR | 0.771 | **0.8484** | +7.75pp |

云侧 95% CI：hit@1 `0.7167–0.8133`，hit@5 `0.9267–0.9767`，hit@10 `0.9567–0.9933`，MRR `0.8128–0.8816`。

**注意**：这不是“只换 reranker”的对照。embedding 从本地 Qwen3-0.6B 换成了 `text-embedding-v4`，向量空间和索引都变了；收益不能单独归给 rerank。

### 探针 30

| 指标 | 本地 | 全云 |
|---|---:|---:|
| hit@1 | 0.633 | **0.667** |
| hit@5 | 0.900 | **0.933** |
| p95 | 1615.45ms | **904.74ms** |

探针是小样本，+1 条就是 3.3pp；p95 下降更像云端没有本地 GPU 排队/冷启动。

## 3. L2 闸门

同 100 条 golden，本地/云端都跑完：

| 子集 | 本地 AUC / 接受 / 漏过 | 全云 AUC / 接受 / 漏过 |
|---|---|---|
| all | 0.8538 / 0.760 / 0.060 | **0.8252 / 0.760 / 0.100** |
| formal | 0.8413 / 0.7778 / 0.0952 | 0.7857 / 0.6667 / 0.0952 |
| domain_out | 0.9655 / 1.000 / 0.0345 | 0.8966 / 1.000 / 0.1034 |
| holdout | 无负例 | 无负例 |

云端 AUC 反而低 2.86pp、domain_out 漏过从 3.45% 升到 10.34%。但这里同时换了 **检索栈（embedding+rerank）和 judge（deepseek→qwen-plus）**，不能得出“云更差”的结论；只能说“这套全云组合在 L2 上没有同步变好”。

耗时：100 条 326.2s，无错误。

## 4. L3 答案

### 4.1 100 条全量（重试成功）

`l3_rgb_100.json`：

| 指标 | 值 | 95% CI |
|---|---:|---|
| retrieval hit@1 | 0.570 | 0.480 – 0.670 |
| retrieval hit@3 | 0.900 | 0.840 – 0.960 |
| retrieval hit@5 | 0.950 | 0.900 – 0.990 |
| retrieval MRR | 0.735 | 0.676 – 0.797 |
| LLM 正确率 | **0.760** | 0.670 – 0.840 |
| 拒答 | 6 | — |
| gate | full 48 / partial 46 / none 6 | — |
| fake-follow | 1.000 | — |
| keep-gold | **0.380** | — |

### 4.2 本地 vs 云端 L3

| 指标 | 本地 | 全云 | 判断 |
|---|---:|---:|---|
| retrieval hit@1 | 0.430 | 0.570 | 云更好 |
| 答案 LLM 正确率 | 0.550 | **0.760** | 云高 21pp |
| fake-follow | 0.990 | 1.000 | 只含错误材料，不能当质量结论 |
| keep-gold | 0.020 | **0.380** | 云端更愿意保留正确证据 |
| 拒答数 | 1 | 6 | 只作展示，不作回归判定 |

### 4.3 欠费中断已恢复

第一次 100 条全量在 judge 阶段被阿里云 `Arrearage` 中断，没有生成文件；额度恢复后重跑成功。本次报告以成功的 100 条为准。

## 5. 本地 vs 云端：怎么读

| 层 | 本地 | 全云 | 判断 |
|---|---|---|---|
| L1 | .670 / .900 / .940 / .771 | .767 / .953 / .977 / .848 | 云明显更好；但 embedding 与 rerank 同时变了 |
| probe | .633 / .900 / 1615ms | .667 / .933 / 905ms | 方向一致，样本小 |
| L2 | .854 / .76 / .06 | .825 / .76 / .10 | 云没有同步变好；judge 也换了 |
| L3 | .550 / fake .99 / keep .02 | .760 / fake 1.00 / keep .38 | 云答案明显更好；fake-follow 只含错误材料，见 Stage 08 |

**结论**：全云方案对 L1、L3 答案有明确收益；对 L2 没有。要判断“云端 rerank 单独值不值”，必须固定 embedding、只换 rerank，做单变量对照，不能拿这次的整栈结果代替。

另外一个被 `eval-compare` 抓出来的细节：L1 总体提升的同时，**scanned 子集 hit@1 从 0.571 掉到 0.214（n=14）**，聚合分数把子集退化盖住了。

## 6. 产物与库

- `.local/baseline-v2/cloud/l1_300.json`
- `.local/baseline-v2/cloud/probe_30.json`
- `.local/baseline-v2/cloud/l3_rgb_pilot.json`
- `.local/baseline-v2/cloud/l3_rgb_100.json`
- `.local/baseline-v2/cloud/meta.json`
- 新建库：`rag_cloud_eval`、`rag_cloud_rgb`（都在 A 的 `rag-postgres` 实例，评测用；需要清理时告诉我，不要直接 drop）

## 7. 安全与仓库卫生

- 阿里云 key 只在命令进程 env 中使用，没有写进 config、报告或 git；
- `.local/config.cloud*.yaml` 被 `.git/info/exclude` 忽略；
- `rag` / `rag_rgb` 原库未被修改；
- 未改 README，未 commit，未 push。

## 8. 下一步

1. 单变量对照：固定 `text-embedding-v4`，只把 rerank 从 `qwen3-rerank` 换成别的（或反之），看 L1/L2 的真实增量；
2. 单独查 **scanned 子集退化**：云 embedding 对扫描件/OCR 文档明显更差，不能只看总榜；
3. 补 `support`（本地 8773 NLI 没起）；
4. 用 `eval-compare` 把 L1/L2/L3 的结论接进门禁，而不是手工看总榜。
