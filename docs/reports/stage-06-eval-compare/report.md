# Stage 06 — `eval-compare`：把“变好/变坏”变成可判定

> 日期：2026-12-08　｜　状态：本地改动，未 commit / 未 push
> 范围：`src/tracerag/eval/compare.py`、`src/tracerag/cli.py`、`tests/test_compare.py`
> 红线检查：只做报告比较，不改检索、不改语料规则。

## 0. 一句话

新增 `tracerag eval-compare OLD NEW --tolerance`：按指标方向、单条翻转容差、样本/向量空间警告和退出码，回答“这次改动是不是回归”。同时用它抓到了两个聚合分数掩盖的问题：**scanned 子集退化**、**云 L2 多项退化**。

## 1. 改动前

- 只能人工看两份 JSON；
- 没有“越小越好”的指标方向，容易把 p95 上升当变好；
- 没有单条翻转容差：n=30 时 1 条就是 3.3pp；
- 没有样本指纹/向量空间不同的警告；
- 没有可进 CI 的退出码。

## 2. 改动后

### 2.1 能力

- 支持三种报告：
  - L1：`groups.<group>.<metric>`；
  - L2：`<group>.accept_rate/leak_rate/auc`；
  - L3：`retrieval/generation/counterfactual/support`。
- 方向：
  - `leak_rate`、`p95_ms`、`unknown_citations`、`errors`、`followed_fake_rate` 等越小越好；
  - 其余默认越大越好。
- 判定顺序：
  1. 只有展示意义的指标（如 `refused`）→ `参考`；
  2. 没变差 → `ok`；
  3. 差 ≤ 1 条（`1/n`）→ `波动(≤1条)`；
  4. 差 ≤ 容差 → `波动`；
  5. 否则 → `回归`。
- 报告头警告：`sample_sha1` 不同、`embedding` 不同都会打印；退出码：有回归 → 1。

### 2.2 命令

```powershell
$env:PYTHONPATH='src'
python -m tracerag.cli eval-compare `
  .local\baseline-v2\l1_300.json `
  .local\baseline-v2\cloud\l1_300.json `
  --tolerance 0.02
```

## 3. 用它跑出来的结果

### 3.1 L1：总体变好，但 scanned 子集崩了

| 指标 | 本地 | 全云 | 判定 |
|---|---:|---:|---|
| all.hit@1 | 0.670 | 0.767 | ok |
| all.hit@5 | 0.900 | 0.953 | ok |
| all.hit@10 | 0.940 | 0.977 | ok |
| all.mrr | 0.771 | 0.848 | ok |
| **kind=scanned.hit@1** | **0.571** | **0.214** | **回归** |
| **kind=scanned.mrr** | **0.738** | **0.560** | **回归** |

`kind=scanned` 只有 14 条，但 hit@1 掉了 35.7pp。总榜提升把这个问题完全盖住了——这正是要分组比较的原因。

### 3.2 L2：云侧多项回归

| 指标 | 本地 | 全云 | 判定 |
|---|---:|---:|---|
| all.auc | 0.8538 | 0.8252 | 回归 |
| all.leak_rate | 0.060 | 0.100 | 回归 |
| formal.accept_rate | 0.7778 | 0.6667 | 回归 |
| formal.auc | 0.8413 | 0.7857 | 回归 |
| domain_out.leak_rate | 0.0345 | 0.1034 | 回归 |
| holdout.accept_rate | 0.750 | 0.775 | ok |

注意：这里同时换了 embedding、rerank 和 judge（deepseek→qwen-plus），不能把回归归因给单个模型。

### 3.3 L3：云侧答案更好，但 fake-follow 仍 100%

| 指标 | 本地 | 全云 | 判定 |
|---|---:|---:|---|
| retrieval.hit@1 | 0.430 | 0.570 | ok |
| generation.answer_accuracy | 0.550 | 0.760 | ok |
| counterfactual.kept_gold_rate | 0.020 | 0.380 | ok |
| counterfactual.followed_fake_rate | 0.990 | 1.000 | 波动(≤1条) |
| generation.refused | 1 | 6 | 参考（拒答数本身无方向） |

`kept_gold` 从 2% 到 38% 是这次最有意义的改善；但 `followed_fake` 仍是 100%，说明“给假证据就跟着走”的防线还没建立。

## 4. 验证

```text
pytest tests/test_compare.py                 6 passed
pytest（全量）                               120 passed, 5 skipped
ruff check src/tracerag/eval/compare.py ...  All checks passed!
mypy src/tracerag/eval/compare.py            Success: no issues found
```

## 5. 兼容性与风险

- L2 的一次性报告没有 `sample_sha1` / `level`，compare 显示 `?`，不做样本警告；后续应让 L2 runner 也写 `schema/level/sample_sha1`；
- `refused` 只展示不判回归，因为“多拒答”可能是拒对了，也可能是拒错了；
- 单条翻转容差只适用于速率指标；p95/成本这类连续指标仍按容差判定；
- compare 只比较共同指标，不跨层补数；不同向量空间会警告，但不阻止比较（用于人工判断）。

## 6. 未做 / 下一步

- 把 `eval-compare` 接进 CI（需要固定 baseline 资产）；
- 给 L2 runner 补 `schema/level/sample_sha1`；
- 用 `eval-compare` 做单变量 A/B：固定 `text-embedding-v4` 只换 rerank，或固定 rerank 只换 embedding；
- scanned 子集单独检查：是 OCR 文本问题、embedding 模型问题，还是 rerank 截断问题。

## 7. 仓库卫生

- 修改：`src/tracerag/cli.py`；
- 新增：`src/tracerag/eval/compare.py`、`tests/test_compare.py`、本报告；
- 未改 `README.md`，未 commit，未 push。
