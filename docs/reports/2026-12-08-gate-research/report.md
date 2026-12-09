# 2026-12-08 可答性闸门调研：Ragagent、同类产品与方案选择

> 日期：2026-12-08
> 范围：Ragagent（本地 `E:\Ragagent`）、Dify / RAGFlow / LlamaIndex / Amazon Bedrock / Azure AI Content Safety / Vectara，以及 Self-RAG、CRAG、Adaptive-RAG、RAGate
> 结论口径：只做调研与方案建议，本轮不改代码。所有外部产品结论以公开文档为准，具体版本行为需以实际部署为准。

## 0. 结论先行

**不要换成“检索分数阈值”，也不要继续调 confidence 阈值。**

推荐方案是**四层闸门**：

1. **确定性前置检查**：没证据、空问题、解析降级 → 直接判不可答/降级；
2. **结构化证据判定（LLM）**：输出 `decision + required/covered/missing + conflict`，不再让模型只给一个“full/partial/none + confidence”；
3. **策略层**：把 decision 映射成“回答 / 有限支持 / 拒答”，显式处理 `partial`、`degraded`、`conflict`；
4. **生成后支持检查（可选，第二道防线）**：NLI/claim 支持，不通过时降级或标注。

一句话：**Ragagent 的“结构化判定 + 策略层”值得吸收；它的 claims/entity gate 不要吸收；Dify/RAGFlow 的“分数阈值”只能做前置过滤，不能当可答性判断。**

## 1. Ragagent 的闸门是怎么做的

### 1.1 分层

| 层 | 文件 | 作用 |
|---|---|---|
| 判定接口 | `judge/base.py` | `AnswerabilityJudge` 抽象；失败抛 `JudgeError`；`judge_safe()` fail-open 并标 `degraded=True` |
| 整段判定 | `judge/bailian.py` | LLM 输出 `required / present / decision / confidence / missing` |
| 策略层 | `judge/policy.py` | decision → 答/不答；按 provider 配阈值；`degraded` 不参与阈值 |
| 要素核验 | `judge/claims.py` | 模型只判要素，代码用覆盖率算 decision（实验，未赢） |
| 实体闸门 | `judge/entity.py` | 关键实体字面存在性检查（实验，已证伪） |
| 退避回答 | `answer/fallback.py` | 证据不足不硬拒，给“有限支持”回答（产品语义选择） |

### 1.2 整段判定的关键设计

`judge/bailian.py` 的 prompt 要求模型按步骤：

1. 从问题拆出回答所需的要素（实体、数值、条件、时间、比较维度）；
2. 逐项检查片段是否明确给出；
3. `decision` 由覆盖情况决定：
   - 全部覆盖且无歧义 → answerable
   - 只覆盖一部分 → partial
   - 覆盖为空或只是同主题 → unanswerable
4. `confidence` 必须落在与 decision 对应的区间（answerable 0.80–1.00，partial 0.40–0.70，unanswerable 0.00–0.30）。

证据格式（`format_evidence`）：

- 子块正文优先，父块只作为剩余预算内的补充；
- 预算单位是 **token 估算**，不是字符；
- 最多 8 条证据。

但它有一个实现坑：`max_tokens=2500` 是**每条证据**的预算，不是总预算；8 条最多可能塞进约 2 万 token。它的注释说“证据预算”，代码不是总预算。

### 1.3 策略层

`judge/policy.py`：

- `degraded`（判定器失败）直接放行，不当作“零置信”；
- `min_confidence` 按 provider 配置；
- `confidence_scale` 记录量纲（banded / coverage / probability），避免拿一个 0.5 套所有判定器；
- `accepts()/summarize()` 可以拿已有 L2 记录离线重算，不重跑 LLM。

### 1.4 实测数字（Ragagent 自己的语料）

| 方案 | AUC | 正例接受 | 负例漏过 | p50 |
|---|---:|---:|---:|---:|
| 人工 100 条，整段判定（deepseek） | 0.929 | 88% | 14% | — |
| 人工 formal 30 | — | 66.7% | 23.8% | — |
| 人工 domain_out 30 | — | — | 6.9% | — |
| 合成 v4，整段判定 | 0.987 | 97.4% | 29.8% | 738ms |
| 合成 v4，要素核验 | 0.947 | 100% | 46.8% | 1186ms |
| 实体闸门 | 0.720 | 45.6% | — | — |

结论：

- 整段判定是它当前最好的默认方案；
- **要素核验没有赢**（更愿意答，真假接受一起涨）；
- **实体闸门失败**（正例接受从 97.4% 掉到 45.6%，AUC 从 0.987 掉到 0.720）；
- 它的 formal 漏过 23.8%，说明“正式问法”仍然是难点，不是换成某个模型就能解决。

## 2. 同类产品怎么处理“能不能答”

| 产品/框架 | 闸门时机 | 默认机制 | 优点 | 局限 |
|---|---|---|---|---|
| **Dify** | 检索时 | 知识库/节点 **Score Threshold**，低于阈值的 chunk 直接丢弃；空回答靠 prompt/工作流 | 简单、便宜、可解释 | 分数是“相关性”，不是“证据充分性”；阈值要按语料调；没有“答不出”的分类 |
| **RAGFlow** | 检索时 | `similarity_threshold`（默认 0.2）+ **Empty response** 文案 | 同样简单；可配置空回答 | 阈值低时无关内容照样进；没有 LLM 证据判定 |
| **LlamaIndex** | 生成后 | `FaithfulnessEvaluator` / `AnswerRelevancyEvaluator` 等评估器；guardrails 需额外接 | 评估维度成熟 | 默认不是运行时闸门；是“事后打分”，不是“事前决定答不答” |
| **Amazon Bedrock Guardrails** | 生成后 | Contextual grounding check：grounding / relevance 阈值，BLOCK 或 OBSERVE | 与模型解耦、可观测、可阻断 | 已经生成完才检查；有额外延迟/成本；不解决“该不该检索/该不该答” |
| **Azure AI Content Safety** | 生成后 | Groundedness detection（preview） | 平台化、可接审核流 | 同上，偏“事后检测” |
| **Vectara** | 生成后 | HHEM 事实一致性分数（0–1） | 有校准分数、可解释 | 同样是生成后；分数不是“可答性” |
| **LangChain** | 自己拼 | 无内置可答性闸门；fallback / guardrails / 自定义 chain | 灵活 | 没有默认最佳实践，容易拼成“只看分数” |

共同点：

- **大多数产品默认是“检索分数阈值 + 空回答/提示”**，不是“证据充分性 LLM 判定”；
- 做得更细的，多是**生成后 groundedness**（Bedrock/Azure/Vectara），而不是生成前 gate；
- Ragagent 的“结构化判定 + 策略层”比这些默认方案更细，但也更贵、更需要评测。

## 3. 研究里的几条路线

| 路线 | 做法 | 对本项目的可用性 |
|---|---|---|
| **Self-RAG** | 训练模型生成 reflection token，自己决定检索/批评/选择 | 需要训练/改模型，不适合当前“别在模型上下功夫” |
| **CRAG** | 轻量 retrieval evaluator 判“正确/错误/模糊”，错误时触发 web search/重写 | 思路可借：先判证据质量，再决定补检索；但会引入 web 与额外组件 |
| **Adaptive-RAG** | 用 query 复杂度分类器决定检索深度 | 解决“检索多深”，不解决“证据够不够答” |
| **RAGate** | 判断对话是否需要 RAG（不是证据是否充分） | 不适用于“文档问答可答性” |
| **SQuAD 2.0** | 带“不可答”标签的 benchmark | 可作为评测集设计参考，不是运行时方案 |

结论：**没有现成的、可直接替换的“通用可答性闸门”**。最现实的路线还是“结构化 LLM 判定 + 策略层 + 离线校准”。

## 4. 对照：traceRag 现在的闸门

当前实现（`src/tracerag/answer/gate.py`）：

- LLM 输出 `full/partial/none + confidence + missing`；
- `threshold` 只把 `full` 降成 `partial`，`partial` 永远不会降成 `none`；
- 只看前 5 条证据，每块最多 1400 字符；
- judge 解析失败按 `partial` 处理，没有 `degraded`；
- 没有冲突/支持检查。

全云基线 L2：

| 子集 | AUC | 接受率 | 漏过率 |
|---|---:|---:|---:|
| all | 0.825 | 0.760 | 0.100 |
| formal | 0.786 | 0.667 | 0.095 |
| domain_out | 0.897 | 1.000 | 0.103 |

问题不是“分数低一点”，而是：

1. **阈值语义不对**：调它不控制拒答率；
2. **证据窗口太窄**：5 条 ×1400 字符，长条文/表格后半段看不到；
3. **partial 永远放行**：明明只覆盖一部分，仍然回答；
4. **没有 degraded/冲突/支持**：judge 坏了、证据矛盾、答案没被支持，都没有第二道判断。

## 5. 建议方案：四层闸门 v2

### 5.1 L0 确定性前置

只做不需要模型的判断：

- 没有召回证据 → `unanswerable`；
- 问题为空/只有停用词 → 拒绝或要求澄清；
- 所有候选都被过滤/解析降级 → `degraded`；
- 检索候选数低于下限 → 标记 `low_recall`，但不直接判不可答（检索分数不能当可答性，Ragagent 实测 AUC 约 0.557）。

### 5.2 L1 结构化证据判定

让 LLM 输出**可核对的结构**，而不是只给一个三分类：

```json
{
  "decision": "answerable|partial|unanswerable",
  "required_facts": ["回答所需的要素"],
  "covered_facts": [{"fact": "...", "evidence": [1, 2]}],
  "missing_facts": ["缺少的要素"],
  "conflict": {"present": false, "pairs": []},
  "confidence": 0.0
}
```

规则：

- `decision` 由“required 是否被 covered”决定，不由模型拍一个总分；
- `evidence` 必须来自给定编号；
- `conflict` 显式标出互相矛盾的证据对；
- `confidence` 只用于 telemetry，**不作为概率阈值**；
- 证据预算用**总 token**，不是每块 2500；
- 给全部 `max_items` 条证据（默认 8），子块优先、父块补充，不再硬编码 5 条。

### 5.3 L1.5 策略层

把“判定”和“呈现”分开：

| 判定 | 冲突 | 策略 |
|---|---|---|
| answerable | 无 | 正常回答 |
| answerable | 有 | 回答但显式说明冲突，或按配置拒答 |
| partial | 无 | strict：拒答并说明缺什么；balanced：有限支持回答；helpful：退避回答 |
| unanswerable | 任意 | 拒答；helpful 模式可给“相关材料”但不编结论 |
| degraded | 任意 | fail-open + `degraded=true`，回答或退避；不能当成“零置信” |

产品必须先选一个默认模式：

- **strict**：少答、少错，适合制度/合规；
- **balanced**：能答就答，partial 明确标注缺什么（推荐起点，接近当前行为）；
- **helpful**：尽量给相关材料，适合客服/探索。

### 5.4 L2 生成后支持检查（可选，第二道防线）

- NLI/claim 级检查：答案的每句是否有引用、引用是否支持；
- 不通过 → 降级为“有限支持”或标注“未核实”；
- 只记录/告警，还是阻断，按产品定；
- 不要把它当唯一的 gate：它发生在生成后，已经花了成本。

### 5.5 评测与校准

- **L2**：固定 accept 看 leak，或固定 leak 看 accept；按 formal/domain_out 分组；bootstrap CI；样本指纹；
- **L3**：拒答正确率、答案正确率、引用支持率、冲突题最终选择；
- **在线**：gate 延迟、成本、degraded 率、拒答率、leak 率；
- 目标（建议，需用数据验证）：formal 接受率 ≥75%，leak ≤10%，整体 AUC ≥0.85；L3 答案正确率不低于全云基线 0.76。

## 6. 为什么不选其他方案

| 方案 | 为什么不选 |
|---|---|
| 只调检索分数阈值 | 分数是相关性，不是充分性；Ragagent 实测检索分数对可答性的 AUC 约 0.557；Dify/RAGFlow 用它是因为便宜，不是因为它准 |
| 继续调 confidence 阈值 | 当前 confidence 是 banded/不可比，旧校准 AUC 0.28；调它不会按预期改变拒答率 |
| 要素核验（claims）作为默认 | Ragagent S1 实测 AUC 0.947、漏过 46.8%，比整段判定更差 |
| 实体闸门 | Ragagent 实测正例接受 97.4%→45.6%，AUC 0.987→0.720，已证伪 |
| 训练一个 gate 分类器 | 当前 L2 只有 100 条（formal 正例 9 条），标签不足；先把评测集做扎实 |
| 只做生成后 groundedness | 已经生成完才拦，成本和延迟都花了；应作为第二道防线，不是第一道 |
| Self-RAG / 改模型 | 需要训练/改模型，用户已明确“别在模型上下功夫” |

## 7. 实施顺序（建议）

### Phase 0：先把评测做扎实（1–2 天）

- 给 L2 runner 补 `schema/level/sample_sha1` 和 CI；
- 把 L2 样本扩到 200–300，formal/domain_out 各至少 30 条负例；
- 冻结一版 L2 基线，后续所有 gate 改动都和它比。

### Phase 1：结构化判定 + 策略层（2–3 天）

- 改 `answer/gate.py`：结构化 JSON、总 token 预算、全部 evidence、`degraded`；
- 新增 `GatePolicy`：strict/balanced/helpful；`partial→none` 可配；`conflict` 显式处理；
- 单测覆盖：无证据、partial、degraded、冲突、解析异常；
- 不改检索、不改模型。

### Phase 2：离线重放与校准（2 天）

- 新增 `eval-gate`：用已有 L2 记录重放策略，扫 accept/leak，不重跑 LLM；
- 选一个工作点；用 bootstrap CI 判断差异是否超过噪声；
- 更新 L2 基线。

### Phase 3：第二道防线（2–3 天）

- NLI/claim 支持检查接入 trace（先只记录，不阻断）；
- 冲突题单独评测（正确 + 错误材料同时给）；
- shadow 回放 → 小流量 canary → 护栏回滚。

## 8. 需要产品先决定的事

1. **partial 到底答不答？** 这是产品语义，不是模型能力；strict/balanced/helpful 三选一。
2. **误拒和误答哪个更贵？** 制度问答通常误答更贵；客服通常误拒更贵。
3. **能不能接受 gate 多一次 LLM 调用？** 当前已有一次；结构化输出不会显著增加 token，但需要更长的输出。
4. **L2 标注能不能补？** 没有 200+ 条、分好 formal/domain 的样本，调不出可信的工作点。

## 9. 参考

**Ragagent（本地）**

- `services/rag/src/rag/judge/base.py`、`bailian.py`、`policy.py`、`claims.py`、`entity.py`
- `services/rag/src/rag/answer/fallback.py`
- `docs/EVAL.md` §8.3（要素核验没有赢）、§8.6（实体闸门失败）
- `_docs/audit-corpus-assumptions-findings-2026-12-07.md`

**外部产品/文档**

- [Dify Knowledge Retrieval](https://docs.dify.ai/en/self-host/use-dify/nodes/knowledge-retrieval)
- [RAGFlow Search Settings](https://ragflow.io/docs/v1.0.0/search_settings)
- [RAGFlow Quickstart（Empty response）](https://ragflow.io/docs/v1.0.0-rc3/)
- [LlamaIndex Evaluating](https://docs.llamaindex.ai/en/v0.10.17/understanding/evaluating/evaluating.html)
- [Amazon Bedrock Guardrails](https://docs.aws.amazon.com/bedrock/latest/userguide/guardrails-tiers.html)
- [Azure AI Content Safety（Groundedness detection）](https://learn.microsoft.com/en-us/azure/ai-services/content-safety/overview)
- [Vectara Hallucination Evaluation](https://docs.vectara.com/docs/hallucination-and-evaluation/hallucination-evaluation)

**研究**

- [Self-RAG](https://arxiv.org/abs/2310.11511)
- [CRAG](https://aclanthology.org/2026.findings-aacl.151.pdf)
- [Adaptive-RAG](https://arxiv.org/abs/2403.14403)
- [RAGate](https://research.birmingham.ac.uk/en/publications/adaptive-retrieval-augmented-generation-for-conversational-system/)
- [SQuAD 2.0](https://arxiv.org/abs/1806.03822)

## 10. 一句话

**Ragagent 证明了“结构化证据判定 + 策略层”比“分数阈值 + 一个 confidence”更靠谱，但也证明了 claims/entity gate 不该上；traceRag 应该抄它的结构和策略，不抄它的实验开关，更不要回去调分数阈值。**
