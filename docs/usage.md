# 使用

## CLI

安装后命令为 `rag`；也可以 `tracerag`。

| 命令 | 作用 |
|---|---|
| `tracerag migrate` | 应用数据库迁移 |
| `tracerag init` | 初始化：生成 `.env` / `config.yaml`，探测模型、对齐维度（支持 `--answers` 非交互） |
| `tracerag config check` | 只读自检：配置 vs 真实环境（`--skip-models` / `--json`） |
| `tracerag db set-embedding-dim --dim 1536` | 换 embedding 维度（安装期；重建 HNSW 索引） |
| `tracerag profile <paths>` | 语料体检：格式/结构/语言统计 + parser/切分建议（只读） |
| `tracerag ingest <paths...> --activate` | 端到端入库：文件/目录 → 解析 → 切块 → 向量 → 探针 → 激活 |
| `tracerag ingest <scan.pdf> --ocr` | 扫描件补 OCR（本地 RapidOCR，约 30 秒/页，一次性） |
| `tracerag ingest-ir --ir <file> --activate` | 导入解析产物 |
| `tracerag ingest-legacy --runs ... --storage ...` | 导入旧项目 IR |
| `tracerag documents list` / `delete` / `restore` / `reindex` | 文档生命周期（删除为软删，历史 trace 仍可回查） |
| `tracerag search <query>` | 命令行检索 |
| `tracerag gold bootstrap --limit 50` | 从语料生成候选金标（合成问题 + 检索回捞，需人工确认） |
| `tracerag source <chunk_id> --context 1` | 按引用还原原文：章节、页码/字符区间、上下文块 |
| `tracerag regress --cases bench/regress/cases.jsonl` | 回答质量回归夹具（拒答/错答/漏引用/截断） |
| `tracerag probe --queries <jsonl>` | 跑固定探针，和 baseline 对比 |
| `tracerag shadow --limit 300` | 回放 trace，比较排序策略 |
| `tracerag canary start` / `tracerag canary tick` | 创建 / 检查 canary |
| `tracerag params seed` / `tracerag params list` | 参数注册表 |
| `tracerag config show` / `create` / `activate` / `list` | 配置版本 |
| `tracerag autopilot propose` | 热参数建议 |
| `tracerag autopilot escalate` | 冷变更 campaign 建议 |
| `tracerag dashboard --out dashboard.html` | 导出静态面板 |
| `tracerag rebuild --target-dsn <dsn> ...` | 蓝绿重建目标库 |

查看帮助：

```bash
rag --help
tracerag rebuild --help
```

## HTTP API

Query 服务默认 `:8081`。

### 提问

```bash
curl -X POST http://127.0.0.1:8081/v1/query \
  -H "Content-Type: application/json" \
  -d '{"query":"这份制度适用于哪些人？","top_k":8}'
```

返回字段包括：`answer`、`gate`、`citations`、`citation_check`、`support`、`evidence`、`latency_ms`、`request_id`。

### 反馈

```bash
curl -X POST http://127.0.0.1:8081/v1/feedback \
  -H "Content-Type: application/json" \
  -d '{"request_id":"<uuid>","type":"rating","value":"up"}'
```

### 回查请求

```bash
curl http://127.0.0.1:8081/v1/traces/<request_id>
```

### 从引用回到原文

答案里的每个引用都带 `chunk_id`；拿它换回原文与位置：

```bash
curl "http://127.0.0.1:8081/v1/chunks/<chunk_id>?context=1"
tracerag source <chunk_id> --context 2   # 同一份数据的 CLI 形态
```

返回正文、`section_path`（无分页文档靠它定位）、页码与页内字符区间，以及前后兄弟块。

### 文档与归因（演示）

```bash
curl http://127.0.0.1:8081/v1/documents
curl http://127.0.0.1:8081/v1/documents/<doc_id>
curl "http://127.0.0.1:8081/v1/traces/<request_id>/attribution?gold=<chunk_id>"
```

不带 `gold` 时只能做 trace 层归因；带 gold 后可判断候选、上下文、引用位置。

完整归因（会调用 LLM 做判分/反事实，约 10–30 秒）：

```bash
curl -X POST http://127.0.0.1:8081/v1/traces/<request_id>/attribution/deep \
  -H "Content-Type: application/json" \
  -d '{"gold_chunk_ids":["<chunk_id>"],"gold_answer":"<gold answer>"}'
```

### 健康检查

```bash
curl http://127.0.0.1:8081/health
```

## 面板

```bash
python -m uvicorn tracerag.eval.api:app --host 127.0.0.1 --port 8083
```

| 路径 | 内容 |
|---|---|
| `/v1/dashboard` | HTML 面板，按 `dashboard.refresh_seconds` 刷新 |
| `/v1/dashboard/data` | JSON 快照 |
| `/health` | Eval API 健康检查 |

静态导出：

```bash
tracerag dashboard --out bench/reports/dashboard.html
```

## 常见流程

### 导入后跑探针

```bash
tracerag ingest-ir --ir <file> --activate
tracerag probe --queries bench/datasets/probes_30.jsonl \
  --baseline bench/reports/probe_baseline_30.json \
  --out bench/reports/probe_latest.json
```

`ingest-legacy` / `ingest-rgb` 支持入库后自动跑探针并使用 `--block-on-degraded` 阻断。

### 评估排序策略

```bash
tracerag shadow --limit 300 --out bench/reports/shadow.json
```

### 创建 canary

```bash
tracerag canary start
tracerag canary tick
```

canary 默认关闭；打开前先确认参数已注册、实验有对照流量。

### 蓝绿重建

```bash
tracerag rebuild --target-dsn <green_dsn> --rgb <rgb.jsonl> \
  --probe-queries <probes.jsonl> \
  --probe-baseline <baseline.json>
```

`promote=true` 只表示建议切换；真正切换在部署层改 `TRACERAG_DATABASE__DSN`。
