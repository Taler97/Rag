# gold 的作用

> 一句话：**gold 不参与在线回答，它决定你能不能证明“答得对”。**
> 相关实现：`tracerag eval-*`、`eval/attribution*.py`、`eval/probes.py`。

## 1. 定义

gold = 某个 query 的**正确证据**（chunk / 页码），可选附参考答案。

它不是“模型觉得对的答案”，而是独立于被测链路的参照物；没有它，所有“准确率”都不可信。

## 2. 在线链路不读 gold

```text
检索 → 精排 → 闸门 → 生成 → 引用校验 → trace
```

以上每一步都不读 gold。所以：

- 没有标注，RAG 依然**能答、能拒、能看 trace**；
- 没有标注，你只是**不能对外宣称准确率**。

## 3. gold 用在哪

| 用途 | 需要什么 | 没有 gold 会怎样 |
|---|---|---|
| 评测（L1 / L2 / L3） | qrels / 标签 | 只能看成本、延迟、拒答率 |
| 探针与蓝绿重建 | 固定 query + qrels | 只能比库统计和延迟，判不了召回退化 |
| 规则归因 | gold chunk | 能判闸门、引用层，判不了“没召回 / 没送进模型” |
| 完整归因 | gold chunk + 参考答案 | 四个反事实都跑不了 |
| 护栏（如 ood leak） | 负样本标签 | 漏过率无法计算 |

完整归因的四个反事实（都依赖 gold）：

1. 当前答案对不对（gold answer 判分）；
2. 只给 gold 证据能否答对（区分生成 vs 检索）；
3. 关掉 rerank、按 dense 顺序能否答对（区分排序 vs 召回）；
4. gold 证据下闸门是否仍拒答（区分闸门误拒）。

## 4. 冷启动

### 零人工：合成探针

从语料反向生成一批问题（构造成立：答案就在原文里），冻结成固定集合：

- 能做**同集相对回归**：升级前后跑同一套，指标掉了就是掉了；
- 不能做**绝对质量声明**：合成问题的分布和真实提问不同。

命令参考：`tracerag probe --queries <jsonl> --baseline <json>`；`tracerag eval-l2 --dataset <jsonl>`。

出题这一步不用自己写脚本：`tracerag gold bootstrap` 会从**已入库语料**里抽样、
让模型只依据该片段出题、再用这个问题检索、记录源块的名次，产出
`gold_candidates.jsonl`（可直接喂 `eval-l1` / `probe`）：

```bash
tracerag gold bootstrap --limit 50 --per-doc 1 --top-k 10 --out gold_candidates.jsonl
```

两条必须记住的边界：

- 每条都带 `synthetic: true`，`hit_rate` 只说明"这些 query 能捞回自己的出处"，
  不代表语料质量；人工确认后把它改成 `false` 才是真金标；
- 输出仍是 `chunk_id` 锚定，**重建索引就会失效**；要跨重建比较，必须迁成
  locator（见 ADR-0005）。

### 少量人工：校准集

30–50 条人工标注即可起步，用途是：

- 定闸门 `partial_min_coverage` 与 `response_mode`；
- 对外给一个诚实的口径（带样本量与 CI）；
- 作为合成探针的对照，防止“合成集上很好、真实问题很差”。

### 存量 gold

多数企业已经有：FAQ、历史工单、已采纳回答、合规题库。把它们接进来，比从零标注便宜得多。

## 5. 反馈能不能沉淀成 gold

**能，但不是点赞点踩。**

| 信号 | 能不能变 gold | 正确用途 |
|---|---|---|
| 👎“答错了” | 不能 | 进复核队列 / failure_cases |
| “这段是正确依据” | **能**（gold chunk） | 直接生成 gold 候选 |
| “正确答案是……” | 能，需审核 | gold answer 候选 |
| 引用纠错 | 部分（可定位到 chunk） | 复核线索 |

原因：负反馈只说明“错”，不说明“对的是什么”；拿它当负样本会污染评测。

### 当前实现状态

| 环节 | 状态 |
|---|---|
| `feedback_events` 表与 `POST /v1/feedback` | 已有 |
| 反馈消费者 | 只有日报抽样（`eval/sampler.py`） |
| 演示站反馈入口 | 还没有 |
| 反馈 → gold 的晋级 | 还没有 |

### 闭环设计（待实现）

1. 采集：答案卡 👎 + 原因；文档预览页点段落「标记为正确依据」；
2. 归集：同一 query 的同一 chunk 被 **≥2 个账号**标记 → `pending`；
3. 审核：`tracerag gold approve/reject`，通过后写入 `eval_queries` / `eval_qrels`（`source=feedback`）；
4. 使用：`eval-l2`、探针、完整归因自动可用；
5. 防污染：账号每日上限、去重、管理员权重、抽样审计。

### 闭环是否有效的三个度量

- 转化率：👎 里最终产出 gold 的比例（目标 > 10%）；
- 审核通过率：`approved / pending`（低于 50% 说明采集噪声大）；
- gold 增量后，闸门漏过率 / 归因命中率是否改善。

## 6. 当前基线

L2 315 条（100 人工 + 217 合成），修正标签后：`AUC 0.9088 / 接受率 85.8% / 漏过率 8.2%`。
只适合同集比较，不代表线上分布。

## 相关文档

- [answerability.md](answerability.md)：闸门判决与策略；
- [evaluation.md](evaluation.md)：指标、数据集与命令；
- [trace.md](trace.md)：没有 gold 时也能做的复盘。
