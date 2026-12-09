# Stage 02 — 评测尺子修复与报告可对账

> 日期：2026-12-08　｜　状态：本地改动，未 commit / 未 push
> 范围：`src/tracerag/cli.py`、`src/tracerag/eval/reporting.py`、`tests/test_reporting.py`、`tests/test_rgb_answer.py`
> 红线检查：只改评测口径与报告字段，不引入任何语料规则；换语料行为不变。

## 0. 一句话

把“评测报告能不能互相比”这件事补上：**未解析样本不再从分母消失，报告自带样本指纹/置信区间/索引版本，`eval-rgb` 的拒答分支不再被生成结果覆盖。**

## 1. 改动前是什么样

### 1.1 `eval-l1` 的“分母会缩”

`src/tracerag/cli.py` 的旧逻辑：

```python
resolution = resolutions.get(qid)
relevant = resolution.chunk_ids if resolution else set()
if not relevant:
    unresolved += 1
    continue          # ← 直接跳过，不计入任何指标
```

后果：

- 难样本 locator 解析失败时，指标反而变好；
- 报告里只有 `config.unresolved_queries` 一个计数，没有分母；
- 报告没有 `sample_sha1`，换一批 query 后两个数字仍会被放在一起比；
- 没有置信区间；n=30 的探针单条翻转 3.3pp，看不出“这个差值是不是噪声”。

### 1.2 `eval-rgb` 的拒答分支会被覆盖

旧逻辑：

```python
if gate.verdict.value == "none":
    answer = REJECT_MESSAGE
    citations = []
    check = check_citations(answer, citations)

support = None
if nli is not None and answer and citations:
    ...
else:
    assembled = assemble(...)          # ← gate=none 时也会走到这里
    answer = generate_answer(...)      # ← 拒答被生成答案覆盖
    check = check_citations(...)
```

后果：

- gate 判 `none` 的样本仍然被生成答案，L3 的拒答语义不可信；
- `gate_counts` 里 `none=1`，但 `answer_accuracy` 仍在评判一个生成答案；
- 带 `--nli-support` 且 gate 非 none 时，`answer` 在首轮循环可能未绑定，存在 `UnboundLocalError` 风险。

### 1.3 报告没有“能不能比”的元数据

旧 `eval-l1` / `eval-rgb` 报告缺少：

- `schema` / `created_at`；
- `config.sample_sha1`；
- `config.index_version`；
- 每个 group 的 CI；
- 未解析样本的明细与 `all_requested` 口径。

## 2. 改了什么

### 2.1 新增 `src/tracerag/eval/reporting.py`

纯函数，无 DB/模型依赖：

- `sample_fingerprint(qids)`：排序后 qid 集合的 sha1 前 12 位；
- `bootstrap_ci(values)`：对逐条贡献值做 percentile bootstrap（1000 次，seed=7），返回 `[low, high]`；
- `metrics_with_ci(bucket)`：给一个 group 的 hit@1/5/10、MRR 加均值与 CI；
- `all_requested_metrics(groups, unresolved_counts)`：未解析按 `miss=0` 计入分母，输出 `all_requested` 口径；
- `now_iso()`、`SCHEMA = 1`。

### 2.2 `eval-l1` 报告

新增字段：

```json
{
  "schema": 1,
  "level": "l1",
  "created_at": "...",
  "config": {
    "sample_sha1": "...",
    "index_version": "idx-...",
    "unresolved_queries": 5
  },
  "groups": {
    "all": {"n": 295, "hit@1": 0.67, "hit@1_ci": [0.62, 0.72], ...}
  },
  "coverage": {
    "n_requested": 300,
    "n_scored": 295,
    "unresolved": 5,
    "unresolved_rate": 0.0167,
    "all_requested": {
      "all": {"n": 300, "scored": 295, "unresolved": 5, "hit@1": 0.659, ...}
    }
  },
  "unresolved": [{"qid": "...", "query": "...", "reason": "no_chunk_overlap"}]
}
```

- 原有 `groups` 语义保持：只算解析成功的样本；
- 新增 `coverage.all_requested`：未解析按 miss=0 计入分母；
- 新增 `--max-unresolved-rate`：可选门禁，超过时返回 1（默认只警告，不改变现有行为）；
- stdout 仍打印 `metrics`，但每个 group 多了 `_ci` 字段。

### 2.3 `eval-rgb` 拒答分支

抽出 `_generate_rgb_answer()`：

- `gate.verdict == "none"` → 直接返回 `REJECT_MESSAGE`、空 citations、`support=None`，**不调用** `assemble` / `generate_answer`；
- 非 none → 组装、生成、引用校验；有 NLI 时才做 support；
- `_cmd_eval_rgb` 只负责累计 support 统计。

报告新增：

- `schema` / `level: "l3"` / `created_at`；
- `config.sample_sha1`、`config.index_version`；
- `retrieval.hit@1_ci` / `hit@3_ci` / `hit@5_ci` / `mrr_ci`；
- `generation.answer_accuracy_ci`、`generation.refused`；
- `support.mean_support_rate_ci`。

### 2.4 测试

- `tests/test_reporting.py`：指纹与顺序无关、CI 确定性、空值安全、未解析按 miss 计入分母；
- `tests/test_rgb_answer.py`：gate=none **不调用生成器**；gate=partial 正常生成并校验引用；有 NLI 时返回 support。

## 3. 改动后是什么样

### 3.1 L1

同一批 300 条、5 条未解析：

| 口径 | n | hit@1 | 说明 |
|---|---:|---:|---|
| `groups.all`（旧口径） | 295 | 0.670 | 只算解析成功的 |
| `coverage.all_requested`（新口径） | 300 | 0.659 | 未解析按 miss=0 |

两个数都会写进报告，不再只给一个“看起来更高”的数。

### 3.2 L3

| 场景 | 改动前 | 改动后 |
|---|---|---|
| gate=none | 仍调用生成，拒答被覆盖 | 返回 `REJECT_MESSAGE`，不调用生成器 |
| gate=partial | 生成 + 引用校验 | 不变 |
| gate=partial + NLI | support 计算 | 不变（逻辑移到 helper，顺序一致） |
| `generation.refused` | 无 | `gate_counts["none"]` |
| 报告 CI | 无 | hit@1/3/5、MRR、answer_accuracy、support 都有 |

## 4. 收益

### 4.1 已验证（单测）

- `eval-rgb` 的 gate=none 不再生成答案；这是行为修复，不是指标调参；
- 未解析样本进入 `all_requested` 分母，报告能解释“为什么 scored 和 all_requested 不一样”；
- 指纹、CI、索引版本写进报告，后续 compare 有依据；
- 所有改动都有单测，且不依赖 DB/模型。

### 4.2 预期（需要重跑评测确认）

- **L3 `answer_accuracy` 可能下降**：以前 gate=none 的样本被生成答案“救回来”，现在按拒答计错；这是语义修正，不是质量退化；
- **L1 `groups` 数值不变**（同一批 scored 样本），但 stdout 多了 `_ci` 字段；
- **旧报告不可直接与新报告比**：`schema`、`sample_sha1`、`index_version`、CI 都是新增口径；下一次要重新冻结 baseline。

### 4.3 通用性

- 只改报告结构与拒答控制流，不引入任何语料规则；
- `sample_sha1` 和 CI 对任何语料都成立；
- 符合 `CONTRIBUTING.md §5.1`。

## 5. 验证

```powershell
$env:PYTHONPATH='src'

python -m pytest tests/test_reporting.py tests/test_rgb_answer.py tests/test_rgb_eval.py tests/test_citations.py -o addopts=''
# 16 passed

python -m pytest -o addopts=''
# 114 passed, 5 skipped（Stage 1 后是 107 passed；新增 7 个测试）

python -m ruff check src/tracerag/cli.py src/tracerag/eval/reporting.py tests/test_reporting.py tests/test_rgb_answer.py
# All checks passed!

python -m mypy src/tracerag/cli.py src/tracerag/eval/reporting.py
# Success: no issues found in 2 source files
```

**没有实跑 baseline v2**：本机 15432 的 PostgreSQL 需要凭据，当前仓库没有 `.env`/DSN；模型服务端口虽在，但没有数据库连接就无法保证报告可复现。工具链已就绪，拿到 DSN 后再跑一次即可。

## 6. 兼容性与风险

- `eval-l1` 的 `groups` 仍是“scored”口径，新增 `coverage.all_requested`；如果下游严格校验 JSON schema，需要接受新增字段；
- `eval-l1` stdout 的每个 group 多了 `hit@1_ci` 等字段；解析 stdout 的脚本需要兼容；
- `eval-rgb` 的 `answer_accuracy` 语义变了（拒答计错），旧 L3 数字不能直接对比；
- `--max-unresolved-rate` 默认 `None`，不会让现有 CI 突然失败；要当门禁需显式传；
- `bootstrap_ci` 使用固定 seed，报告可复现；n 很小时 CI 会自然变宽，这是预期；
- 无 DB schema / API 字段变化。

## 7. 未做 / 下一步

本阶段只做“尺子”，没有做 compare 和 baseline 实跑：

- `eval-compare OLD NEW`：按容差、单条翻转、CI 判回归；最好下一阶段做；
- `eval-l2` / `eval-gate`：用已有 L2 记录离线重放阈值，避免每次都跑 LLM；
- baseline v2 实跑：需要 DSN + 模型服务；建议用 Stage 3 的输出目录固定下来；
- A2 指纹守卫、A5 IR 校验、A6 doctor：仍按原计划。

## 8. 仓库卫生

- 修改：`src/tracerag/cli.py`；
- 新增：`src/tracerag/eval/reporting.py`、`tests/test_reporting.py`、`tests/test_rgb_answer.py`、本报告；
- 未改 `README.md`，未 commit，未 push；
- 未产生 DB/模型/评测产物；`__pycache__` 与 `.pytest_cache` 均被 gitignore。
