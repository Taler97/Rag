# 架构决策记录（ADR）

每个文件记录一个**已采纳且会影响后续实现**的决策：背景、选项、结论、代价。
改主意时不删除旧文件，新增一份 ADR 并在旧文件标注「已被 ADR-XXXX 取代」。

| 编号 | 决策 | 状态 |
|---|---|---|
| [0001](0001-postgres-pgvector-single-store.md) | PostgreSQL + pgvector 作为唯一存储 | 已采纳 |
| [0002](0002-parent-child-chunking.md) | 父子块，只向量化子块 | 已采纳 |
| [0003](0003-gate-independent-of-scores.md) | 可答性闸门独立于检索分数 | 已采纳 |
| [0004](0004-hot-cold-parameter-split.md) | 热参数自动、冷参数人审 | 已采纳 |
| [0005](0005-qrels-locator-anchor.md) | qrels 锚定 locator，不绑 chunk_id | 已采纳 |
| [0006](0006-no-multi-tenancy.md) | v1 不做多租户 | 已采纳 |
| [0007](0007-hybrid-model-supply.md) | 离线本地 GPU、在线云 API | 部分被 0010 取代 |
| [0008](0008-four-services.md) | 4 服务：Go Gateway + Query / Ingest / Eval | 已采纳 |
| [0009](0009-defer-message-queue.md) | 延后消息队列，保留 JobQueue 端口 | 已采纳 |
| [0010](0010-local-first-serving.md) | 本地优先的模型部署；云端仅用于基线校准 | 已采纳 |
| [0011](0011-structured-answerability-gate.md) | 结构化可答性判定 + 策略层 | 已采纳 |

模板：

```text
# ADR-XXXX: 标题
- 状态：提议 / 已采纳 / 已废弃 / 被 ADR-YYYY 取代
- 日期：YYYY-MM-DD

## 背景
## 决策
## 后果（正面 / 负面）
## 备选方案
```
