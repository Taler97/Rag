# ADR-0002: 父子块，只向量化子块

- 状态：已采纳
- 日期：2026-11-25

## 背景

按 512 token 切块能提高检索精度，但命中后上下文不完整；按 1536 token 切块上下文完整，但向量表征被稀释，命中率下降。

## 决策

- 子块目标 512 token（上限 800，overlap 64），用于向量化和检索；
- 超长 section 生成 1536 token 的 parent chunk，只存正文、不向量化；
- 命中子块时回带父块正文，同一 parent 只保留最高分子块；
- 把文档标题与 `section_path` 注入子块 embedding 文本（contextual header）。

## 后果

- 正面：兼顾检索精度与生成上下文；parent 不占向量空间。
- 负面：存储与组装逻辑更复杂；parent 去重依赖 `parent_id` 正确性。
- 评价方式：命中率与答案 faithfulness 同时看，不能只看 hit@k。

## 备选方案

- 纯固定窗口切分：实现简单，但跨块答案会断裂；
- Late chunking / 全文档 embedding：效果依赖模型上下文长度，当前语料与显存不具备稳定收益证据。
