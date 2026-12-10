# Changelog

## [1.0.3] - 2026-12-10

### 文档命名

- 上传时可指定文档名称：ingest 把原始文件名写进 `documents.title`，解析重建后由 worker 回填；
- 新增 `PATCH /v1/documents/{doc_id}`：改标题，公共库与个人库都支持（带 `user_id` 时只能改自己的）；
- demo BFF 新增 `DEMO_RENAME_EMAILS` 白名单（默认 `tester1@` / `tester2@` / `internal@`），
  非白名单账号调用返回 403；`/api/me` 返回 `can_rename`，前端据此隐藏「重命名」按钮。

## [1.0.2] - 2026-12-10

部署阶段暴露的两个硬问题 + 构建可用性。

**修复**
- SiliconFlow embedding 支持 MRL `dimensions`：`Qwen/Qwen3-Embedding-4B/8B` 原生 2560/4096 维，
  现在可以截断到配置维度（pgvector HNSW 上限 2000），4B@1024 实测可跑；
- `job_runs.kind` 允许 `ingest_file`（迁移 `0013`）：上传入队此前会撞 CHECK 约束直接 500。

**构建**
- query / ingest 的 Dockerfile 补 `README.md`、`LICENSE` 与 `migrations`（hatchling 的 readme 与
  wheel force-include 都需要，缺了 `pip install .` 直接失败）；
- 新增 `ARG PIP_INDEX_URL`：国内机器可 `--build-arg PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/`。

## [1.0.1] - 2026-12-10

首个对外版本。相对 v0.1.0，主要补齐「客户能用自己的模型与语料」这条链路。

**部署与接入**
- 向量维度可配：`tracerag db set-embedding-dim`，启动/入库校验，维度不再是 schema 硬约束；
- 任意 OpenAI 兼容端点（embedding / LLM）与 Cohere 风格 rerank，`api_key_env` 支持带鉴权；
- `app.timezone` 驱动配额日切与调度；`tzdata` 进依赖；
- `tracerag init` 向导 + `tracerag config check` 自检；`load_settings()` 读取 `.env`。

**语料与切分**
- `tracerag profile` 采样体检（格式/页数/文本层/段落/语言）并给 parser/OCR/切分建议；
- `chunking.*` 进配置，`chunker_version` 带参数摘要。

**用户上传（demo）**
- 公共语料与用户上传分两个 PG 库，用户库内按 `owner_id` 隔离；
- `POST /v1/uploads` + ingest worker 异步入库；`retrieve_multi` 双库召回、合并、单次精排；
- 每人每天 2 份配额（原子预占、失败回滚、内容去重）。

**提示词**
- 四条 system prompt 外置到 `src/tracerag/prompts/{zh,en}/`，支持按文件覆盖，内容指纹进 `config_version`。

**CLI**
- 单文件 2,939 行拆成 `tracerag/cli/` 包；删除 7 个实验命令（库函数保留）。

**修复**
- `python-multipart` 缺失导致 ingest 容器起不来；
- `QuotaService.status()` 不返回当日文档用量，上传徽章显示 0。

### 用户上传：双库隔离 + 异步入库 + 每日 2 份

demo 现在可以让访客上传自己的文档（PDF/docx/md/txt）并立即检索：

- **两个 PG 库**：公共语料留在原库，用户上传统一进 `database.user_dsn`
  （compose 里新增 `rag-user-postgres` + `migrate-user`）；单库内用 `documents.owner_id` 隔离；
- 检索新增 `retrieve_multi`：两个库分别召回 → 合并候选 → **只跑一次精排**，公共索引与召回不受影响；
  用户库未初始化（无 `active_spec`）时自动跳过；
- ingest API：`POST /v1/uploads`（类型/大小校验 → 按内容寻址落盘 → 建 pending 行 → 入队）、
  `GET /v1/jobs/{id}`；worker 新增 `ingest_file`，失败会把 `documents.status` 写成 `failed`；
- `/v1/query`、`/v1/documents*` 支持 `user_id`：用户文档只对属主可见；
- 配额：`QuotaService.reserve_document/cancel_document`，默认 **2 份/天**（`daily_docs`），
  失败回滚；同一用户重复上传同一内容按 `content_hash` 去重、不重复占名额；
- 迁移 `0012`：`documents.owner_id` + `demo_usage_daily.docs`。

测试：新增 7 条用例（上传校验/去重、多库合并与 owner 过滤、空库跳过、每日 2 份配额与回滚）。

### 系统提示词外置

四条系统提示从代码常量搬到 `src/tracerag/prompts/{zh,en}/`（answer / gate / judge / gold），
行为与现在完全一致，但部署方可以不改代码地替换：

- `prompts.language`（`zh` / `en`）选择内置模板；`prompts.dir` 指向客户目录，**按文件覆盖**
  （只放 `gate.md` 就只换判定器）；
- 覆盖文件为空或语言未知时直接报 `PromptError`，不会静默退回空提示；
- 提示词内容指纹折进 `Settings.config_version`，trace 能区分"哪版提示词"产出的答案；
  提示词目录损坏时退化为 `unavailable`，不影响 `config show`；
- 提示词按 `(language, dir)` 缓存，**改动后需重启**。

测试：9 条用例（加载、en 模板、按文件覆盖、空文件拒绝、未知语言、config_version 随内容变化）。

### CLI 拆分与命令面清理

`src/tracerag/cli.py` 曾是一个 2,939 行的单文件（61 个函数、`build_parser` 独占 447 行），
任何小改动都在同一个文件里冲突。现在拆成包，行为不变：

```text
src/tracerag/cli/
├── common.py        # 共享助手（_settings/_dsn/_dump/...）
├── parser.py        # 全部参数定义
├── main.py          # 入口与分发
└── commands/        # system / ingest / query / eval / control
```

- 入口 `tracerag.cli:main` 不变，`python -m tracerag.cli` 仍可用（新增 `__main__.py`）；
- 删除 7 个实验性命令（能力仍保留在 `tracerag.eval.*` 库函数里）：
  `eval-compare`、`eval-conflict`、`rescore-rgb`、`oracle-rgb`、`filter-rgb`、
  `eval-consistency`、`eval-nli`；连带删除 3 个失去引用的私有助手；可见命令 40 → 33；
- 验证：拆分前后 `--help` 逐行一致（除被删命令），`pytest` / `ruff` / `mypy` 全绿。

### 初始化向导与配置自检

客户拿到项目后"不知道要配什么"的问题，用两条命令收口：

- `tracerag init`：问 8 个问题（部署形态 / 供应商 / key / 模型 / 维度 / 时区 / 语料目录），
  生成 `.env`（权限 600）与 `config.yaml`，非默认端口时额外生成 `docker-compose.override.yml`；
  已存在文件默认**拒绝写入**，`--force` 覆盖前自动备份；`--dry-run` 只打印（密钥打码）；
- 向导会**探测**而不是只写文件：embedding 端点连通性 + 真实返回维度、数据库可达/迁移/列维度；
  维度不一致时明确提示"会清空旧向量"，只有 `--fix-dim`（或交互确认）才执行；
- `tracerag config check`：只读自检，按 `[ok]/[warn]/[fail]` 输出；有 fail 退出码 1；
  `--skip-models` 跳过模型探测，`--json` 供脚本消费；
- `load_settings()` 现在会读取 `.env`（`override=False`，不覆盖已有 shell 变量），
  本地 CLI 与 compose 部署共用同一份配置；`scripts/gen_env.py` 保留但提示改用 `tracerag init`。

测试：13 条 onboarding 用例（答案解析、渲染、写盘保护、探测成功/维度不符/不可达），全量回归通过。

### 任意模型端点接入与时区可配

客户不必再用我们内置的那三家：

- embedding 新增 `openai_compatible`：任意 `/v1/embeddings`（vLLM / Ollama / Azure / 自建网关）；
  请求只发 `model` / `input` / `encoding_format`，**不发 `dimensions`**——不少自建服务会因未知字段 400，
  维度由 `models.embedding.dim` 校验；
- rerank 新增 `cohere`：任意 Cohere 风格 `POST /rerank`，同时接受 `relevance_score` 与 `score`
  两种字段（Cohere / Jina / vLLM / SiliconFlow / TEI）；
- llm 的 `openai_compatible` 支持 `api_key_env`，带鉴权的端点终于能配；
- 新增 `app.timezone`（IANA 名，默认 `Asia/Shanghai`）：配额日切与 eval 调度按配置时区，
  海外部署不再半夜重置；非法时区名给出可操作报错；
- 依赖新增 `tzdata`（Windows 上 `zoneinfo` 需要，Linux 用系统库）。

测试：通用 embedding 的请求体/鉴权/维度校验、rerank 两种打分字段、工厂接线、
带 key 的 chat、时区日切与重置时刻，共 10 条用例。

### 语料体检（profile）与切分参数可配

客户语料进来之前，先知道它是什么，而不是靠试：

- `tracerag profile <paths>`：**采样**扫描（每份 PDF 默认 3 页），输出格式分布、页数中位/p90、
  无文本层数量、段落长度、CJK/拉丁占比，并给出 parser、是否需要 OCR、切分参数建议；
  只读、不调模型、不写库；
- `--deep` 对采样页做表格探测（判断是否该用 docling）；`--out` 输出 JSON 便于写进交付记录；
- 建议只依赖结构（页数/文本层/段落长度/语言比例），不按语料类型写分支；每条建议附依据，
  并固定标注「落地前需用 L1/L2 评测确认」；
- PDF 的段落长度用换行重建视觉块（pdfplumber 抽出的文本通常没有空行，按空行切会把整页当成一段，
  实测会给出"中位 6000 字符"的假象）；
- `chunking.*` 进配置（默认 512/800/64/1536，与历史一致）；`chunker_version` 改为
  「算法版本-参数摘要」，改切分参数会产生新的 `index_version`，蓝绿与 trace 才能区分两套切分。

实测：33 份 PDF / 86 MB，14.6 秒完成；识别出 2 份无文本层（需 OCR）。

### 向量维度不再写死（L3 → L1）

客户换 768 / 1536 维 embedding 时，不再需要改已合并的迁移，也不用碰查询代码——
写入与检索用的都是无维度 cast（`%s::vector`），只有列类型需要换。

- 新增 `tracerag db set-embedding-dim --dim N`：删掉依赖 embedding 列的索引 →
  （需显式 `--drop-embeddings`）清空旧向量 → `ALTER COLUMN ... TYPE vector(N)` →
  重建 HNSW；打印每个被删索引的 `pg_get_indexdef()`，便于恢复自定义索引；
- query 启动与 ingest / ingest-ir 之前校验列维度，不一致**直接失败**并给出修复命令；
  数据库暂时不可达只告警，不把服务拖死；
- `retrieval.hnsw_m` / `hnsw_ef_construction` 进配置（默认 16 / 200 不变）；
- 一个库一个维度：换模型本来就要重建索引（新 `spec_id`），蓝绿继续走独立库；
- `> 2000` 维直接拒绝（pgvector HNSW 上限），提示降维或评估 halfvec。

测试：临时 schema 上 1024 → 768、幂等重跑、有数据时拒绝、`--drop-embeddings` 清空重建，
共 10 条用例（无 DSN 时 4 条跳过）。

### 回答质量回归夹具

把「踩过的坑」固化成可复跑的断言，而不是每次靠人肉复测：

```bash
tracerag regress --cases bench/regress/cases.jsonl [--only truncation]
```

四类用例（见 `src/tracerag/eval/regress.py` 顶部表格）：

| class | 断言 | 需要 LLM |
|---|---|---|
| `truncation` | 判定器**看到的证据**必须包含关键句 | 否 |
| `refusal` | 该拒的拒（`none`）、该答的答 | 是 |
| `wrong-answer` | 答案必须包含关键事实 | 是 |
| `missing-citation` | 至少一条引用且引用校验通过 | 是 |

`truncation` 不需要模型，因为它只取决于证据格式化，可以放进 CI；
其余三类需要模型与对应语料，按需运行。任一用例失败时退出码为 1。

初始 8 条全部来自真实问题（正当防卫、故意伤害、盗窃、走私毒品、越界提问），
当前 8/8 通过。

### 修复：判定器被"掐头"导致误拒（正当防卫问题）

复现：问「正当防卫造成不法侵害人损害，需要负刑事责任吗？」被判 `none`（拒答），
但检索其实是**满分**——rank 1 的块 rerank=0.992、章节正确、答案句
「属于正当防卫，不负刑事责任」逐字在块内。

根因在判定器组装证据：`per_item = budget // 8 = 375 tokens`，然后对每个块
**只保留开头**（`truncate_tokens` 掐头）。那个块 695 字，答案句在**第 426 字**，
正好被截掉——生成阶段用的是父块全文，所以只有判定器"看不见"。

修法是通用的、不看语料：证据超预算时**按句切分、按与问题的字符重叠挑句**，
高分句放不下时截断该句而不是跳过。修复后该问题 `verdict=full`，答案完整
（含"明显超过必要限度"的分支）。

顺带纠正一个之前的误判：这不是"块内混条导致闸门证据不足"，切分本身没问题，
问题在证据如何呈现给判定器。

### 引用可以回到原文了

此前引用只能给出 `chunk_id` 和页码；无分页文档（docx/纯文本）页码恒为 1，等于没有定位；
也没有任何命令能把一条引用还原成原文。

- `Citation` 增加 `section_path`（`Evidence` 早就算好了，只是没透传），答案里能显示
  「第二编 分则 > 第四章 侵犯公民人身权利、民主权利罪」；
- `rag.chunks` 增加 `char_start` / `char_end`（迁移 `0011`，**页内偏移**，与 ADR-0005 的
  locator 同一定义）；只对单页块填充，跨页块留 NULL；旧数据不回填（原始页文本未留存）；
- 新增 `tracerag source <chunk_id> [--context N]` 与 `GET /v1/chunks/{chunk_id}`：
  返回正文 + 章节/页码/字符区间 + 前后兄弟块；
- `source_uri` 改存**相对路径**（不在工作目录下时只存文件名），绝对路径仍在
  `source_original_uri`。换机器后引用仍能指向同一个逻辑位置。

实测（《刑法》docx，`doc_1a768010cdecde59:v1:00158`）：

```
location.section_path: ["第二编  分 则", "第四章  侵犯公民人身权利、民主权利罪"]
location.char_start/end: 38661 / 39232
document.source_uri: .local\corpus-law\中华人民共和国刑法_20201226.docx
```

### BM25 词法召回（默认关闭）

`Evidence.lex_score` 一直存在但从未使用——向量召回对编号、代号、专有名词这类字面匹配
天然弱。这次补上词法通道：

- 新增 `rag.chunk_terms`（每个子块词频，jsonb + GIN）与迁移 `0010_lexical`；
- 分词：中日韩字符切**二元组**、拉丁/数字按词切，不依赖分词词典与数据库扩展；
- 打分：标准 BM25（`k1`/`b` 可配），候选走 GIN 索引取出、进程内算分，
  不把全库文本装进内存；
- `tracerag index-terms` 为已有语料补建词频（**不改 chunk_id，金标继续有效**）；
- `retrieval.lexical`（默认 **false**）、`bm25_k1`、`bm25_b`、`rrf_lexical_weight`。

**两种接法的取舍有实测**（`bench/reports/2026-12-10-bm25-l1.md`，300 条 L1）：

| 配置 | hit@1 | hit@5 | MRR |
|---|---|---|---|
| 重排定序（现状默认） | 0.7900 | 0.9633 | 0.8693 |
| 三路 RRF（dense+BM25+rerank） | 0.6867 | 0.9133 | 0.7886 |
| BM25 扩召回（重排定序） | 0.7833 | 0.9633 | 0.8663 |

结论：三路 RRF 让词法与交叉编码器互相拉扯，**掉 10 个点**；扩召回是中性（该语料
hit@5 已 0.9633，没有召回空间）。故默认关闭，只保留能力。

### 入库不再静默跳过不支持的格式

此前 `ingest` 按扩展名过滤目录，`.doc` / `.html` 这类文件会被**静默丢弃**——用户在
汇总里只看到 `total=2`，容易以为整批都入库了。

- 汇总新增 `skipped_unsupported: {".doc": 3, ".html": 1}`；
- 同时向 stderr 打印一行提示（含总个数、按扩展名的分布、当前支持列表）；
- 全部文件都不支持时，退出码仍为 2，并列出支持的类型。

### Word（.docx）支持

企业制度、合同模板、法务文档大量是 Word，而此前只支持 `.pdf` / `.md` / `.txt`，
目录里的 `.docx` 会被静默跳过。

- 新增 `ir/docx.py`：用 `python-docx` 直接读结构——`Heading N` / `标题 N` 样式映射成
  `TITLE` + 层级，表格保留为二维行列（`TABLE`），其余段落为 `TEXT`；
- 阅读顺序用 `document.element.body` 的子元素顺序还原：`paragraphs` 与 `tables` 是两个
  独立集合，分开取会把表格全排到正文后面；
- `.docx` 加入 `SUPPORTED_SUFFIXES`，`--parser docx` 可强制指定；能力声明为
  `text_layer` + `tables`；
- `[ingest]` extra 增加 `python-docx`（纯 Python，无原生依赖）。

docx 没有分页概念：`page_count=1`，页面尺寸取 A4 占位；图片与页眉页脚不进入 IR。

实测：一份含两章、四条、一张 3×3 表格的制度文件 → 8 个块 / 5 个 chunk，
标题层级与表格行列都正确。

### 金标冷启动（gold bootstrap）

新用户注入语料后手上没有任何 qrels，而所有评测命令（`eval-l1` / `eval-l2` / `probe`）
都只消费金标、不生产金标——这是"装完到能自评"之间的断点。

- 新增 `tracerag gold bootstrap`：从已入库语料抽样 → 让模型只依据该片段出题 →
  用这个问题检索 → 记录源块名次 → 产出 `gold_candidates.jsonl`。
- 每行带 `synthetic: true`；`hit_rate` 只表示"合成的 query 能捞回自己的出处"，
  **不代表语料质量**，人工确认后改 `synthetic: false` 才是真金标。
- 出题指令明确排除作者/邮箱/版权/页码这类元信息，只问内容性事实——实测这条约束
  把自洽命中率从 1/3 提到 3/3，说明"出题质量"才是合成集的主要变量。
- 输出仍是 `chunk_id` 锚定，重建索引即失效；跨重建比较要先迁 locator（ADR-0005）。

### 扫描件 OCR（本地引擎）

此前扫描件（无文本层）只能报 `empty_text_layer`，新部署根本进不了这类文档。

- 新增 `--ocr`（默认关闭）：对**没有文本层的页面**补一次 OCR；有文本层的页面仍走
  pdfplumber，避免 OCR 把正确的文字覆盖成识别错误。
- 新增 `ir/ocr.py` 端口：`OcrEngine` + 本地 `RapidOcrEngine`（onnxruntime，无 torch 依赖）
  + `CloudOcrEngine` 骨架（**未实现**，接入前需先决定厂商、密钥与"扫描件出域"的取舍）。
- 新增 `[ocr]` extra：`rapidocr-onnxruntime` + `pypdfium2`（页面渲染）。
- docling 侧同步支持 `--parser docling --ocr`（版面感知的 OCR，保留表格与分栏）。
- `parser_id` 记为 `pdfplumber+ocr` / `docling+ocr`，trace 里能看出这份是 OCR 来的。
- 能力声明加 `ocr`，`--require ocr` 可强制要求。

实测（本机 CPU，无 GPU，两份真实扫描件各 1 页）：

| 文件 | 耗时 | 识别字数 |
|---|---|---|
| 人民日报头版（扫描） | 44s | 9,447 |
| 中国能源报（扫描） | 25s | 6,066 |

渲染倍率 1.0/1.5/2.0 对耗时影响不大（28–40s，瓶颈在检测+识别），默认取 2.0 以保留最多文字。
**30 秒/页是一次性入库成本**：100 页扫描件约 50 分钟，不进入查询延迟。

云 OCR 按页计费参考：阿里高精 0.225 元/次起、百度标准包约 0.005 元/次、腾讯通用印刷体 0.15 元/次起；
成本量级由语料页数决定，与查询量无关。

### docling 实机验证

装上 docling 2.157.0，用两篇真实 arXiv 论文（16 页 / 21 页）端到端跑通，顺带修掉三个
只有真跑才会暴露的缺陷：

1. **正文重复**：docling 的一个段落可带多条 `prov`（跨栏/跨页），按 prov 各建一块会让
   同一段正文出现 2~4 份——实测同一篇论文 `chars` 从 62k 涨到 98k。改为一项只建一块。
2. **顺序错乱**：原先"先所有正文、再所有表格"，切块会跳页。改用 `iterate_items()`
   保持版面阅读顺序。
3. **页眉页脚丢失**：`iterate_items()` 不返回版式家具，但它们对"排除页码/刊头"仍有用；
   补一趟单独收集，标成 `HEADER/FOOTER`（切块器会跳过）。

实测对比（同一篇 16 页综述）：

| | pdfplumber | docling |
|---|---|---|
| 耗时 | 13.4s | 172.8s（CPU，含模型加载） |
| 字符数 | 55,364 | 62,781 |
| 块数 | 266 | 219 |
| **表格** | **0** | **9**（真实二维行列） |
| chunk | 28 | 52 |

代价明确：CPU 上约 10 秒/页，首次运行还要下载版面模型。要结构化表格就选它，
只读文本层就留在 pdfplumber。

### 可观测

- 网关新增 `GET /metrics`（Prometheus 文本格式）：按状态码的请求计数 + 总数；
  并新增 `GET /metrics/query` 代理 Query 服务的业务指标，Prometheus 只需一个抓取目标。
- Query 服务新增 `GET /metrics`：`tracerag_query_total{verdict}`、
  `tracerag_query_latency_seconds`、`tracerag_query_cost_cny_total`、
  `tracerag_citation_check_total{ok}`（用 `prometheus-client`，不自己实现直方图）。
- 新增 `deploy/prometheus.example.yml` 与 `deploy/alerts.yml`：
  抓取示例（带鉴权头的写法）与四条中性阈值告警（5xx、429、p95、可答率、引用校验失败率）。
  阈值没有针对任何语料调过，接生产前请按自己的 SLO 改写。

### 文档生命周期

- 新增 `tracerag documents list / delete / restore / reindex`：删一份、改一份、重建一份
  不再需要整批重来。删除是**软删**（`status='deleted'`），chunk 与向量保留，
  历史 trace 里的 `chunk_id` 仍能回查到正文；`reindex` 用归档原件按当前配置重建。
- 检索侧（`search_dense`）改为 join `documents` 并排除 `status='deleted'`。
- `tracerag ingest` 现在记录**绝对路径**，因此 `reindex` 可以从任意工作目录调用。

### 闸门可解释

- `GateDecision` 新增 `explain` 字段（`computed_field`，随响应序列化）：
  把 `full/partial/none` 与 `degraded` 翻译成一句人话并列出缺失要点。
  只做表述，**不改变判决**，因此不需要评测报告。

### 上手引导

- 新增 `docs/quickstart-15min.md`：一条主线走完"起全栈 → 导入 → 提问 → 核对可信 → 改删重建 → 换真实模型"，
  每一步都写清"该看哪个字段确认它成立"。
- `docs/README.md` 把 `development-guide.md` 标注为"贡献者材料"，并置顶 15 分钟主线。

## 0.1.0 — 2026-12-09

首个可安装版本。目标不是加功能，而是把"从一堆 PDF 到一个可信答案"这条路径补成任何一台干净机器都能走完。

### 可用性

- **新增 `tracerag ingest`**：目录递归 → 解析 → 切块 → 向量 → 探针 → 激活，一条命令完成。
  - 支持 `.pdf` / `.md` / `.txt`；PDF 走 pdfplumber（`pip install "tracerag[ingest]"`），只处理有文本层的 PDF，扫描件明确报 `empty_text_layer` 而不是产出空文档。
  - 内容未变自动跳过（`--force` 强制重入），单份失败不影响整批（`--fail-fast` 可改变）。
  - `--dry-run` 只解析并统计，不写库。
- **新增 `scripts/gen_env.py`**：一条命令生成带随机密钥的 `.env`。
- **新增 `tracerag --version`**。
- **wheel 自带迁移脚本**：`migrations/` 由 hatchling `force-include` 打进
  `tracerag/migrations`，`pip install` 之后在任意目录都能直接 `tracerag migrate`
  （此前会报"迁移目录不存在"——容器里因为拷了 `/app/migrations` 才没暴露）。

### 解析

用两篇真实材料论文（arXiv:1910.02118 / arXiv:2008.10896）做样本，修掉三个质量缺陷：

- **词间空格丢失**：pdfplumber 的词框很紧，原先按"词距 > 0.25×字号"补空格，
  英文词距常低于阈值，结果把 `This is the` 粘成 `Thisisthe`。改为非 CJK 一律补空格，
  CJK 之间不补；
- **双栏交错**：同一基线上的左右栏被拼成一行。改为按栏间空白切分，全宽元素
  （标题/摘要）单独成流，输出顺序 全宽 → 左栏 → 右栏；
- **页眉页脚污染正文**：跨页重复且落在页边距的块降级为 `Role.HEADER/FOOTER`。
  切块器本来就跳过这两个角色，所以它们不再进索引，但 IR 里保留以便追溯。

新增解析器选择：

- `--parser auto|text|pdf|docling`：`pdf` 是 pdfplumber（快、单栏），
  `docling` 走版面/表格模型（重，带 torch）；
- `--require text_layer,columns,tables`：能力不满足时**明确报错**，不静默降级；
- `[docling]` extra 与 `ir/docling_parser.py` 适配器。**状态是实验性**：
  开发环境没有 torch，映射逻辑只用假对象做过单测，尚未在真实 docling 输出上
  端到端验证——首次使用请抽查页码与表格。

文档：README 数据流图删掉尚未实现的"词法召回"。

### 部署

- **迁移器加固**：并发跑迁移时用 PostgreSQL 会话级 advisory lock 串行化（等不到锁
  在 30s 后明确报错，不硬闯）；`schema_migrations` 记录每个已应用文件的 sha256，
  文件内容变了就报错停下——"迁移只增不改"终于有机器校验，而不只是写在 CONTRIBUTING 里。
- **CI 新增冷启动门禁**：干净 runner 上用离线覆盖层起全栈 → 导入 `docs/` →
  断言 `/v1/query` 返回 200、引用非空。上线即抓到两个本地测不出来的 bug
  （缺 LLM key 时 `query` 启动退出、装成 wheel 后 `migrations/` 定位错误）。
- `docker-compose.yml` 修四处会导致"起不来"的问题：
  - 重复的 `restart` 键（YAML 解析直接失败）；
  - `postgres` 缺密码（空数据目录下拒绝初始化）；
  - 没有迁移步骤（`/health` 通过但 `/v1/query` 因缺表 500）；
  - `query`/`eval` 把 LLM provider 钉成 `dashscope`，覆盖了用户的 `deepseek` 配置。
- 新增一次性 `migrate` 服务；其余服务改为等待 `service_completed_successfully`。
- 所有长驻服务补 `healthcheck`，`depends_on` 全部带 `condition`。
- 三个密钥改为 `${VAR:?}` 强制要求，缺失即启动失败；`.env.example` 不再提供可用的 dev 默认值。
- `ingest` 与 `query` 共享同一个 `./storage` 挂载（前者读写、后者只读）。
- `caddy` 移入 `tls` profile，默认不再抢占 80/443。
- 新增 `docker-compose.demo.yml`：hash embedding + echo 生成器，完全离线跑通链路。

### 网关

- **新增限流**：按 API key 的令牌桶，超限返回 `429` + `Retry-After`，`/health` 不参与限流。
- **新增 JWT 校验**：`Authorization: Bearer <token>`（HS256，本地验签）与 `X-API-Key` 并存；
  未通过鉴权的请求不消耗限流令牌。
- `auth` 服务不再对外发布端口，只能经网关访问。

### 安全

- access token 的签发与校验改用 PyJWT（算法白名单 HS256，`iss`/`aud`/`exp`/`iat` 由库校验）；
  原有 token 格式不变，存量 token 在有效期内继续可用。

### 文档

- 快速开始改为：`gen_env.py` → `docker compose up` → `tracerag ingest` → 网关提问。
- 文档只保留"用过就要读"的部分：阶段报告、调研笔记、过程计划不再入库（git 历史可查）。

### 依赖清理

删掉声明了但从未被 import 的依赖：`tenacity`、`structlog`、`scikit-learn`、`ranx`、
`pytest-asyncio`（连 `eval` extra 一并移除）。验证方式是先从虚拟环境卸载它们再跑
全量 lint / mypy / pytest —— 而不是只看 grep。
`docs/development-guide.md` 的依赖清单同步改成实际使用的集合。

### 打包卫生

- **sdist 改为白名单**：此前 hatchling 按目录打包，而 `.local/`（含 DSN 与
  API key）和 `resource.md` 只写在 `.git/info/exclude`（仅本地生效），打包工具
  读不到——sdist 因此有 **112 MB** 且含私有资产。现只带 `src/`、`migrations/`、
  `tests/`、`deploy/`、`gateway/` 与若干元数据文件，体积降到 **0.2 MB**。
- README 的架构图改成绝对 URL：PyPI 不解析相对路径，否则页面是裂图。

### 未做

- 扫描件 OCR；docling 版面/表格解析器（`Parser` 端口已就位，可增量接入）。
- 冷启动门禁 G2（ingest + query 的端到端 CI 断言）。
- OpenAI 兼容端点：按设计放在 `examples/` 薄适配，不进核心。
