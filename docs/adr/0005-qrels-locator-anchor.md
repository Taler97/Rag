# ADR-0005: qrels 锚定 locator，不绑 chunk_id

- 状态：已采纳
- 日期：2026-11-25

## 背景

旧系统的相关性标注直接绑定 `chunk_id`。一旦调整切分参数，chunk_id 全部变化，300 条标注瞬间失效，无法比较"切分改动前后"的效果。

## 决策

`eval_qrels` 以内容位置为主键：

```text
(query_id, doc_content_hash, page, char_start, char_end) → grade
```

评测时先把 locator 映射到当前索引下的 chunk，再计算命中。

## 后果

- 正面：切分、解析、索引重建后标注仍可复用；支持跨索引版本对照。
- 负面：需要维护 locator→chunk 的映射逻辑；边界重叠时需要定义匹配规则（v1 采用区间交集）。
- 约束：文档内容变化会改变 `content_hash`，此时标注自然失效，属于预期行为。

## 备选方案

- 绑定 `chunk_id`：切分一变即失效，已证伪；
- 绑定段落文本哈希：对 OCR 噪声与空白差异敏感，命中率不稳定。
