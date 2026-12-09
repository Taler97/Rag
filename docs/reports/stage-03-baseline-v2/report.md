# Stage 03 — 当前评测基线 v2（实跑）

> 日期：2026-12-08　｜　状态：本地改动，未 commit / 未 push
> 范围：只读连接数据库 + 本地模型；新增 `config.yaml`（gitignored）与 `.local/baseline-v2/`（本地 exclude）
> 红线检查：没有为任何语料调参；只记录当前代码/当前 DB/当前模型的真实结果。

## 0. 一句话

拿到了可复现的 L1 基线：**300 条机器 query，hit@1 0.670 / hit@5 0.900 / hit@10 0.940 / MRR 0.771**；和旧报告一致。30 条探针 **0.633 / 0.900**。L2/L3 因缺少 LLM API key 未跑。

## 1. 凭据是怎么拿到的

按你选的方案 B：

- 通过现有 SSH 隧道进入 A；
- 只读执行 `docker exec rag-postgres printenv POSTGRES_PASSWORD`；
- 密码没有打印到聊天或报告；
- 用 `urllib.parse.quote` 编码后写入 `config.yaml` 的 `database.dsn`；
- `config.yaml` 已被 `.gitignore` 忽略，`git status` 不显示；
- 验证：`current_user=rag`，33 docs / 1001 chunks。

`resource.md` 已复制到 `E:\Rag\resource.md`，并写入 `.git/info/exclude`，同样不会被提交。

## 2. 基线 v2 的固定信息

来自 `.local/baseline-v2/meta.json`：

| 项 | 值 |
|---|---|
| git HEAD | `032802c8`（工作区 dirty：Stage 1/2 的 citation / eval 改动） |
| 数据库 | `127.0.0.1:15432/rag`（只读查询） |
| documents / chunks | 33 / 1001 |
| parent chunks | 160 |
| active spec | `qwen3-embedding-0.6b@1024@v1` |
| index version | `idx-qwen3-embedding-0.6b@1024@v1` |
| embedding | Qwen3-Embedding-0.6B（CUDA，dim=1024） |
| rerank | bge-reranker-v2-m3（本地 :8770） |
| query 集 | `E:\Ragagent\bench\baseline\queries.jsonl`，300 条，sha256 `abd602b7…`，`sample_sha1=7b7ea4bc7d1b` |
| probe 集 | `bench/datasets/probes_30.jsonl`，30 条，sha256 `b581c9de…` |

## 3. 实跑结果

### 3.1 L1 300（复现旧口径：top_k=10 / recall=50 / rerank_top_n=50）

报告：`.local/baseline-v2/l1_300.json`

| 指标 | 值 | 95% CI |
|---|---:|---|
| hit@1 | **0.670** | 0.620 – 0.720 |
| hit@5 | **0.900** | 0.867 – 0.933 |
| hit@10 | **0.940** | 0.910 – 0.967 |
| MRR | **0.771** | 0.734 – 0.808 |

`n_requested=300`，`n_scored=300`，`unresolved=0`。与旧 `l1_m1_context.json` 的 `.670 / .900 / .940 / .7709` 一致。

### 3.2 L1 300（当前服务预算：top_k=8 / recall=50 / rerank_top_n=30）

报告：`.local/baseline-v2/l1_300_default.json`

| 指标 | 值 | 95% CI |
|---|---:|---|
| hit@1 | 0.670 | 0.620 – 0.720 |
| hit@5 | 0.900 | 0.867 – 0.933 |
| hit@8/10* | 0.930 | 0.900 – 0.957 |
| MRR | 0.770 | 0.732 – 0.808 |

\* `top_k=8` 时返回列表只有 8 条，`hit@10` 实际是 `hit@8`，不能和 `top_k=10` 的 hit@10 直接比。**评测 hit@10 必须把 `top_k` 设到 ≥10**；这是本轮发现的一个口径坑。

### 3.3 探针 30

报告：`.local/baseline-v2/probe_30.json`

| 指标 | 值 |
|---|---:|
| hit@1 | **0.633** |
| hit@5 | **0.900** |
| p95 | **1615.45 ms** |
| corpus | 33 docs / 1001 chunks |

旧 `probe_baseline_30.json` 是 `.633 / .900 / 1362.93ms`。hit 指标一致；p95 高了约 250ms，但这是单次跑、模型冷/热状态和机器负载都会影响，**不作退化结论**。

## 4. 这次基线能回答什么

- 同一 query 集、同一 DB、同一模型下，L1 与探针的“当前水位”有了可复现锚点；
- 报告自带 `sample_sha1`、`index_version`、CI，后续 `eval-l1` 可以直接和这份比；
- `unresolved=0` 说明当前 chunk_id 金标与 DB 对齐，没有分母缩水；
- 旧文档里的 `.670 / .900 / .771` 被实测复现，说明 Stage 1/2 的改动没有碰检索链路。

## 5. 这次基线不能回答什么

1. **L2 闸门没有重跑**：环境里没有 `DEEPSEEK_API_KEY` / `DASHSCOPE_API_KEY`；旧 L2 报告是 deepseek judge + 云端 qwen3-rerank，和当前本地 rerank 也不是同一配置。
2. **L3 没有重跑**：RGB 需要 `rag_rgb` 库（102 docs / 1366 chunks）或重新 ingest；当前主库只有 33 docs，直接跑 RGB 会得到 hit@1=0。
3. **不能横比旧 L3**：Stage 2 修了 `eval-rgb` 的拒答分支，`answer_accuracy` 语义已经变了。
4. **n=30 的探针仍不适合判 1–2pp**：单条翻转 3.3pp；要判小改动还是看 L1 300 + CI。

## 6. 复现命令

```powershell
cd E:\Rag
$env:PYTHONPATH='src'

# 30 探针
python -m tracerag.cli probe `
  --queries bench/datasets/probes_30.jsonl `
  --out .local/baseline-v2/probe_30.json

# L1 300（旧口径）
python -m tracerag.cli eval-l1 `
  --queries E:\Ragagent\bench\baseline\queries.jsonl `
  --out .local\baseline-v2\l1_300.json `
  --top-k 10 --recall-k 50 --rerank-top-n 50

# L1 300（当前服务预算）
python -m tracerag.cli eval-l1 `
  --queries E:\Ragagent\bench\baseline\queries.jsonl `
  --out .local\baseline-v2\l1_300_default.json `
  --top-k 8 --recall-k 50 --rerank-top-n 30
```

## 7. 安全与仓库卫生

- 密码只在内存中传递给 Python，未打印、未写报告、未进 git；
- `config.yaml` 被 `.gitignore` 忽略；
- `resource.md` 与 `.local/` 被 `.git/info/exclude` 本地忽略；
- 未改 README，未 commit，未 push；
- 原始报告在 `.local/baseline-v2/`（113 KB × 2 + probe + meta），不进仓库。

## 8. 下一步

1. `eval-compare`：把两份 `l1_*.json` 按容差、单条翻转、CI 判回归；
2. `eval-gate`：用旧 L2 记录离线重放阈值，零 LLM 成本；
3. 拿到 `DEEPSEEK_API_KEY` 后重跑 L2/L3，并把 `rag_rgb` 的 DSN 一并固定；
4. 把“评测 hit@10 必须 `top_k>=10`”写进评测协议/报告校验，避免 `hit@8` 冒充 `hit@10`。
