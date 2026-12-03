# 数据说明

> 仓库放代码、格式样例和**评测报告**；原始语料与模型权重不入库。

## 1. 哪些入库、哪些不入库

入库：

- 评测报告（`bench/reports/`）：体积可控，且是"系统是否变好"的直接证据；
- 格式样例（如 `bench/datasets/l1_sample.jsonl`）：用于对齐字段。

不入库：

- 原始语料：含第三方文档，分发有版权与隐私风险；
- 模型权重：体积大，且已有固定下载渠道；
- `.env` / `config.yaml`：含密钥与本地路径。

语料与权重走私有渠道（对象存储 / 私有 Release / 本地目录），仓库只保留获取说明。

## 2. 资产清单

| 资产 | 用途 | 仓库内 | 缺失时的影响 |
|---|---|---|---|
| 33 份中文 / 英文 PDF 与解析 IR | M1 基线语料 | 无 | `ingest-legacy`、`eval-l1` 无法运行 |
| 机器 query（300 条，带 `chunk_id` 金标） | L1 回归 | 无 | `eval-l1` 无法运行 |
| 真人 query（30 正式 + 24 口语） | 真实分布评测 | 无 | 只能看机器集，指标会虚高 |
| 域外探测（30 条） | L2 泄漏率 | 无 | 闸门泄漏率无法度量 |
| RGB `zh_fact`（100 条） | 检索 + 答案 + 反事实 | 无 | `ingest-rgb`、`eval-rgb` 无法运行 |
| 固定探针（30 条） | 入库 / 重建后健康检查 | `bench/datasets/probes_30.jsonl` | 只能靠全量评测，成本高 |
| L1 格式样例（3 条） | 对齐字段 | `bench/datasets/l1_sample.jsonl` | 仅用于看格式，**不能直接评测** |
| 历史报告 | 指标对照 | 有（`bench/reports/`） | 不影响运行，只影响对照 |

历史报告由 `eval-*` 命令生成，随仓库提交，便于对比改动前后的指标。

获取方式：

- 由仓库所有者通过私有渠道提供（对象存储 / 私有 Release）；
- 若本机保留旧项目：语料在 `<legacy-ragagent>/bench/samples/real/{zh,en}`，查询集与基线报告在 `<legacy-ragagent>/_archive/<date>-clean-reset/bench/baseline/`；
- 模型权重从 HuggingFace / ModelScope 下载，路径用 `BGE_M3_PATH`、`QWEN3_RERANK_PATH`、`NLI_MODEL_PATH` 指定。

## 3. 数据格式

### 3.1 L1 查询集（`eval-l1 --queries`）

JSONL，每行一条。**必须带 `chunk_id` 金标**，否则无法计算命中：

```json
{"qid": "q001", "query": "新能源基地配置新型储能的规模是多少？", "chunk_id": "doc_ab12cd34ef56:v1:00003", "qtype": "direct", "kind": "zh"}
```

| 字段 | 必填 | 说明 |
|---|---|---|
| `query` | 是 | 检索问题 |
| `chunk_id` | 是 | 金标子块 id，与库中 `chunks.chunk_id` 一致 |
| `qid` | 否 | 题号 |
| `qtype` | 否 | `direct` / `paraphrase`，用于分组 |
| `kind` | 否 | `zh` / `en` / `scanned`，用于分组 |

注意：`bench/datasets/l1_sample.jsonl` 只有 `id/query/level` 等字段，**没有 `chunk_id`**，只能当格式参考。

### 3.2 qrels locator（`eval-l1 --qrels`，可选）

不绑 `chunk_id` 的相关性标注，格式为 JSONL：

```json
{"query_id":"g0001","doc_content_hash":"<documents.content_hash>","page":3,"char_start":120,"char_end":180,"grade":1}
```

`page/char_start/char_end` 的口径：该页按阅读顺序、用换行连接、**丢弃页眉页脚**后的文本区间，左闭右开。入库时切分器会把每个子块的页内字符区间写入 `chunks.meta.char_spans`；`eval-l1` 用区间交集把 qrels 映射到当前 chunk。

注意：历史数据如果没有 `char_spans`，需要重新入库；映射不到的 qrels 会计入报告的 `unresolved_queries`，不会静默算 0 命中。

### 3.3 RGB 基准（`ingest-rgb` / `eval-rgb`）

JSONL，每行一条记录：

```json
{
  "id": 0,
  "query": "香港第六届立法会选举有多少个议席？",
  "answer": "70",
  "fakeanswer": "60",
  "positive": ["……正确证据段落……"],
  "positive_wrong": ["……只改了一个数字的错误版本……"],
  "negative": ["……不相关段落……"]
}
```

| 字段 | 说明 |
|---|---|
| `id` | 整数，生成文档 id `rgb_zh_fact_{id:03d}` |
| `answer` / `fakeanswer` | 字符串或字符串数组；数组会按 `；` 拼接 |
| `positive` | 金标证据，检索命中的目标 |
| `positive_wrong` | 反事实干扰证据 |
| `negative` | 不相关证据 |

仓库里另有 `bench/datasets/rgb_zh_fact_reconstructed.jsonl` 和 `probes_rgb_30.jsonl`：前者从现有 `rag_rgb` 的 chunk 反推，仅用于蓝绿演练，不是原始 RGB 文件；后者是同一批 30 条 query + positive 金标。

### 3.4 旧项目批量入库（`ingest-legacy`）

需要两个参数：

```text
--runs     runs.jsonl：每行 {"doc_id": "...", "path": "<源 PDF 路径>", "status": "ok"}
--storage  目录结构：<storage>/{doc_id}/v1/ir.json
```

只有 `status == "ok"` 且能读到 `ir.json` 的文档会被入库，其余计入 `skipped`。

### 3.5 语料增长探针（`probe` / `ingest-* --probe-queries`）

JSONL，每行一条：

```json
{"qid":"q0001","query":"...","gold_chunk_ids":["doc_xxx:v1:00001"]}
```

`gold_chunk_ids` 也接受单数 `chunk_id`。探针只读、不写库；入库命令可在入库后自动跑同一组探针。

## 4. 最小可复现路径

没有历史资产时，用 3 份自造 IR 也能验证链路：

1. **造 IR**：以 `tests/test_ingest_retrieval.py` 里的 `_make_ir()` 为模板，改成自己的 `doc_id` 和正文，存成 `ir.json`。
2. **入库**：`tracerag ingest-ir --ir ir.json --activate`。
3. **取金标**：从入库输出或数据库拿到子块 id：

   ```sql
   SELECT chunk_id, left(text, 60) FROM rag.chunks WHERE doc_id = 'doc_xxx' AND NOT is_parent;
   ```

4. **写查询集**：按 3.1 的格式写 5–10 条 `queries.jsonl`。
5. **评测**：`tracerag eval-l1 --queries queries.jsonl`。

这条路径只验证"能跑通"，不代表真实质量；正式指标必须用冻结数据集。

## 5. 版本与记录

- 任何评测报告都要能追溯三样东西：`config_version`、`index_version`、数据集版本。
- 数据集改动（增删题、改金标）视为**新版本**，旧报告不再可比，需在报告中注明。
- 调参只允许看 dev 集；frozen holdout 只在验收时使用。
- 冷参数变更（chunk / embedding / parser）必须在独立库重建，验证通过后再切主库。
