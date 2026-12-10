# 客户部署差异矩阵

> 状态：**记录**（2026-12-10）
> 用途：交付前 checklist；也是"哪些东西必须做成配置"的设计依据。
> 结论先行：客户与我们的差异分四档——**改配置就行的（L0）、要重建索引的（L1）、要加代码的（L2）、要改 schema 的（L3）**。真正会翻车的是被误当成 L0 的 L2/L3。

---

## 0. 四档定义

| 档 | 含义 | 典型耗时 |
|---|---|---|
| **L0** | 改 YAML/env 即可，索引不动 | 分钟 |
| **L1** | 能配，但**索引或评测要重算** | 小时 |
| **L2** | 要加代码（新 provider / 新参数 / 新提示词） | 天 |
| **L3** | 要改 schema / 迁移 / 架构 | 周 |

---

## 1. 总表

| # | 差异轴 | 今天的状态 | 档 | 不管会怎样 |
|---|---|---|---|---|
| 1 | 模型部署形态（本地 / API） | ✅ `models.*.provider` + `base_url` | L0 | — |
| 2 | 模型规格（dim / prefix / normalize） | ⚠️ 可配，但换 → 新 `spec_id` | L1 | 旧向量作废 |
| 3 | **向量维度** | ✅ 安装期 `tracerag db set-embedding-dim --dim N`，启动时校验 | ~~L3~~ → **L1** | 维度与配置不一致会直接拒绝启动 |
| 4 | 任意厂商（vLLM / TEI / Azure / 自建） | ✅ `openai_compatible`（embed/llm）+ `cohere`（rerank） | L0 | 非标协议仍需写 shim |
| 5 | rerank 级联与截断 | ✅ `rerank.provider=cascade` + `coarse/fine` | L0 | — |
| 6 | LLM 能力（json_mode、上下文、温度） | ✅ 大部分可配 | L0 | — |
| 7 | **语料语言**（中 / 英 / 混排） | ✅ `prompts.language`=zh/en，`prompts.dir` 按文件覆盖 | L0 | 其它语言需自备模板 |
| 8 | **语料格式** | ✅ `.pdf .docx .txt .md .markdown`；❌ `.doc .html .xlsx` | L2 | 显式跳过（有汇总提示） |
| 9 | **语料结构**（分页 / 表格 / 双栏 / 扫描件） | ✅ 解析器可选；`tracerag profile` 先体检；OCR 默认关 | L1 | 表格丢、扫描件空、引用定位弱 |
| 10 | **语料规模**（1k vs 10 万 chunk） | ⚠️ HNSW `m=16, ef_construction=200` 写死 | L3 | 召回下降、建索引变慢 |
| 11 | **切分参数** | ✅ `chunking.*` 可配，版本号带参数摘要 | L1 | 换参数 = 新 `index_version`，要重建 |
| 12 | 检索参数（recall / top_k / rrf / lexical） | ✅ 全可配 | L0 | — |
| 13 | 闸门阈值与证据预算 | ✅ 可配 | L1 | 换语料要重新校准 |
| 14 | **金标与评测基线** | ❌ 客户没有 qrels | L1 | L1/L2/L3 指标没有可比基准 |
| 15 | **时区**（配额重置、调度） | ✅ `app.timezone`（IANA 名） | L0 | — |
| 16 | token 估算口径 | ⚠️ CJK 1 字/token，其他 4 字符/token | L2 | 英文预算 ±30% |
| 17 | 部署形态（离线 / GPU / 端口 / 邮件） | ⚠️ 部分可配 | L1 | 内网无网装不了模型 |
| 18 | 合规（数据出境 / 留存 / 脱敏） | ❌ 无 | L3 | 政企评估过不了 |

---

## 2. 逐条展开

### 2.1 模型：本地 vs API（你提的第 1 条）

表面是 L0，实际被三件事拖住：

1. **维度**。`migrations/0001_init.sql` 里是 `embedding vector(1024)`，但已由安装期命令覆盖：

   ```bash
   tracerag db set-embedding-dim --dim 1536 --drop-embeddings
   ```

   客户用 `text-embedding-3-small`（1536）、`jina-v3`（768）时不再需要改 schema；启动与入库都会校验列维度，
   不一致直接报错并给出上面这条命令。**换维度后必须重新 `ingest --activate`**（旧向量已清空）。

2. **换模型 = 换向量空间**。`spec_id = model@dim@revision` 进 `embedding_specs` / `active_spec`，换 embedding 必须重建索引。这是正确行为，但必须在交付说明里写清楚"换 embedding 不是改配置"。

3. **通用适配器已补**。现在的 provider 面：

   | 能力 | 支持的 provider |
   |---|---|
   | embedding | `local` / `bailian` / `siliconflow` / **`openai_compatible`** / `hash` |
   | rerank | `local` / `bailian` / `siliconflow` / **`cohere`** / `cascade` / `none` |
   | llm | `echo` / `dashscope` / `siliconflow` / `deepseek` / `local` / **`openai_compatible`**（可带 `api_key_env`） |

   任意 OpenAI 兼容端点（vLLM / Ollama / Azure / 自建网关）与 Cohere 风格 rerank 都只需配置；
   非标协议（如百炼原生 rerank 路径）仍需写一个 shim。

### 2.2 语料：语言 / 格式 / 结构 / 规模（你提的第 2 条）

四个独立变量，别混为一谈：

- **格式**：只认 `.pdf / .docx / .txt / .md / .markdown`；`.doc / .html / .xlsx` 会被跳过并在汇总里报数；
- **结构**：分页 vs 非分页（docx 的 `page_count` 恒为 1，引用只能显示 p.1）、表格、双栏、扫描件（需要 `--ocr`，且默认关闭）、页眉页脚；
- **语言**：提示词已外置（`src/tracerag/prompts/{zh,en}/`，`prompts.dir` 可覆盖单条），
  英文语料切到 `prompts.language: en` 即可；其它语言需要自备模板；
- **规模**：HNSW `m=16, ef_construction=200`、`retrieval.ef_search=64` 对 10 万级 chunk 未必够。

> 语料差异**不能靠调默认值解决**（会退化成针对单一语料特调），只能"可配置 + 用客户语料校准"。

### 2.3 解析器（你提的第 3 条）

四种实现，选择发生在**入库时**而不是配置里：

| 解析器 | 适用 | 代价 |
|---|---|---|
| `pdfplumber`（默认） | 有文本层的 PDF | 快；无表格结构 |
| `docling` | 表格、双栏、版面复杂 | CPU 约 10 秒/页 |
| `docx` | Word（标题层级、表格） | 无分页概念 |
| `rapidocr`（`--ocr`） | 扫描件 | 约 30 秒/页，一次性 |

`parser_id` 会落库；同一批语料混用解析器会导致 `index_version` 不一致，评测不可比。

### 2.4 切分参数

`chunking.*` 已进配置（默认 512/800/64/1536，与历史行为一致）。改任一项都会改变
`chunker_version`（带参数摘要）→ 新的 `index_version`，需要重建并跑评测对照。

不要凭感觉调：先跑 `tracerag profile <语料目录>`，它会给出结构统计和起点建议。

### 2.5 检索参数（已经够用）

`retrieval.*` 全可配：`recall_k / top_k / rerank_top_n / rrf_k / rerank_fusion / rrf_*_weight / hybrid / lexical / bm25_* / context_budget / max_items / ef_search`。这一层是 L0。

### 2.6 闸门与提示词

`gate.*` 可配（`response_mode / partial_min_coverage / evidence_budget_tokens / max_items`），但**提示词本身不可配**且是中文。英文客户需要模板外置 + 语言选择。

### 2.7 金标与评测

客户没有 qrels，`eval-l1/l2/l3` 全跑不了。可行路径是 `tracerag gold bootstrap` 冷启动（合成问题），但：

- `hit@k` 只说明"合成 query 能捞回出处"，不等于语料质量；
- 我们的阈值（如 leak ≤ 0.12、answer ≥ 0.60）**不能直接套**到客户语料，必须重新校准。

### 2.8 时区

`demosite/quota.py::today_cn` 与 `eval/worker.py` 的调度器都写死 `Asia/Shanghai`。海外客户每天额度在北京时间零点重置。

### 2.9 部署形态

- 内网/离线：装不了模型权重、pip 装不了依赖（`[ocr]`、`[docling]` 都是可选 extra）；
- 端口/反代/TLS：目前靠 Caddy，客户环境可能已有网关；
- 邮件：`auth.email_provider` 支持 `resend / smtp / log`，客户 SMTP 参数各异；
- 存储：`storage.root` 放原文，客户需要指定路径与权限。

### 2.10 合规

数据不出域、留存周期、脱敏、审计日志。目前只有"不做多租户"的 ADR，没有合规开关。

---

## 3. 最小配置面（按优先级）

| 优先级 | 项 | 档 | 成本 | 不做的后果 |
|---|---|---|---|---|
| ~~P0~~ | ~~通用 embedding / rerank provider~~ | ~~L2~~ | ✅ 已完成 | `openai_compatible` + `cohere`，任意端点配置即可 |
| ~~P0~~ | ~~切分参数进配置~~ | ~~L2~~ | ✅ 已完成 | `chunking.*`，版本号带参数摘要 |
| ~~P1~~ | ~~维度参数化~~ | ~~L3~~ | ✅ 已完成 | `db set-embedding-dim` + 启动校验 |
| ~~P1~~ | ~~提示词外置（中/英模板）~~ | ~~L2~~ | ✅ 已完成 | `prompts.language` + `prompts.dir` |
| ~~P1~~ | ~~时区配置~~ | ~~L2~~ | ✅ 已完成 | `app.timezone` |
| ~~P2~~ | ~~语料画像探针~~ | ~~L2~~ | ✅ 已完成 | `tracerag profile`：结构统计 + parser/切分建议 |

P0 两项约 **1.5 天**，能把"换配置就行"变成事实。

---

## 4. 启动 / 入库时应 fail-fast 的校验

| 校验 | 时机 | 失败时 |
|---|---|---|
| embedding 返回维度 ≠ `models.embedding.dim` | 首次调用 / 入库 | 明确报错，不静默截断 |
| 当前配置的 `spec_id` ≠ `active_spec` | 启动 | 告警："索引不是用这个模型建的" |
| 不支持的扩展名占比 > 20% | 入库 | 汇总 + 提示支持列表 |
| `--require` 能力不满足（如要求 `tables` 但用 pdfplumber） | 入库 | 直接失败 |
| 切出的 chunk 数为 0 或超过历史 5 倍 | 入库 | 告警，阻断激活 |
| 非分页文档 + 引用需求 | 入库 | 提示"引用只能到 p.1，无法字符定位" |

---

## 5. 交付前 checklist

- [ ] 客户模型端点连通、维度与 `dim` 一致、key 可用；
- [ ] **非 1024 维时先跑 `tracerag db set-embedding-dim --dim <N>`，再入库**；
- [ ] **先跑 `tracerag profile <语料目录>`**，按建议确定 parser / OCR / 切分起点；
- [ ] 确认语料格式与语言，选好 parser，扫描件先跑一次 OCR 计时；
- [ ] 用客户语料跑 `gold bootstrap`，得到第一版金标；
- [ ] 用客户语料校准闸门阈值与切分参数，记录到 `config_version`；
- [ ] 确认时区、端口、反代、邮件通道、存储路径；
- [ ] 出 L1/L2 基线报告（客户语料），作为后续变更的对照；
- [ ] 记录 `index_version` 与 `parser_id`，写进交付文档。

---

## 6. 未决问题

| # | 问题 | 现状 |
|---|---|---|
| Q1 | 维度按配置建列，还是统一 `vector` 无维度 + 建索引时校验？ | **已定**：安装期命令改列类型（`db set-embedding-dim`），一库一维度，启动校验 |
| Q2 | 提示词外置用模板文件还是结构化字段？ | 未定 |
| Q3 | 是否给客户一个"语料体检"命令（格式/语言/规模/建议 parser）？ | 未定 |
| Q4 | 多语言语料的 token 估算是否换成分词器？ | 未定；当前 ±30% |
| Q5 | 维度 > 2000（如 3072 维）需要 halfvec，何时支持？ | 未定；当前直接拒绝并提示降维 |
