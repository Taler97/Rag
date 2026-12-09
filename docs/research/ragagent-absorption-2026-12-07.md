# Ragagent 可吸收项调研（面向 traceRag）

> 日期：2026-12-07　｜　范围：`E:\Ragagent`（Ragagent，包名 `rag` / CLI `rag-ir`）→ `E:\Rag`（traceRag，包名 `tracerag`）
> 方法：只读审计两仓代码、报告、文档；实跑测试；**未修改任何代码**。
> 口径：本文说“可吸收”指**机制、口径、资产**，不指整包代码。所有收益必须用 Rag 自己的语料与评测复现；Ragagent 上的数字不能直接搬。

---

## 0. 结论

**有，而且值得吸收；但不是“把 Ragagent 搬过来”。**

Rag 的服务壳（Gateway / Query / Ingest / Eval / Auth / trace / shadow / canary / 蓝绿）比 Ragagent 完整，反向移植没有意义。Ragagent 真正稀缺的是**让数字可信的机制**：入库前可证伪、向量空间可回滚、评测口径可对账、负结果留档。Rag 当前缺的正是这几块，而且缺口都不大。

按“改动小 × 影响 README 承诺”排序，先做这 5 件：

| 顺序 | 吸收项 | 解决的问题 | 工作量 |
|---|---|---|---|
| 1 | **A1 引用语法与 claim 归属** | `[1,2]`、`[3-5]` 现在完全不被识别，“越界引用 = 0” 是假阴性 | S（≤0.5d） |
| 2 | **A2 向量空间指纹守卫** | `fingerprint()` 只有测试在调用；改 query 前缀会静默混空间 | S |
| 3 | **A5 IR 语义校验** | Rag 只读 IR、不校验；Ragagent 的 I2（解析可证伪）在 Rag 侧不成立 | S |
| 4 | **A3 评测报告口径 + compare 门禁** | 报告没有样本指纹/置信区间；失败样本会退出分母 | M（1–2d） |
| 5 | **A6 库健康检查 `doctor`** | 缺向量、缺 HNSW 索引、多空间混存都没有检查 | S |

再加一条**第 0 项 A0：写“适用范围/承诺表”**（S）。Ragagent 的 24 条语料假设审计证明：不写承诺表，代码里的默认值就会变成没人负责的“通用结论”。

**一句话**：Ragagent 把“数字可不可信”做成了机制，Rag 把“系统能不能服务人”做成了机制；吸收前者，不要动后者的形态。

### 0.1 三个判断

1. **Rag 的强项不要回退。** HTTP 服务、鉴权、trace、归因、灰度回滚、蓝绿重建、CI 都是 Ragagent 没有的；吸收时只带“质量内核”，不带 CLI 单进程、单 `schema.sql`、全局锁模型服务。
2. **Ragagent 的默认值不能当结论。** 它自己已经证伪了三条：实体闸门（正例接受 97.4% → 45.6%、AUC 0.987 → 0.720）、要素核验（S1 未赢）、词法混合（A/B 无收益）。这些只能作实验开关。
3. **先修尺子，再量收益。** 目前 `eval-rgb` 的 `none` 分支会把拒答覆盖成生成答案（见 B1），`eval-l1` 会把未解析的 qrels 从分母里去掉（B2）。不修这两处，A8/A10 的“提升”无法解释。

### 0.2 项目红线：不为单一语料特调（本次调研的硬约束）

这条红线优先于本文所有“收益”判断：

- **禁止**：为论文语料维护“固定表述 / 参考文献 / 短块”的语义黑名单；按语料类型写 `if paper / contract / ...` 分支；把在某个语料上调好的阈值或规则写成全局默认；用“这个场景就是这样”解释默认行为。
- **允许**：文档结构层面的通用规则（页、标题层级、页眉页脚作为版式角色）；中性默认 + 显式配置；用评测集做校准（校准是测量，不是把语料写进产品）；在 README 声明适用范围（声明边界不等于为边界特调）。
- **判据**：每条新规则都要回答“换一种语料，它会不会在没人注意时继续生效？”如果会，且理由不是结构/协议层面的通用事实，就不进默认路径。

因此本文把 Ragagent 的“索引卫生（论文 References / 短块过滤）”从建议里删除；A12 合成集只作为离线测量工具；A5/A8 的默认值必须保持中性，禁止内置任何语料画像。该红线已写入 `CONTRIBUTING.md §5.1`。相应地，A3/A9 的评测至少要覆盖两类形态（分页正文 + 非分页/表格），否则“通用”无法被证明；只在单一语料上成立的改进，不得写进默认路径。

---

## 1. 调研口径与两仓关系

两仓是**同源双支**，不是新旧关系：

| 事实 | Ragagent | Rag（traceRag） |
|---|---|---|
| git 起点 | 2026-12-04 基线快照，代码早于 git | 2026-11-30 初始化，重写 |
| 形态 | CLI + 本地模型服务；无 HTTP/鉴权/CI | 8 个 compose 服务 + Go Gateway + CI |
| 评测 | L1/L2/L3、锚点、合成集、compare | L1、RGB、探针、shadow/canary、归因（L2/L3 为一次性报告，未固化成命令） |
| 测试实跑（本次） | **174 passed / 1.76s** | **100 passed, 5 skipped / 2.72s** |

Ragagent 仓库里已有一份横向对比 `_docs/compare-ragagent-vs-rag-2026-12-07.md`（不在本仓库）。本文在它基础上做三件事：

1. 把“建议搬”拆成**可验收的改动**（落点文件、验收指标、依赖顺序）；
2. 补了 5 个它没写到的发现：`replace_document` 级联删除旧空间向量、`fingerprint` 是死代码、gate 只看 5 条证据、切块缺硬上限、`eval-rgb` 的拒答分支失效；
3. 明确“**不要吸收**”的清单，避免把 Ragagent 已证伪的实验再走一遍。

---

## 2. 可吸收清单

总览：

| ID | 能力 | Rag 现状 | 来源（Ragagent） | 优先级 | 工作量 |
|---|---|---|---|---|---|
| A0 | 适用范围/承诺表 | 无 | `README.md` 的“适用范围”表 | P0 | S |
| A1 | 引用编号语法 | 只认 `[n]` | `answer/citations.py` | P0 | S |
| A2 | 向量空间指纹 | 有函数、无调用 | `embedding/spec.py`、`retrieval.py` | P0 | S |
| A3 | 评测口径/compare | 无指纹、无 CI、分母会缩 | `rag_eval/reports.py`、`compare.py`、`metrics.py` | P0 | M |
| A4 | 闸门策略 | 阈值近乎失效、只看 5 条 | `judge/policy.py`、`judge/base.py` | P1 | M |
| A5 | IR 语义校验 | 无 | `ir/validate.py` | P0 | S |
| A6 | 库健康检查 | 无 | `rag_eval/orphans.py` | P1 | S |
| A7 | 向量空间运维 | 单全局 HNSW、无 reembed | `reembed.py`、`store/db.py` | P1/P2 | L |
| A8 | 切块硬上限 | 英文长句可突破 `max_tokens` | `chunking/structure.py` v2 | P1 | S/M |
| A9 | 双轨锚点 | locator 单轨、探针绑 chunk_id | `rag_eval/golden.py` | P1 | M |
| A10 | 父块进上下文 | 整节替换子块 | `_docs/l3-ablation-2026-12-07.md` | P2 | M |
| A11 | L3 要点覆盖率 | 只有 RGB 正确率 | `rag_eval/l3.py` | P2 | M |
| A12 | 合成集方法 | 无 | `rag_eval/synth.py` | P3 | L |

### A0　适用范围/承诺表（S）

**Rag 现状**：README 写“可证明/可回滚/可增长”，但没有一行说明这些承诺在什么语料、什么模型、什么规模上成立。测试数也已经漂移（README 写 99 passed，实际 100）。

**Ragagent 做法**：README 有一张“适用范围（承诺，不是描述）”表，逐项写“成立范围 / 换掉的后果 / 怎么换”；并有一条判据：

> 一条假设写在这张表里就是**承诺**；没写就是**泄漏**。

**吸收方式**：

- 在 `README.md` 或 `docs/scope.md` 增加表：语料（33 文档 / 1001 chunk）、语言（中文优先，英文可跑但回答格式仍是中文）、解析（分页文档 + 未来 Docling）、规模（千级 chunk，HNSW 损失不可测）、判定器（deepseek-chat，阈值只对当前置信度尺度成立）、探针（30 条，单条翻转 3.3pp）、评测集来源（机器 query 会高估）。
- 这张表是**声明边界，不是为边界特调**；“怎么换”必须落到通用机制（配置/重建/重评），不能写成“论文语料专用规则”。
- 再加一张“承诺 → 代码 → 测试”表，把“可证明/可回滚/可增长”这类口号落到文件和测试名；没有测试的承诺标“未验证”。
- 每次改默认值/换模型，先改这张表，再改代码。

**验收**：README 中每条能力声明都能指向一个测试或一条“已知限制”；不再出现“99 passed”这类可核对却写错的数字。

**风险**：低。唯一成本是每次变更要维护。

---

### A1　引用语法与 claim 归属（S，P0）

**Rag 现状**：

- `src/tracerag/answer/citations.py:10`：`_CITATION = re.compile(r"\[(\d+)\]")`，只认单个 `[n]`。
- `src/tracerag/answer/support.py:21`：同一个正则，`_citation_indices()` 也只认 `[n]`。
- 后果一：模型写 `[1,2]` 或 `[3-5]` 时，`check_citations()` 的 `unknown` 恒为空——“越界引用 = 0”是假阴性。
- 后果二：`check_answer_support()` 把 `[1,2]` 的 claim 判成没有引用（`unattributed`），NLI 支持率被系统性低估。

**Ragagent 做法**：`answer/citations.py:15-38` 把列表与区间展开：

```python
_CITATION_RE = re.compile(r"\[(\d+(?:\s*[,，、\-–—]\s*\d+)*)\]")
_RANGE_RE = re.compile(r"(\d+)\s*[-–—]\s*(\d+)")
_MAX_RANGE = 100  # [1-999999] 不能撑爆校验
```

`extract_citation_indices()` 按出现顺序去重；`check_citations()` 复用同一份展开结果。

**吸收方式**：

1. 在 `answer/citations.py` 提供唯一的 `extract_citation_indices(answer) -> list[int]`；
2. `check_citations()` 改用它；
3. `answer/support.py::_citation_indices()` 与 `split_claims()` 的引用剥离也改用它；
4. 评测报告增加 `citation_unused`（over-citation 信号），不只统计 `unknown`。

**验收（单测）**：

| 输入 | citations | unknown | used |
|---|---|---|---|
| `答案[1]` | 1,2 | `[]` | `[1]` |
| `答案[1,2]` | 1,2 | `[]` | `[1,2]` |
| `答案[3-5]` | 1,2,3,4,5 | `[]` | `[3,4,5]` |
| `答案[1，2]`（全角逗号） | 1,2 | `[]` | `[1,2]` |
| `答案[1-999999]` | 1 | `[999999]` | `[1, 999999]`（区间超限只取两端） |
| `答案[0]` | 1 | `[0]` | `[0]` |

**风险**：`[2024]` 这类年份会被当作引用；现有实现也一样，保持行为，不额外引入启发式。

---

### A2　向量空间指纹守卫（S，P0）

**Rag 现状**：

- `core/contracts.py:37-48` 已经实现 `EmbeddingSpec.fingerprint()`；
- 但全仓只有 `tests/test_contracts.py` 调用它，`retrieve()` 和 `ensure_spec()` 都不比较指纹；
- `store/documents.py:20-35` 的 `ensure_spec()` 用 `ON CONFLICT DO UPDATE` **覆盖** `spec`；`retrieval/search.py:43-46` 只比较 `spec_id`；
- `core/config.py:31-39` 的 `EmbeddingConfig` 没有 `normalize` / `max_tokens` / `extra`，这些字段永远取默认值。

**会怎么坏**：把 `query_prefix` 从中文指令改成空串（或反过来），`spec_id` 仍是 `qwen3-embedding-0.6b@1024@v1`，旧向量与新查询落进不同语义空间，但系统完全不报错；召回悄悄变差，所有 trace 仍显示同一个 spec。

**Ragagent 做法**：`embedding/spec.py:62-79` 的 `fingerprint_mismatch()` 在检索入口比较库中指纹与当前配置，不一致直接拒绝：

```python
stored = db.get_spec(conn, active)
problem = fingerprint_mismatch(stored, embedder.spec)
if problem:
    raise ValueError(problem)
```

**吸收方式（比 Ragagent 再严一点）**：

1. `store/documents.py` 增加 `get_spec(conn, spec_id)`；
2. `retrieval/search.py` 在 spec_id 校验之后比较指纹；不一致抛 `ValueError`，消息里给出“回退配置或重建”的动作；
3. `ensure_spec()` 不要无条件覆盖：若库里已有该 spec_id 的指纹且 `chunk_embeddings` 有行，拒绝写入并提示先重建；没有向量时才允许更新（Ragagent 的 `ensure_spec` 也是 upsert，换配置后入库一次就能绕过自己的检查——吸收时不要把这个问题一起带走）；
4. `EmbeddingConfig` 增加 `normalize`、`max_tokens`、`extra`，由 `spec_from_settings()` 传入；改这些字段必须同时 bump `revision`，写进配置注释。

**验收**：

- 单测：同一 spec 通过；改 `query_prefix` 后 `retrieve()` 抛错；改 `normalize` 后指纹变化；
- 集成：先入一份文档，改前缀，再入第二份 → 第二份入库被拒绝，旧库仍可查；
- 旧库缺 `fingerprint` 字段时跳过检查（避免升级即不可用）。

**工作量**：S；不需要迁移（`spec` 是 jsonb）。

---

### A3　评测报告口径 + `compare` 门禁（M，P0）

**Rag 现状**：

- `src/tracerag/cli.py:297-396` 的 `eval-l1` 报告只有 `config.queries / unresolved_queries` 和 `groups`；
- `cli.py:320-325`：qrels 解析不到的 query 直接 `continue`，**不计入分母**；`unresolved_queries` 只是计数，不参与判定；
- 没有样本指纹、没有置信区间；换一批 query 后两个数字仍会被放在一起比；
- 没有 `compare` 命令；`probes.py:93-116` 只有固定 5pp / 1.5x 的点估计门禁，30 条探针单条翻转就是 3.3pp，5pp 门禁实际只能抓 ≥2 条翻转，且不知道置信区间。

**Ragagent 做法**：

- `rag_eval/reports.py:37-45`：`sample_fingerprint(qids)` = 排序后 qid 集合的 sha1 前 12 位，写进 `config.sample_sha1`；
- `rag_eval/compare.py:13,46-52`：同一指标集按容差比较；速率指标带“单条翻转”容差（`1/n`），超过才算回归；spec 或 sample 不同时打印警告；
- `rag_eval/metrics.py:72-110`：bootstrap CI（hit@k、AUC）；
- `rag_eval/l2.py:115-116,146-152`：失败样本不从分母消失，`requested / failed / error_rate` 一起报。

**吸收方式**：

1. 所有报告加统一头：`schema: 1`、`created_at`、`config.spec_id`、`config.chunker_version`、`config.sample_sha1`、`config.n_requested`、`config.n_scored`、`config.unresolved`；
2. `eval-l1` 同时输出两套口径：`scored`（只算解析成功的）与 `all_requested`（未解析按 miss=0）；`unresolved_rate > 2%` 时打印警告并返回非 0（可配）；
3. 每个 group 加 hit@1/hit@5 的 bootstrap 95% CI（重采样 query，seed 固定）；
4. 新增 `tracerag eval-compare OLD NEW --tolerance 0.02`：打印 Δ、单条翻转容差、spec/sample 不一致警告；回归项 > 0 时退出码 1；
5. `probe` 报告加 `n`、CI、单条翻转值；门禁文案改成“点估计下降 + 是否超过 1 条翻转/CI”，不要只报 0.05。

**验收**：

- 同一 query 集重复跑两次 → `sample_sha1` 相同；删一条 query → 指纹变化 + compare 警告；
- 构造一个 hit@1 下降 1 条的 30 条报告 → compare 判“波动（≤1 条）”，不判回归；下降 3 条 → 判回归、退出码 1；
- `eval-l1` 有 5 条 unresolved 时，`n_requested=300`、`n_scored=295`、`unresolved_rate=1.7%` 同时出现；
- 报告里有 CI，且 n=30 时 CI 宽度被显式打印出来。

**风险**：M；会改变现有报告的消费方式，旧报告需要兼容（`flatten` 按缺省值处理）。

---

### A4　闸门策略：`degraded` 哨兵 + 证据窗口 + 离线阈值重放（M，P1）

**Rag 现状**：

- `answer/gate.py:92-93`：`threshold` 只把 `full` 降成 `partial`，`partial` 永远不会降成 `none`；`none` 只在“没有证据”或模型自己判 none 时出现；
- `gate.py:79-90`：judge JSON 解析失败时返回 `partial / 0.3`，没有“判定器失败”的标记，trace 无法区分“模型说部分可答”与“判定器坏了”；
- `gate.py:32-37`：`_compact_evidence(..., limit=5)` **只看前 5 条**，而 `assemble` 默认最多放 8 条；第 6–8 条证据永远不参与可答性判断；
- 每块只给 `body[:1400]` 字符，不是 token；
- `bench/reports/l2_gate_calibration_2026-11-30.json` 自己已经测出 `confidence_auc = 0.2806`（置信度与可答性**负相关**），说明在当前判定器上 `confidence` 不是可答性概率，不能直接当拒答阈值。

**Ragagent 做法**：

- `judge/base.py:40-56`：`judge_safe()` 失败时返回 `degraded=True` 的“无意见”，策略层不把它当 0 置信；
- `judge/policy.py:65-79`：`degraded` 直接放行；阈值按 provider 配置；`confidence_scale` 记录量纲（banded / coverage / probability）；
- `judge/policy.py:104-131`：`accepts()` / `summarize()` 可以**不重跑 LLM**，把已有 L2 记录按新阈值重算接受率/漏过率。

**吸收方式**：

1. `GateDecision` 增加 `degraded: bool = False`；judge 异常/解析失败时置 true，并保留原因；
2. 策略层改成显式函数（`apply_gate_policy(decision, policy)`）：`degraded` 不参与阈值；`none` 保持；`full` 低于阈值降 `partial`；是否允许 `partial→none` 作为独立开关，默认关闭；
3. gate 的证据集合与最终引用集合对齐：把 `assemble()` 的 `max_items` 条证据（或至少同样的 1..n 编号）传给 judge，按 token 预算而非硬编码 `limit=5` 截断；
4. 新增 `tracerag eval-gate --report <l2.json> --threshold 0.6`：复用报告里的 `decision/confidence`，输出 accept/leak/AUC 与扫描表，零 LLM 成本；
5. 配置加 `gate.confidence_scale`、`gate.min_confidence_by_provider`，把“这个阈值在当前量纲上意味着什么”写进文档。

**验收**：

- 阈值从 0.5 扫到 0.9，`accept_rate` 与 `leak_rate` 随阈值上升而单调不增（允许平坦）；若出现反向/非单调，先修 `confidence` 语义，不要调阈值；
- 构造 judge 抛异常 → trace 里 `gate.degraded=true`，且答案不被拒；
- 把第 6 条证据设为唯一相关证据 → gate 能看到它（修掉 `limit=5`）；
- `eval-gate` 的报告与在线策略在同一输入上结果一致。

**风险**：M；会改变拒答率，必须先在 L2 校准集上出报告，再改默认值。

---

### A5　IR 语义校验 + `validate-ir`（S，P0）

**Rag 现状**：

- `src/tracerag/parsers/legacy_ir.py` 只有 `load_ir()`；`ingest_ir()` 直接切块、向量化、入库；
- Pydantic 只保证结构（页数、block id、order），不保证“解析真的成功”；
- Ragagent 的 I2 承诺（“空文本/乱码/坐标错位在入库前被拒绝”）在 Rag 侧目前没有对应实现；Rag 自己的“可证明”承诺也缺这一环。

**Ragagent 做法**：`ir/validate.py` 三个阈值 + `ParseRejected`：

- `MIN_CHARS_PER_PAGE = 20`（密排正文；有表格/图片的文档降级为 WARNING）；
- `MAX_MOJIBAKE_RATIO = 0.05`，且同时数 U+FFFD、私用区码点、连续问号（v1 只认 U+FFFD，是它自己审计出的 CA-19）；
- `MAX_EMPTY_TABLE_CELL_RATIO = 0.8`；
- bbox 页码与所在页不一致 → error。

**吸收方式**：

1. 移植 `validate.py`（改 import 为 `tracerag`），阈值放进 `ValidationLimits` + YAML（`ingest.validation`）；
2. `ingest_ir()` 切块前调用；错误直接拒绝，warning 写进 `IngestResult`；
3. 新增 `tracerag validate-ir --ir <path>`：只读，打印 findings，有 error 退出 1；
4. 对现有 33 份 legacy IR 先跑“报告模式”（不阻断），确认阈值不会误杀扫描件，再切强制模式。
5. 阈值只作 sanity check：默认值必须中性（不针对论文/合同/扫描件调），代码里不允许出现按语料类型分支，也不要为不同语料维护 profile 集；按部署调阈值属于运维配置，不是产品默认。

**验收（fixture）**：

| fixture | 期望 |
|---|---|
| 全文 3 字符 / 10 页 | `almost_empty` error（无表格/图片时） |
| 含 30% 私用区码点 | `mojibake` error |
| 含 `???` 连续 5 个 | `mojibake` error |
| bbox.page=3 但 block 在第 2 页 | `bbox_page_mismatch` error |
| 表格 90% 空单元格 | `table_mostly_empty` warning，不阻断 |
| 纯幻灯片/图册（有 figure） | `almost_empty` warning，不阻断 |

**风险**：S；现有语料可能有 1–2 份触发阈值，先报告模式跑一遍。

---

### A6　库健康检查 `doctor`（S，P1）

**Rag 现状**：只有 `probe` 测检索指标；没有检查“子块缺向量”“文档没有 chunk”“当前 spec 没有 HNSW 索引”“多空间向量混存”。缺索引不会报错，只会在语料上量后变成顺序扫描。

**Ragagent 做法**：`rag_eval/orphans.py` 把以下检查做成门禁（任一硬指标非 0 → 退出 1）：

- 子块在当前 spec 下缺向量；
- 文档没有任何 chunk；
- storage 目录与文档不一致（Rag 没有 storage 布局，可跳过）；
- 当前 spec 是否有 HNSW 索引（`has_embedding_index`）；
- `source_key` 为空的旧数据、重复 `source_key`（Rag 暂无该列，后续再加）。

**吸收方式**：新增 `tracerag doctor [--json]`：

```
documents / chunks
children_without_embedding(active_spec)
documents_without_chunks
active_spec_has_index
embeddings_under_other_specs: {spec_id: n}
index_versions_mismatch（可选）
```

硬失败：缺向量、无 chunk、active spec 无索引；软提示：其他 spec 有向量（说明发生过切换但未清理）。

**验收**：在测试库分别制造“删一条 embedding”“删索引”“多写一个 spec 的向量”，`doctor` 分别报出并退出 1/0。

**风险**：S；只读查询，不改数据。

---

### A7　向量空间运维：reembed + 每 spec 部分索引（L，P1/P2，需决策）

**Rag 现状（关键）**：

- `migrations/0001_init.sql:122-123` 只建一条**全局** HNSW 索引，不按 `spec_id` 分区；
- `store/documents.py:86` 的 `replace_document()` 先 `DELETE FROM rag.documents`，而 `chunk_embeddings.chunk_id` 是 `ON DELETE CASCADE`（`0001_init.sql:70-76`）——**重入一份文档会删掉它在所有 spec 下的向量**；
- 没有 `reembed` 命令；`activate-spec` 只能切换一个可能没有向量的空间；
- 冷变更目前靠 `rebuild --target-dsn` 蓝绿新库，旧库保留，所以“回滚”在**库级**是成立的；但 `active_spec`/`embedding_specs` 暗示的**库内切换**并没有真正实现。

**这会导致什么**：

- 若用 `ingest-ir` 在新 spec 下逐篇重入：每篇旧 spec 向量被级联删除；切到新 spec 后，尚未重入的文档从检索中静默消失；
- 若不切 `active_spec`：新写入的向量永远不被查询；
- 同一张 HNSW 图里混多个 spec 的向量时，`WHERE e.spec_id = ?` 是在索引扫描后过滤，候选可能不足 `LIMIT`（pgvector 默认 `ef_search=40`，且 Rag 从未 `SET` 过它），召回进一步下降。

**Ragagent 做法**：

- `store/db.py::ensure_embedding_index()`：按 spec 建**部分索引** `... WHERE spec_id = '<literal>'`，名字用 spec 的 sha1；`ensure_spec()` 时自动补；
- `reembed.py:25-72`：按 `(chunk_id, spec_id)` UPSERT，不删 chunk；全部写完后才 `set_active_spec`；支持 `--doc-ids` 灰度；
- `orphans.py` 把“当前 spec 有索引”做成门禁。

**吸收方式：先做决策，不要半吊子**

- **方案 A（短期，推荐先做）**：明确“冷变更只走蓝绿重建”。`activate-spec` 在目标 spec 缺少任意子块向量时拒绝；`doctor` 报多 spec 混存；文档删掉“库内一行切换”的暗示。工作量 S。
- **方案 B（若确实要库内切换/A-B 两个空间）**：
  1. 新增 `migrations/0007_per_spec_hnsw.sql`：为现有每个 spec 建部分索引，再 `DROP INDEX chunk_emb_v1_idx`（或保留到验证后）；
  2. `ensure_spec()` 调用 `ensure_embedding_index()`；
  3. 新增 `tracerag reembed --spec ... [--doc-ids ...] [--activate]`，按批 UPSERT，失败不切 active；
  4. `replace_document()` 改为“只删当前 spec 的向量 + 替换正文/块”，不要级联删光所有 spec（需要按 `spec_id` 先删 `chunk_embeddings`，再删 chunks）；
  5. 演练：两个 spec 共存 → 切换 → 回滚 → 不重算，hit@1 与单空间基线差在 CI 内。

**验收（方案 B）**：

- 两个 spec 的向量行数都等于子块数；`doctor` 显示两个部分索引；
- 切换只改 `active_spec`，不写向量；回滚 < 1 分钟；
- 同一 query 在两个空间的 top-10 都能返回满 10 条（不因过滤不足）；
- 旧 spec 行在重入文档后仍保留（级联问题回归测试）。

**风险**：L；建索引会锁表（千级 chunk 可接受，十万级要 `CONCURRENTLY` + 维护窗口）；方案 B 是一篇 ADR 的体量（建议 `docs/adr/0011-embedding-space-switch.md`）。

---

### A8　切块硬上限 + `drop_roles`（S/M，P1）

**Rag 现状**：

- `chunking/structure.py:20`：`_SENTENCE_RE = re.compile(r"(?<=[。！？；!?;\n])")`，**没有英文句号**；
- `_split_by_sentences()`（`:206-223`）在“单句就超过 `max_tokens`”时整段返回，`max_tokens` 只是建议；
- `_group_sections()`（`:146-169`）无条件丢弃 `HEADER/FOOTER`，而页眉里可能有编号、版本号等正文信息（不限于合同/表单）。

**Ragagent 做法（v2）**：

- 句界正则补西文句号，并避开 `3.5`、`Fig. 5`；
- `_hard_split()` 对无句界长段按 token 硬切，保证 `max_tokens` 是硬约束；
- `ChunkerConfig.drop_roles` 可配，默认只按**版式角色**丢 `HEADER/FOOTER`（不是按语料内容或关键词）；
- `CHUNKER_VERSION = "structure-v2"`，因为产出与 v1 不完全可比。

**吸收方式**：

1. 移植 `_SENTENCE_RE` 与 `_hard_split()`；`estimate_tokens` 已是同一套 CJK/4 字符估算，可直接复用；
2. `ChunkerConfig` 增加 `drop_roles`；`chunker_params()` 把它写进入库参数，便于回溯；不提供 paper/contract 预设，只有结构角色枚举；
3. bump `CHUNKER_VERSION` 到 `structure-v2`；
4. **先做 A9 再做 A8**：bump 版本会改 chunk_id，现有探针/部分 qrels 会失效。

**验收**：

- 3000 token 的英文长段 → 所有子块 `estimate_tokens <= max_tokens`；
- 含 `Fig. 5`、`3.5` 的英文段不被切碎；
- 设置 `drop_roles=()` 的 fixture 能保留页眉文本（验证开关有效，不给任何语料预置）；
- bump 前后同一 query 集的 L1 用锚点可比（见 A9）。

**风险**：S/M；`_hard_split` 可能切断语义，需在 L1/L3 上看一眼；CHUNKER_VERSION 变更要重跑基线。

---

### A9　双轨锚点：quote 回退（M，P1）

**Rag 现状**：

- `eval/locator.py` 用 `doc_content_hash + page + char_start/char_end` 映射 qrels，精度高，但依赖 `meta.char_spans` 与文档内容哈希；内容哈希一变（重 OCR、换解析器、normalize 文本），全部 qrels 变 `unresolved`；
- `eval/probes.py:29` 的 gold 直接绑 `chunk_id`，换切块器即失效；
- `eval-l1` 把 unresolved 排除出分母（B2），掩盖了这个问题。

**Ragagent 做法**：`rag_eval/golden.py:19-24,112-153` 双轨：

- 轨 1：`chunk_id` 精确命中（同一切块器，零成本）；
- 轨 2：同 `doc_id` + 页码 ±1 + 引文三元组覆盖 ≥ 0.6（`quote` 截 160 字）；
- 非分页语料（页码 0）自动跳过页码约束，避免退化成“同文档即命中”。

**吸收方式**：

1. 保留 locator 为**首选轨**（比 quote 更精确），增加 quote 轨作为回退；
2. qrels / probes 旁挂 `quote`、`doc_id`、`page_from`（可由 `build-anchors` 从当前库回填）；
3. `resolve_qrels()` 返回 `track`（`span` / `chunk_id` / `quote`），报告 `by_track` 计数；
4. `build-anchors` 命令：按 qid 把当前 chunk 的正文前 160 字写入 sidecar JSONL；不写回 DB，避免再加死表。

**验收**：

- bump `CHUNKER_VERSION` 后重切，同一批 qrels 全部解析（unresolved=0），`by_track.quote > 0`；
- 非分页 fixture（page=0）不会出现“同文档即命中”；
- 在 `doc_id` 稳定的前提下，人为改一个不影响答案的错别字 → doc hash 变，quote 轨仍能命中；改到答案句 → 不命中（预期）。

**风险**：M；quote 轨可能误命中相邻段落，必须保留 doc + 阈值 + 有页码时的页码约束。

---

### A10　父块进入上下文的方式 + `--child-only` 消融（M，P2）

**Rag 现状**：`answer/assemble.py:54` 用 `body = (item.parent_text or item.text)`——命中子块后**整节替换**；父块上限 1536 token，和子块共享同一个 6000 预算。

**Ragagent 的实测（n=90，同一批 qid 配对）**：

| 臂 | coverage_all |
|---|---|
| 基线（父块替换） | 0.687 |
| 不给父块（child-only） | 0.741（+5.1pp，13 胜 / 13 负 / 64 平，p=1.00） |

结论不是“父块有害”，而是“父块以**替换**方式进入固定预算，会挤掉其他证据”；同一份证据在 judge 层是“子块优先、父块补剩余预算”（**补充**），两条链路喂的东西不一致。

**吸收方式**：

1. 先给 `eval-rgb`（或新的 L3 runner）加 `--child-only`，在同一批 qid 上配对比较；
2. 若方向成立，把 `assemble` 改成“父块作为补充块”：
   - 子块正文始终保留；
   - 父块只在预算剩余时追加，且单独限额（如 ≤ 40% 预算）；
   - 或按“命中位置是否在父块内”决定是否回带；
3. trace 记录 `context_mode`（`parent_replace` / `parent_supplement` / `child_only`），否则归因无法解释差异。

**验收**：同 qid 配对的 coverage/answer_accuracy/citation 三项都报告胜/负/平与符号检验；不在不同样本上比聚合值。

**风险**：M；会改变所有上下文相关指标，必须和 A3 的 CI 一起看。

---

### A11　L3 要点覆盖率（M，P2）

**Rag 现状**：`eval-rgb` 用 `answer_matches()` 或 `judge_answer_correct()` 做二值正确率；没有“答案覆盖了多少个金标要点”的连续指标。

**Ragagent 做法**：`coverage_all`（分母是全部金标要点，拒答按 0 覆盖）与 `coverage_avg`；要点由原文抽取（`synth.py::points_system`），L3 报告 `coverage_all` 作为门禁口径。

**吸收方式**：

1. 在 Rag 的 golden 里加 `answer_points: list[str]`（30–50 条即可起步）；
2. L3 生成后让 judge 逐点判“答案是否覆盖”，输出 `coverage_all` / `coverage_avg`；
3. 拒答/空答案按 0 覆盖计入分母，不要从分母消失；
4. 报告同时给 `coverage_all`、`answer_accuracy`、`citation_unknown`，避免单一二值指标掩盖“答对一半”。

**验收**：同一批 qid 上，改动前后 `coverage_all` 的配对差与 CI 一起报；拒答样本不会让分母变小。

**风险**：M；LLM 判定需要校准，先人工抽 10–20 条核对。

---

### A12　合成集方法（L，P3，可选）

**Rag 现状**：机器 query 300 条 + 真人 query，依赖历史资产；没有“语料变化后自动造题”的能力。

**Ragagent 做法**（`rag_eval/synth.py:1-24`）：

1. 正例由 chunk 生成三种问法（formal / 口语 / 错别字），**用生产生成器自检**“原文能否回答”，答不出即删；
2. 负例要求模型给出“本库不存在的实体”，再回库做字符串核验；
3. 负例跑一次检索，按 top1 相似度分“难/易”；
4. 语言假设集中在 `lang.py`，不散落中文常量；
5. 明确声明：合成集只做**同集内相对比较**，效应量约放大 8 倍，不能宣称绝对质量。

**吸收方式**：只吸方法，不搬 25KB 实现和中文常量；做成离线脚本，写 sidecar JSONL，不写 `eval_*` 死表。先用 30–50 条验证自检通过率与人工一致率，再扩量。

**风险**：L；LLM 成本（Ragagent 6 臂 × 90 条约 7–9 元）与“考卷污染”风险都真实存在。

---

## 3. 不建议吸收

| 项 | 证据 | 处置 |
|---|---|---|
| **实体闸门**（EntityGate） | Ragagent 实测：合成集正例接受 97.4% → 45.6%，人工集 48.0%，AUC 0.987 → 0.720；它自己标注“实验开关，不进默认路径”（`judge/entity.py:16-21`） | 不吸收；最多作为离线消融 |
| **把要素核验（claims）设为默认判定** | `docs/EVAL.md §8.3`：S1 实验没有赢 | 不吸收为默认；保留现有 LLM gate |
| **把词法混合设为默认**（pg_trgm + RRF） | Ragagent 在中文语料 + 旧向量空间上 A/B 无收益；它自己把 `hybrid` 默认关，并承认“没证明有效” | 不吸收为默认；Rag 的 `retrieval.hybrid` 目前是死开关，删掉或只作实验 |
| **退避回答作为默认** | 这是产品语义变更（“不知道就拒” → “有限支持”），会改变拒答率与 L2 口径 | 若产品要，做成 `gate.refusal_mode=strict\|fallback` 显式开关；默认保持现状 |
| **索引卫生（论文 References / 短块过滤）** | Ragagent 自己更正：规则只适用于论文语料，且必须同时清洗考卷（`EVAL.md §8.9.1`） | **不吸收，也不做论文专用 profile**：这是典型的“为语料写语义规则”。若未来确需过滤，只能由部署方以通用、显式、默认关闭的配置实现，并证明不误伤其他语料 |
| **Ragagent 的运行形态** | 无 HTTP/鉴权/CI；单 `schema.sql`；模型服务一把全局锁；`E:\` 路径绑定 | 不吸收；Rag 的服务壳是优势 |
| **跨语料绝对阈值**（0.5 / 0.75 / 0.05） | Ragagent 审计 CA-03/CA-17 已证明同一个数在不同量纲/语料上不是同一件事 | 不照抄；阈值必须显式、可移植、可关闭，并用 Rag 自己的校准集证明；校准是测量，不是把语料规则写死 |
| **两仓指标横比** | 语料同源但 query 集、索引、判定器、口径都不同 | 不做排名，只做方向参考 |

### 3.1 通用性审查（按红线逐项自检）

| 项 | 是否含语料特调 | 结论 |
|---|---|---|
| A0 承诺表 | 否，只声明边界 | 保留；必须写“怎么换”，不能写“某语料专用” |
| A1 引用语法 | 否，模型输出格式 | 保留 |
| A2 指纹守卫 | 否，向量空间一致性 | 保留 |
| A3 评测口径 | 否，统计与报告 | 保留 |
| A4 gate 策略 | 机制通用；阈值需按部署校准 | 保留，但禁止把某个语料的校准值写成默认 |
| A5 IR 校验 | **有条件**：`20 字/页` 之类是启发式 | 默认中性、报告模式优先、禁止语料分支；按部署调阈值只作配置 |
| A6 doctor | 否，库一致性 | 保留 |
| A7 向量空间 | 否，迁移机制 | 保留 |
| A8 切块 | **有条件**：只允许按**版式角色**开关 | 默认只丢 HEADER/FOOTER；不做 References/短块等语义过滤 |
| A9 锚点 | 否，评测定位 | 保留 |
| A10 父块 | 否，上下文策略 | 保留，用配对实验决定 |
| A11 覆盖率 | 否，指标 | 保留 |
| A12 合成集 | 只作离线造题/测量 | 保留为工具，不进在线路径 |
| 索引卫生（论文） | **是** | 拒绝，见 §3 |

---

## 4. Ragagent 的 24 条语料假设审计，对 Rag 的命中

这张表是“方法论吸收”：把它的审计清单直接套到 Rag 上，命中的条目就是 Rag 自己的债。**审计的目的是消除默认路径里的语料假设，不是为每类语料加一个 profile**；每条修复都必须回到通用机制。

| CA | 主题 | 对 Rag 的判断 | 处置 |
|---|---|---|---|
| CA-01 | 词法混合被固化成常量 | **命中（半）**：`retrieval.hybrid` 无读者，`rrf_fuse` 只用于 rerank 融合 | 删字段或接实验，别留死开关 |
| CA-02 | fail-open 被策略反转 | **部分命中**：gate 异常回落 `partial`，但无 `degraded`；`eval-rgb` 的 none 分支还会被覆盖（B1） | A4 + B1 |
| CA-03 | 三种置信度尺度共用一个阈值 | **命中**：gate 用 confidence 阈值；自身报告 `confidence_auc=0.2806` | A4 |
| CA-04 | 字符预算冒充 token 预算 | **命中**：gate 每块 `[:1400]` 字符、最多 5 块（CA-12 同源） | A4 |
| CA-05 | 句界缺英文句号 | **命中**：`_SENTENCE_RE` 不含 `.` | A8 |
| CA-07 | 页码 ±1 在非分页语料退化 | 暂不命中（无锚点）；做 A9 时必须加页码守卫 | A9 |
| CA-08 | 每空间手写 partial HNSW，reembed 不建索引 | **命中**：Rag 只有一条全局 HNSW，且无 reembed | A7 |
| CA-09 | 实体闸门把字面存在性当可答性 | 未采用；不要采用 | 见 §3 |
| CA-10 | 查询前缀进 fingerprint，两套默认不一致 | **命中**：prefix 进 spec，但 fingerprint 只有测试在用；`ensure_spec` 会覆盖 | A2 |
| CA-11 | IR 强制“文档必须有页” | **命中**：`page_count>=1`、`Page.no>=1`；FAQ/聊天记录无法表达 | A0 写进范围；未来扩展 IR |
| CA-18 | “每页至少 20 字”当解析失败判据 | 仅移植 validate 时命中 | A5（阈值可配） |
| CA-19 | 乱码只认 U+FFFD | 移植时用 Ragagent 修复后的三形态检测 | A5 |
| CA-21 | 文档身份默认绝对路径 | **部分命中**：doc_id 来自 IR/路径，无 `source_key`；跨机重解析会产生新身份 | 后续 ADR；先写进 A0 |
| CA-23 | 三份文档与代码脱钩 | **命中**：README 写 99 passed，实际 100；I1/I2 类承诺强于实现 | A0 + 各吸收项 |
| CA-24 | 页眉页脚无条件丢弃 | **命中**：`_group_sections` 无条件丢 `HEADER/FOOTER` | A8 `drop_roles` |

> 其余 CA-06/13/14/15/16/17/20/22 主要落在合成集、fallback、claim 核验、解析器、模型服务默认值上：Rag 要么没有对应路径，要么实现已经更好（如模型服务 `/health` 从模型配置读 dim、rerank max 8192）。不逐一列。

---

## 5. 吸收顺序（按依赖，不按“看起来重要”）

### Wave 0　先修尺子（0.5 天）

| 项 | 内容 | 完成定义 |
|---|---|---|
| B1 | `eval-rgb` 的 gate 分支 | `gate.verdict == none` 时不再生成答案；`--nli-support` 下非 none 分支不出现未定义变量；加单测 |
| B2 | `eval-l1` 的未解析分母 | 报告同时有 `n_requested` / `n_scored` / `unresolved_rate`；>2% 警告/非 0 |
| 基线 | 冻结当前 L1/RGB/probe 报告 | 每份报告写 `sample_sha1`、`spec_id`、`chunker_version`、`created_at` |

B1 的细节（`src/tracerag/cli.py:650-682`）：`if gate.verdict == "none"` 只设置了 `answer/citations/check`，紧接着的 `if nli ... else` 会走 `else`，把拒答覆盖成生成答案；且 `--nli-support` 且 gate 非 none 时，`answer` 可能未绑定。修法是把生成逻辑放进 `else`，并在分支前初始化 `answer/citations/check/support`。

B2 的细节（`cli.py:320-325`）：`if not relevant: unresolved += 1; continue`——难样本恰好 locator 解析失败时，指标反而变好。Ragagent 的 L2 用 `requested / failed / error_rate` 保留失败样本，可照此改。

### Wave 1　低成本高收益（2–3 天）

**A1 + A2 + A5 + A6 + A0**，A3 先做报告头/分母/CI 最小版。

完成定义：

- 新增/修改的单测全绿，全套 `pytest` 全绿（当前基线 100 passed / 5 skipped）；
- `validate-ir` 能拒绝 6 类坏 fixture；
- `doctor` 在测试库能抓出缺向量/缺索引；
- `eval-l1` 报告有指纹、分母、CI；`eval-compare` 对构造的回归报告退出 1；
- README/`docs/scope.md` 有承诺表；
- 通用性审查：每条新增规则在“分页正文 / 非分页或表格”两类 fixture 上不依赖特定表述，且代码中没有按语料类型的分支。

### Wave 2　把评测与切块做扎实（3–5 天）

**A9 → A8 → A4 → A3 完整版**；A7 做决策（选 A 还是 B）。

完成定义：

- bump `CHUNKER_VERSION` 后，qrels/probes 用锚点全部可解析；
- 英文长段不超 `max_tokens`；
- `eval-gate` 能零成本重放阈值；
- A7 写成 ADR：选 A（蓝绿 only）或 B（reembed + partial index），并完成对应验收；
- A8 只做结构角色开关，不做 References/短块等语义过滤。

### Wave 3　上下文与答案质量（3–5 天，可选）

**A10 → A11 → A12（可选）**。

完成定义：

- 父块消融有同 qid 配对报告（胜/负/平 + 符号检验），不是聚合值；
- L3 报告有 `coverage_all` / `coverage_avg`，拒答进分母；
- 合成集（若做）有自检通过率、负例核验率、样本指纹。

---

## 6. 对标 Ragagent 的三条不变量（也对应 Rag 的“可证明/可回滚/可增长”）

| 承诺 | 现在 | 吸收后 | 关键项 |
|---|---|---|---|
| **I1 向量空间可迁移** | 有 spec/fingerprint 代码，但没有执行点；库内切换会级联删旧向量 | 指纹守卫 + 二选一的切换策略；蓝绿或 reembed 都能回滚 | A2 + A7 |
| **I2 解析可证伪** | 只读 IR，不校验；I2 是口号 | `validate-ir` + 入库拒绝；换解析器前先跑报告模式 | A5 |
| **I3 答案可核对** | 只认 `[n]`，`[1,2]` 逃检；gate 只看 5 条；NLI 默认关 | 引用语法完整；gate 与上下文对齐；`degraded` 可追踪；评测有 CI | A1 + A4 + A3 |
| **可评测** | 有 L1/RGB/probe，但分母会缩、无指纹/CI | 报告可对账，compare 可进门禁 | A3 + A9 |
| **可运维** | 缺库健康检查；缺索引静默全表扫 | `doctor` 把缺向量/缺索引变成门禁 | A6 |

---

## 7. 移植注意事项（不要 `git merge`）

| 维度 | Ragagent | Rag | 处理 |
|---|---|---|---|
| 包名 | `rag` | `tracerag` | 逐文件改 import，不整包复制 |
| 契约 | `Evidence` 有 `chunk_type/bbox/spec_id`；`Judgement` 三态 | `Evidence` 无 bbox/spec_id；`GateDecision` | 以 Rag 契约为准，改适配层 |
| Schema | 单 `schema.sql` | `migrations/0001–0006`，只增不改 | 任何 DB 变更写 `0007+`，不改旧迁移 |
| 评测数据 | `bench/golden` + storage | `bench/datasets` + DB locator | 只搬格式/算法，不搬 qid/chunk_id |
| 依赖 | `yaml`、`factory.Conn`、本地 model-svc | pydantic-settings、providers 工厂 | 不要引入 Ragagent 的全局 `factory` |
| 文档 | 中文优先、`E:\` 路径 | 服务化、容器 | 所有路径/默认值重写 |

**可直接移植（小改：包名、类型、依赖）**：`ir/validate.py`、`answer/citations.py` 的 `_expand`、`rag_eval/metrics.py` 的 `bootstrap_ci`、`rag_eval/reports.py` 的 `sample_fingerprint`、`chunking/structure.py` 的 `_SENTENCE_RE`/`_hard_split`。

**必须重写**：`reembed.py`（Rag 的 `replace_document` 语义不同）、`orphans.py`（Rag 无 storage/source_key）、`synth.py`（依赖 Ragagent 的 DB/LLM 工厂）、`judge/policy.py`（Rag 的 `GateDecision` 不同）。

---

## 8. 环境前提（验证过，会挡住吸收验收）

这些不是 Ragagent 的问题，但会让“吸收后跑一遍”无法复现：

| 问题 | 证据 | 影响 |
|---|---|---|
| `demo/` 被 ignore 且未跟踪，但 compose 仍 build | `.gitignore` 含 `demo/`；`git ls-files demo` 为空；`docker-compose.yml:67-68` | 全新 clone 后 `compose up --build` 在 demo 处失败 |
| compose 无 migrate 步骤 | `store/db.py` 只 connect；compose 各服务 command 无 `tracerag migrate` | 首次启动 query 因缺表 503 |
| query 的 LLM provider 设为 dashscope，但未覆盖 model/base_url | `docker-compose.yml:19-20`；`core/config.py:52-54` 默认 `deepseek-chat` / `api.deepseek.com` | DashScope key 打到 DeepSeek 端点，生成 401 |
| query 未覆盖 embedding/rerank 的 base_url | `docker-compose.yml:15-23` 只有 DSN/LLM；默认 `127.0.0.1:8770` | 容器内 127.0.0.1 不是宿主机，检索/重排不可用 |

建议在 Wave 0/1 顺手修掉：加 `migrate` 一次性服务、query 显式设置 `MODEL/BASE_URL` 与 `host.docker.internal`、把 demo 纳入仓库或从 compose 删掉。

---

## 9. 参考（本次实际读过的文件）

**Rag（traceRag）**

- `src/tracerag/answer/citations.py:10`、`answer/support.py:21`、`answer/gate.py:32,92`、`answer/assemble.py:54`
- `src/tracerag/core/contracts.py:37`、`core/config.py:70,78`
- `src/tracerag/store/documents.py:20,86`、`store/search.py:37`
- `migrations/0001_init.sql:70,122`
- `src/tracerag/cli.py:297,320,650`
- `src/tracerag/eval/locator.py`、`eval/probes.py:93`
- `bench/reports/l2_gate_calibration_2026-11-30.json`（`confidence_auc`）
- `tests/`（100 passed, 5 skipped）

**Ragagent**

- `README.md`（适用范围/承诺表）
- `answer/citations.py:15`、`answer/fallback.py`、`answer/assemble.py`
- `ir/validate.py`、`embedding/spec.py:62`、`reembed.py:25`、`store/db.py`（`ensure_embedding_index`）
- `judge/base.py:40`、`judge/policy.py:65`、`judge/entity.py:16`
- `rag_eval/reports.py:37`、`compare.py:13`、`metrics.py:72`、`l2.py:115`、`golden.py:19`、`orphans.py`
- `chunking/structure.py:20-49`（v2 句界/`drop_roles`）
- `_docs/audit-corpus-assumptions-findings-2026-12-07.md`（24 条）
- `_docs/l3-ablation-2026-12-07.md`（父块消融）
- `docs/EVAL.md §8`（实体闸门/合成集/索引卫生的负结果）
