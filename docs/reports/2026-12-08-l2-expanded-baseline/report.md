# 2026-12-08 L2 评测扩样与 `eval-l2` 落地

> 日期：2026-12-08　｜　分支：`feat/answerability-gate`
> 范围：Phase 0（评测先做扎实），不改闸门判定逻辑、不换模型
> 结论：扩到 315 条后，全云闸门 **AUC 0.8866 / 接受 0.8506 / 漏过 0.1418**；旧 100 条的 leak 10.0% 偏乐观。

> **更正（2026-12-09）**：5 条 formal 标签经人工复核改为 `unanswerable`。本文的 `0.8866 / 0.8506 / 0.1418` 是修正前口径，**不要当当前基线**；修正后旧闸门为 `0.8935 / 0.8639 / 0.1507`，见 [标签修正报告](../2026-12-09-label-correction/report.md)。

## 0. 一句话

L2 从 100 条扩到 **315 条**（100 人工 + 217 合成，去重后 315），并新增可复现的 `tracerag eval-l2`。扩样后漏过率从 10.0% 升到 **14.2%**，formal 接受率仍是 **66.7%**。

## 1. 改了什麼

### 1.1 新增 `eval-l2`

```powershell
python -m tracerag.cli --config .local/config.cloud.yaml eval-l2 `
  --dataset .local/l2_combined_317.jsonl `
  --out .local/baseline-v2/cloud/l2_315.json
```

输出包含：

- `schema / level / created_at`；
- `config.sample_sha1`、`embedding`、`judge`、`threshold`、`index_version`；
- `all` 与每个 group 的 `n / positives / negatives / auc / accept_rate / leak_rate / errors / decisions`；
- `accept_rate_ci`、`leak_rate_ci`（bootstrap 95%）；
- `records`：逐条 decision、confidence、missing、top1、latency。

### 1.2 指标口径

- 正例：`answerable` + `partial`；负例：`unanswerable`；
- `accept`：正例里 `decision != "none"` 的比例；
- `leak`：负例里 `decision != "none"` 的比例；
- `error` 不算“回答”，但保留在分母里；
- AUC 用三态 ordinal（full=1 / partial=.5 / none=0）；没有正例或负例时返回 `null`，不再写 0 误导。

### 1.3 数据集

`100 人工 + 217 合成 = 317`，按 qid/query 去重后 **315 条**：

| group | n | 正例 | 负例 |
|---|---:|---:|---:|
| formal | 30 | 9 | 21 |
| domain_out | 30 | 1 | 29 |
| holdout | 40 | 40 | 0 |
| synth_pos | 60 | 60 | 0 |
| synth_pos_para | 33 | 33 | 0 |
| synth_pos_typo | 31 | 31 | 0 |
| synth_neg_easy | 84 | 0 | 84 |
| synth_neg_hard | 7 | 0 | 7 |
| **合计** | **315** | **174** | **141** |

## 2. 结果

| 子集 | n | AUC | 接受率 | 漏过率 |
|---|---:|---:|---:|---:|
| all | 315 | **0.8866** | **0.8506** | **0.1418** |
| formal | 30 | 0.7963 | **0.6667** | 0.0952 |
| domain_out | 30 | 0.8966 | 1.000 | **0.1034** |
| holdout | 40 | —（无负例） | 0.775 | 0.000 |
| synth_neg_easy | 84 | — | 0.000 | **0.1786** |
| synth_neg_hard | 7 | — | 0.000 | 0.000 |

95% CI：

- all accept：`0.7931–0.9023`；leak：`0.0922–0.2057`；
- formal accept：`0.3333–0.8889`；leak：`0.0000–0.2381`；
- domain_out leak：`0.0000–0.2069`；
- synth_neg_easy leak：`0.1071–0.2619`。

决策分布（all）：full 121 / partial 47 / none 147。

## 3. 怎么读

1. **旧 100 条偏乐观**：leak 从 10.0% 升到 14.2%，主要来自 `synth_neg_easy` 的 17.9% 漏过。
2. **formal 仍是洼地**：9 条能答题只答了 6 条（接受 66.7%），CI 很宽（0.33–0.89），说明样本还是太小。
3. **hard negative 这次 0 漏过**：但只有 7 条，不能说明模型变强；CI 没有意义。
4. **domain_out 漏过 10.3%**：29 条里 3 条硬答，和旧 100 条基本一致。
5. **AUC 0.8866 不等于“闸门好”**：它只说明排序能力；fixed accept 下 leak 14.2% 才是产品要面对的。

## 4. 验证

```text
pytest（全量）  126 passed, 5 skipped
ruff            All checks passed
mypy            Success: no issues found
```

## 5. 产物

- 数据集：`.local/l2_combined_317.jsonl`（315 条）
- 报告：`.local/baseline-v2/cloud/l2_315.json`
- `meta.json` 已加入 `runs.l2_315`，`baseline.l2_n=315`、`baseline.l2_sample_sha1=ffe655fd01b9`
- Stage 07 的 L2 表已更新为 315 条口径

## 6. 局限

- 315 条里 217 条是合成集；合成集的绝对分布不代表真实流量，只适合同集内比较；
- formal 只有 9 条正例、domain_out 只有 1 条正例；分桶 CI 很宽；
- 只跑了一次，没有重复采样；
- 没有人工复核 synth 标签；
- 默认全云配置，结果不能直接和本地 100 条横比。

## 7. 下一步（Phase 1）

现在评测口径已经能支撑改动，下一步才动闸门：

1. 把 `answer/gate.py` 改成结构化判定（`decision + required/covered/missing + conflict`）；
2. 证据预算改总 token，覆盖全部 8 条；
3. 加 `degraded` 与策略层（strict / balanced / helpful）；
4. 用 `eval-l2` 重跑，和 315 条基线比；不换模型。
