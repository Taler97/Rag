# Stage 01 — 引用编号解析通用化

> 日期：2026-12-07　｜　状态：本地改动，未 commit / 未 push
> 范围：`src/tracerag/answer/citations.py`、`src/tracerag/answer/support.py`、`tests/test_citations.py`
> 红线检查：改的是**模型输出格式**，不是任何语料的语义规则；换语料后行为不变。

## 0. 一句话

把“只认 `[1]`”改成“`[1]`、`[1,2]`、`[3-5]`、`[1，2]` 都展开校验”，并把同一套解析复用到 NLI claim 归属。**这是修假阴性，不是调参数**。

## 1. 改动前是什么样

### 1.1 代码

- `src/tracerag/answer/citations.py:10`：

  ```python
  _CITATION = re.compile(r"\[(\d+)\]")
  ```

- `src/tracerag/answer/support.py:21`：同一个正则，`_citation_indices()` 也只认 `[n]`。

### 1.2 行为

| 模型输出 | `check_citations` 的 `used` | `unknown` | 实际含义 |
|---|---|---|---|
| `结论[1]` | `[1]` | `[]` | 正常 |
| `结论[1,2]` | `[]` | `[]` | **完全没识别**，越界/幻觉引用查不出来 |
| `结论[3-5]` | `[]` | `[]` | 同上 |
| `结论[1，2]` | `[]` | `[]` | 同上 |

后果有两个：

1. **“越界引用 = 0”是假阴性。** 评测报告里的 `citation_unknown` 只统计 `[n]`，模型改用列表/区间写法后，这个指标会恒为 0，幻觉引用不会被发现。
2. **NLI 支持率被低估。** `check_answer_support()` 把 `[1,2]` 的 claim 判成没有引用（`unattributed`），`coverage` 与 `support_rate` 都偏低。
3. **claim 切分会丢引用。** `_CLAIM_RE` 的句尾只允许 `[n]`，`[1,2]` 会落到下一个片段里，进一步加剧第 2 条。

## 2. 改了什么

### 2.1 `answer/citations.py`

- 新增 `CITATION_PATTERN`（供 claim 切分复用）与捕获组正则；
- 新增 `_expand(token)`：把 `"1, 3-5"` 展开成 `[1, 3, 4, 5]`；
- 新增 `extract_citation_indices(answer)`：按出现顺序去重；
- 新增 `strip_citations(text)`：去掉引用标记，保留正文；
- `check_citations()` 改用 `extract_citation_indices()`；
- 区间展开上限 `_MAX_RANGE = 100`：`[1-999999]` 只取两端，避免生成一百万个编号。

### 2.2 `answer/support.py`

- `_CLAIM_RE` 的句尾引用改用 `CITATION_PATTERN`，`[1,2]` 会跟在同一句里；
- `split_claims()` 用 `strip_citations()` 清理 claim；
- `_citation_indices()` 用 `extract_citation_indices()`；
- NLI hypothesis 的两处引用剥离也改用 `strip_citations()`。

### 2.3 新增测试

`tests/test_citations.py` 覆盖 7 类行为：

- 单个引用、重复引用去重、出现顺序；
- 逗号列表、全角逗号、区间、混合列表；
- 超大区间只取两端；
- 未知编号、未使用编号；
- `strip_citations()`；
- `[1,2]` 的 claim 在 NLI 层能拿到两个证据，`coverage = 1.0`。

## 3. 改动后是什么样

| 模型输出 | `used` | `unknown`（citations = 1） | 说明 |
|---|---|---|---|
| `结论[1]` | `[1]` | `[]` | 与旧行为一致 |
| `结论[1,2]` | `[1, 2]` | `[2]` | 现在能查出 2 越界 |
| `结论[3-5]` | `[3, 4, 5]` | `[3, 4, 5]` | 区间展开 |
| `结论[1，2]` | `[1, 2]` | `[2]` | 全角逗号 |
| `结论[1-999999]` | `[1, 999999]` | `[999999]` | 区间超限只取两端 |

NLI 侧：

- `结论是 70。[1,2]` 现在会被当成**一个 claim + 两个引用**，`citation_indices == [1, 2]`；
- 不会再因为引用写法而变成 `unattributed`。

## 4. 收益

### 4.1 已验证（单测）

- `[1,2]` / `[3-5]` 不再逃检，`unknown` 能报出来；
- claim 级引用归属恢复，`coverage` 不再被写法拉低；
- 7 个新测试锁住行为，后续改正则不会静默退化。

### 4.2 预期（需要线上/评测集确认）

- `citation_unknown` 可能**上升**：这不是变差，而是之前漏报的越界引用开始被统计；
- `support_rate` / `coverage` 可能**上升**：之前被误判为 `unattributed` 的 claim 现在有证据；
- 这两个方向都应在下一次评测基线里重新冻结，不能直接和旧报告比。

### 4.3 通用性

引用编号是**模型输出语法**，与语料是论文、合同还是 FAQ 无关；不引入任何语料黑名单、固定表述或场景分支，符合 `CONTRIBUTING.md §5.1`。

## 5. 验证

```powershell
$env:PYTHONPATH='src'

python -m pytest tests/test_citations.py tests/test_support.py tests/test_answer.py -o addopts=''
# 15 passed

python -m pytest -o addopts=''
# 107 passed, 5 skipped（改动前 100 passed, 5 skipped；新增 7 个测试）

python -m ruff check src/tracerag/answer/citations.py src/tracerag/answer/support.py tests/test_citations.py
# All checks passed!

python -m mypy src/tracerag/answer/citations.py src/tracerag/answer/support.py
# Success: no issues found in 2 source files
```

没有跑数据库、模型或端到端评测：这一阶段是纯解析逻辑，单测即可覆盖；端到端指标变化留到 B1/B2 修好后再测。

## 6. 兼容性与风险

- **`[n]` 行为不变**，但 `used` 的顺序从“排序”变成“出现顺序”。如果有消费方依赖 `used` 有序，需要改成 `sorted(check.used)`；目前 API/CLI 只展示，不受影响。
- **`[2024]` 这类年份仍会被当引用**：旧实现也如此，本阶段不引入启发式去猜“这是不是年份”，避免新的误判。
- **`[1-999999]` 只取两端**：这是防撑爆的保护，不保证语义正确；报告里会同时出现 `999999` 作为 unknown。
- **无 schema / API 字段变化**：`CitationCheck` 结构不变，`used` 内容更完整。

## 7. 未做 / 下一步

本阶段只做 A1，没有动评测 CLI 和检索：

- B1：`eval-rgb` 的 `gate.verdict == none` 分支会把拒答覆盖成生成答案；
- B2：`eval-l1` 把未解析的 qrels 移出分母；
- A2：向量空间指纹守卫；
- A5：IR 语义校验；
- A6：`doctor` 库健康检查。

建议下一阶段先做 B1/B2（修尺子），再做 A2/A5；否则 A1 的收益无法在 L2/L3 报告里被正确观测。

## 8. 仓库卫生

- 修改：`src/tracerag/answer/citations.py`、`src/tracerag/answer/support.py`；
- 新增：`tests/test_citations.py`、本报告；
- 未改 `README.md`，未 commit，未 push；
- 未产生数据库、模型或评测产物。
