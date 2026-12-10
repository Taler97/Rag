# 提案：语料画像探针（L1）

> 状态：**已完成**（2026-12-10，PR #71 已合并）
> 日期：2026-12-10
> 来源：`docs/deployment-matrix.md` §1 第 8/9/11 行（语料格式、结构、切分参数）+ §3 P2
> 目标：客户语料放进来之前，先跑一条命令知道「这是什么语料、该用哪个解析器、切分参数大概取多少」，
> 而不是每次靠人问、靠试。

---

## 0. 决策摘要

1. 新增只读命令 `tracerag profile <paths...>`：**采样**扫描，不解析全文、不调模型、不写库。
2. 输出两部分：机器可读 JSON + 人读摘要；**建议**明确标注「需用评测确认」，不是自动改配置。
3. 推荐规则只依赖**结构**（页数、文本层、段落长度、语言比例），不看语料类型——守住"不为单一语料特调"的红线。
4. 顺带把 `chunking.*` 进配置（0.5 天）：否则"建议切分参数"无处落地，建议只能是纸面。

---

## 1. 背景

客户语料差异有四层：格式、结构、语言、规模（矩阵 §2.2）。现在的状况：

- 支持哪些格式是硬编码的（`.pdf/.docx/.md/.txt`），不支持的在 ingest 时才报数；
- 有没有文本层、是不是扫描件，要等 ingest 报 `empty_text_layer` 才知道；
- 切分参数写死在 `ChunkerConfig()`（512/800/64/1536），没有配置入口；
- 交付时只能人工问客户"你们是什么文档、多少页、有没有扫描件"。

结果：每次接入都靠经验试错，而且试错的代价是整批重建索引。

---

## 2. 目标与非目标

### 目标

| ID | 目标 | 可验证标准 |
|---|---|---|
| G1 | 一条命令看清语料构成 | 输出格式/页数/文本层/语言/长度的分布 |
| G2 | 给出可执行的建议 | 明确 `--parser`、`--ocr`、`chunking.*` 取值 |
| G3 | 不解析全文 | 100 份 PDF 在分钟级完成（每份采样 ≤3 页） |
| G4 | 只读 | 不写库、不改文件、不调模型 |
| G5 | 规则可解释 | 每条建议附依据（哪项统计触发的） |

### 非目标

- 不做 OCR（只判断"需要 OCR"）；
- 不做表格结构提取（`--deep` 仅做"疑似有表格"的判断，不产出表格内容）；
- 不做语料质量评分、去重、清洗建议；
- 不自动改配置——建议由人确认后写进 `config.yaml`；
- 不替代 ingest 的 `--require` 能力校验（两者互补）。

---

## 3. 设计

### 3.1 输入与采样

```bash
tracerag profile ./corpus [--sample-pages 3] [--deep] [--out profile.json]
```

- 目录递归，按扩展名分流；不支持的扩展名计入 `unsupported`（与 ingest 口径一致）；
- **PDF**：`pdfplumber` 打开，只读前 `--sample-pages` 页的文本与页数；不解析表格、不做版面；
- **docx**：`python-docx` 读段落与表格**计数**；
- **md/txt**：读文本，统计字符与段落；
- 单文件失败（损坏、加密）记入 `errors`，不中断整批。

`--deep`（可选）：对采样页跑一次 `extract_tables()`，只报告"检测到 N 张表"，用于判断是否需要 docling。

### 3.2 统计项

| 维度 | 指标 |
|---|---|
| 格式 | 各扩展名文件数、总字节 |
| 分页 | 有分页/无分页文件数；PDF 页数中位数、p90 |
| 文本层 | 无文本层 PDF 数（采样页平均字符 < 20） |
| 语言 | CJK 字符占比、拉丁字符占比 → `zh` / `en` / `mixed` / `unknown` |
| 结构 | 段落长度中位数（字符）、超长段落占比、`--deep` 下疑似表格数 |
| 规模 | 总字符数（采样外推）、预计 chunk 数粗估 |

### 3.3 推荐规则（只依赖结构）

| 触发条件 | 建议 | 依据 |
|---|---|---|
| 存在无文本层 PDF | `--ocr` | 扫描件不 OCR 就是空文档 |
| `--deep` 检测到表格 ≥ 10% 文档 | `--parser docling` | docling 能保留表格行列 |
| 存在无分页文档（docx/md/txt） | 提示"引用只能到 p.1" | `page_count=1` |
| 段落长度中位数 > 400 字符 | `target_tokens` 上调到 768 | 长段落切太小会丢上下文 |
| 段落长度中位数 < 80 字符 | `target_tokens` 下调到 384 | 短段落切太大会混条 |
| CJK 占比 < 0.2 | 提示"闸门/生成提示词目前是中文，建议先做英文提示词评估" | 提示词硬编码中文 |
| 不支持的扩展名 > 0 | 列出扩展名与数量 | 这些文件会被跳过 |

所有涉及 `chunking.*` 的建议都附一句：**"只是起点，需用 L1/L2 评测确认"**。

### 3.4 输出

人读摘要示例：

```text
文件 33 个（.pdf 31 / .docx 2），共 87 MB
PDF：31 份，页数中位 8、p90 24；3 份无文本层
语言：CJK 93% / 拉丁 7% → 中文为主
段落：中位 210 字符，超长（>800）占 4%
建议：
  - parser: docling（12% 文档疑似含表格）
  - ocr:    需要（3 份无文本层，约 30 秒/页）
  - chunking: target=512 max=800 overlap=64 parent=1536（默认，无需调整）
  - 警告：2 份非分页文档，引用只能定位到 p.1
提示：以上是结构推断，落地前请用 L1/L2 评测确认。
```

JSON（`--out`）同字段，便于写进交付记录。

### 3.5 `chunking.*` 进配置

```yaml
chunking:
  target_tokens: 512
  max_tokens: 800
  overlap_tokens: 64
  parent_target_tokens: 1536
```

- 默认值与现在完全一致（不改变行为）；
- `cli.py` / `pipeline.py` 里 `ChunkerConfig()` 改为从 `settings.chunking` 构造；
- 改动写进 `index_versions`（`chunker_version` 已含参数摘要，需确认口径）。

---

## 4. 工作内容

| ID | 任务 | 文件 | 验收 |
|---|---|---|---|
| W1 | 统计与采样 | `ingestion/profile.py`（新增） | 对 33 份真实语料跑通，PDF/docx/md 都有数 |
| W2 | 推荐规则（纯函数） | 同上 | 合成统计 → 预期建议，单测覆盖每一条 |
| W3 | CLI `profile` | `cli.py`、`cli` 帮助 | `--out` 产出 JSON；`--deep` 能报表格数 |
| W4 | `chunking.*` 配置 | `core/config.py`、`cli.py`、`ingestion/pipeline.py` | 默认值不变；改配置后 ingest 生效 |
| W5 | 测试与文档 | `tests/`、`docs/usage.md`、`docs/deployment-matrix.md` | 单测 + 真语料冒烟 |

**预估**：1.5 天（W1 0.5 / W2 0.3 / W3 0.3 / W4 0.3 / W5 0.1），比原估 1–2 天略保守。

---

## 5. 验证

| # | 验证 | 方式 | 通过标准 |
|---|---|---|---|
| V1 | 真语料冒烟 | 对 `E:\Rag\.local\corpus-law`（docx）与 `E:\Ragagent\bench\samples\real`（PDF）各跑一次 | 分钟级完成；无文本层/表格判断与人工抽样一致 |
| V2 | 纯函数单测 | 合成统计 | 7 条规则逐条命中，且不误触发 |
| V3 | 只读 | 跑前后 `git status` + 数据库行数 | 无变化 |
| V4 | 配置生效 | 改 `chunking.target_tokens` 后 ingest 一份 | `index_versions` 的 `chunker_version` 变化，块数变化符合预期 |
| V5 | 回归 | `pytest` / `ruff` / `mypy` | 全绿 |

---

## 6. 风险与回滚

| 风险 | 影响 | 处置 |
|---|---|---|
| 采样页不代表全文 | 建议偏乐观 | 报告里标注"基于采样"，给出置信度低时的提示 |
| pdfplumber 在损坏 PDF 上慢/卡 | 单文件拖住整批 | 单文件异常计入 `errors` 并继续；**不做硬超时**（Windows 上无法可靠中断已进入的解析） |
| 推荐被当成"最优参数" | 盲调导致掉点 | 文案固定写"需评测确认"；不自动写配置 |
| `chunking.*` 改动影响既有索引 | 块数变化 | 默认值与现在一致，保证零行为变化；改值走蓝绿 |

**回滚**：纯新增命令 + 配置项默认值不变；回滚 revert 即可。

---

## 7. 未决问题

| # | 问题 | 建议 |
|---|---|---|
| Q1 | 表格判断用 `--deep`（慢）还是默认开？ | 默认关，`--deep` 显式开启 |
| Q2 | 采样页数默认 3 是否够？ | 先 3，报告里给出"采样覆盖率" |
| Q3 | 语言判断是否用分词器？ | 不用，CJK/拉丁字符占比足够 |
| Q4 | 是否把 profile 结果写进 `documents.meta`？ | 不写；它是入库前的体检，不是文档属性 |

---

## 8. 实施记录（2026-12-10）

| 文件 | 改动 |
|---|---|
| `src/tracerag/ingestion/profile.py`（新增） | `scan` / `summarize` / `recommend` / `render` / `to_payload`；PDF 视觉块重建 |
| `src/tracerag/cli.py` | 新增 `profile` 子命令；`_chunker_config()` 统一构造切分配置 |
| `src/tracerag/core/config.py` | 新增 `ChunkingConfig` 与 `settings.chunking` |
| `src/tracerag/chunking/structure.py` | `chunker_version_for()`：算法版本 + 参数摘要 |
| `src/tracerag/ingestion/pipeline.py` | 写入 `chunker_version_for(cfg)` |
| `tests/test_profile.py`（新增） | 12 条用例：推荐规则、文本/docx 扫描、PDF 块重建、不支持的扩展名 |
| `docs/`、`CHANGELOG.md` | configuration / usage / deployment-matrix / 变更记录 |

验证结果：

```text
pytest tests/test_profile.py         → 12 passed
pytest（带 TRACERAG_TEST_DSN，全量） → exit 0
ruff / mypy                          → 全绿
tracerag profile E:\Ragagent\bench\samples\real
  → 34 个文件（.csv 1 / .pdf 33）、86.1 MB、14.6 秒
  → 2 份无文本层（建议 OCR）、语言 mixed（CJK 58%）、切分保持默认
```

归档：随 PR #71 合入 main（2026-12-10）。
