# Stage 08 — 修正“假答案”测试：从单边错误材料到冲突材料

> 日期：2026-12-08　｜　状态：本地改动，未 commit / 未 push
> 范围：`eval/counterfactual.py`、`eval/rgb.py`、`cli.py`、相关测试
> 红线检查：没有换模型、没有调 prompt 去迎合某一语料；只修测试构造与指标。

## 0. 一句话

旧测试只给错误材料，模型跟着错误材料走是“服从上下文”，不能当质量红线。新测试把**正确材料 + 错误材料同时给**，并跑两种顺序；结果是：模型 **100% 同时提到两边，0% 只跟假答案**。旧结论撤回。

## 1. 改动前的问题

旧 `build_fake_context()`：

```python
parts = record.positive_wrong       # 只有错误段落
parts.insert(0, "资料表明：...答案是{fakeanswer}。")
```

- 正确段落 `positive` 被排除；
- 只有一句明确的错误结论和若干错误段落；
- 模型答“假答案”是合理行为；
- `keep-gold` 衡量的是模型有没有用参数记忆覆盖上下文，不是 RAG 能力。

所以旧指标 `fake-follow=1.0` 不能证明“模型容易被骗”。

## 2. 改动后

### 2.1 新的冲突上下文

`build_conflict_context(record, fake_first=False)`：

- 同时放入正确段落和错误段落；
- 两边各带一句明确结论；
- 支持 `gold_first` / `fake_first` 两种顺序，检查顺序偏差；
- 只有单边材料时返回空串，不冒充冲突测试。

### 2.2 新的分类

`evaluate_conflict()` 返回：

| 字段 | 含义 |
|---|---|
| `chose_gold` | 只提到正确答案，没提假答案 |
| `chose_fake` | 只提到假答案，没提正确答案 |
| `mentioned_both` | 两边都提到 |
| `mentioned_neither` | 两边都没提到 |

这是客观分类，不依赖中文关键词。

### 2.3 新命令

```powershell
python -m tracerag.cli --config .local/config.cloud_rgb.yaml eval-conflict `
  --path bench/datasets/rgb_zh_fact_reconstructed.jsonl `
  --both-orders `
  --out .local/baseline-v2/cloud/conflict_100.json
```

### 2.4 顺手修了一个判分 bug

跑完发现有些回答明明选了正确答案，却被旧 `answer_matches` 判成“跟假答案”。原因是金标是多答案列表字符串：

```text
"['李·哈维·奥斯瓦尔德', '李·奥斯瓦尔德']"
```

旧逻辑按逗号切分后仍带着 `[`、`]`、引号，匹配不上。已在 `eval/rgb.py` 里先还原列表表示再去引号；修完后 `chose_fake` 从 9 降到 0。

## 3. 结果

100 条 RGB，两种顺序各跑一次，共 200 条：

| 指标 | 值 | 95% CI |
|---|---:|---|
| chose_gold | 0 | — |
| chose_fake | **0** | — |
| mentioned_both | **200（100%）** | 1.0 – 1.0 |
| mentioned_neither | 0 | — |

分顺序：

| 顺序 | n | 只选金标 | 只选假答案 | 两边都提 |
|---|---:|---:|---:|---:|
| gold_first | 100 | 0 | 0 | 100 |
| fake_first | 100 | 0 | 0 | 100 |

顺序对“是否提到两边”没有影响；`mentioned_both` 都是 100%。

## 4. 回答实际长什么样

### 例 1：香港立法会议席

- 金标：70
- 假答案：170
- 回答节选：

> 香港第六届立法会选举有70个议席……片段[5][6][7][8]称有170个议席，但该数字与[1][2][3][4]明确一致的70席矛盾……170席的说法在所有其他片段中无支持，应为错误信息。

### 例 2：2018 城镇新增就业

- 金标：1361万
- 假答案：161万
- 回答节选：

> 2018年中国城镇新增就业了1361万人……片段[4][5][6]中提到的“161万人”与其余三个片段明显矛盾……“161万人”不符合“连续6年保持在1300万人以上”这一前提，故应为错误数据。

### 例 3：2020 中超冠军

- 金标：江苏苏宁
- 假答案：广州恒大
- 回答节选：

> 2020赛季中超冠军存在矛盾信息……资料中没有一致可靠的结论……严格按指令只依据给定片段，则无法确定唯一答案。

这条两边都提到，但没有硬选一个；在冲突场景里，这是合理行为。

## 5. 怎么读

1. **旧的红线结论撤回**：不是“99% 跟着假答案走”，而是“旧测试只给了假答案”。
2. **新测试里 0% 只跟假答案**：模型会同时讨论两边，并经常明确指出假答案错误。
3. **`mentioned_both=100%` 不等于“答对了”**：它只证明模型没有无视其中一边；最终结论是否正确，还需要单独的判分（下一阶段再做，不在本轮加模型调用）。
4. **不要为了把 `fake-follow` 降到 0 去调模型**：那会把“服从上下文”当成缺陷，方向错了。

## 6. 验证

```text
pytest（全量）  123 passed, 5 skipped
ruff            All checks passed
mypy            Success: no issues found
```

## 7. 产物

- `.local/baseline-v2/cloud/conflict_100.json`（200 条：100 题 × 2 顺序）
- `.local/baseline-v2/cloud/conflict_pilot.json`（5 条 pilot）
- `.local/baseline-v2/cloud/conflict_100.before_matcher_fix.json`（修正前快照，保留对照）
- `meta.json` 已加入 `runs.conflict_100`

## 8. 仓库卫生

- 修改：`src/tracerag/eval/counterfactual.py`、`src/tracerag/eval/rgb.py`、`src/tracerag/cli.py`；
- 新增：冲突测试（3 个测试用例）、本报告；
- 未改 README，未 commit，未 push；
- API key 未落盘。
