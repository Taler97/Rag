# 15 分钟：从一份 PDF 到一次可核对的问答

这条路径只做一件事：让你在 15 分钟内亲手把「文档 → 检索 → 闸门 → 带引用的答案」跑通，
并且知道**每一步该看什么来确认它真的成立**。

> 想先看效果、不想装环境：直接打开 [在线演示](https://demo.carboncc.xyz)。
> 想读设计取舍：从 [README](../README.md) 的文档表进入，不要从这里跳。

---

## 0–3 分钟：起全栈

前置：Docker Compose v2。

```bash
git clone https://github.com/Taler97/traceRag.git
cd traceRag
python scripts/gen_env.py          # 生成 .env，随机填入三个必需密钥
docker compose up -d --build
docker compose ps                  # 等到全部 healthy
```

**确认成功**：`curl -s http://127.0.0.1:8080/health` 返回 `{"status":"ok"}`。

**入口只有网关 `http://127.0.0.1:8080`**，query/ingest/eval/auth 都不发布端口——
这是有意的：直连 8081 会绕开鉴权与限流。

---

## 3–6 分钟：导入你自己的文档

把 `$PWD/docs` 换成你的目录（`.pdf` / `.docx` / `.md` / `.txt`，递归处理）：

```bash
docker compose run --rm -v "$PWD/docs:/data:ro" ingest tracerag ingest /data --dry-run
docker compose run --rm -v "$PWD/docs:/data:ro" ingest tracerag ingest /data --activate
```

第一个命令只解析统计，先看页数/块数对不对；第二个才真正入库并激活。

**确认成功**：输出里 `ingested` 等于文件数、`failed` 为 0。

> 扫描件（无文本层）会明确报 `empty_text_layer`，不会静默写入空文档。
> 当前版本不做 OCR；表格会按正文行保留，结构化表格需要 `--parser docling`（实验性）。

---

## 6–9 分钟：问第一个问题，并检查「可信」

```bash
KEY=$(grep ^GATEWAY_API_KEY .env | cut -d= -f2)
curl -s -X POST http://127.0.0.1:8080/v1/query \
  -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"query":"这份制度适用于哪些人？"}' | python -m json.tool
```

别只看 `answer`，看这四个字段——它们才是"可信"的可执行定义：

| 字段 | 该看到什么 |
|---|---|
| `gate.verdict` | `full` / `partial` / `none`。`none` 时 `answer` 是拒答文案，这是**正确行为** |
| `gate.explain` | 一句人话：为什么拒答、缺哪几条事实 |
| `citations` | 非空；每条带 `page_from/page_to`，能回到原文 |
| `citation_check.ok` | `true` 表示答案里的 `[1]` 之类编号都对应真实引用 |
| `trace_id` | 拿它回查：`tracerag trace get <trace_id>` |

问一个语料里没有的问题（例如「今天天气怎么样」），应当返回 `verdict=none` 且**不编造**。

---

## 9–12 分钟：改一份、删一份、重建

```bash
tracerag documents list                    # 看 doc_id / status / chunk_count
tracerag documents delete <doc_id>         # 软删：不再被检索，历史 trace 仍可回查
tracerag documents restore <doc_id>        # 撤销
tracerag documents reindex <doc_id>        # 用原件按当前配置重建
```

删掉之后再问一次同样的问题，引用里不应再出现这份文档；
但用旧 `trace_id` 回查时，当时的引用与正文仍然读得到——这是**软删**的意义。

---

## 12–15 分钟：换成真实模型（可选，决定答案质量）

上面用的是 compose 默认配置：本地 embedding/rerank 服务（宿主机 `127.0.0.1:8770`）+ 云端 LLM。
如果你只是验证链路，可以用离线覆盖层（hash embedding + echo 生成器，**答案没有质量**，只证明管道通）：

```bash
docker compose -f docker-compose.yml -f docker-compose.demo.yml up -d --build
```

想拿到可用的答案质量，至少要配一个真实 LLM：

```bash
# .env
DEEPSEEK_API_KEY=sk-...
TRACERAG_MODELS__LLM__PROVIDER=deepseek
```

然后 `docker compose up -d` 重启，再问一次；`gate.verdict` 与引用质量会明显不同。

---

## 常见坑

| 现象 | 原因 / 处理 |
|---|---|
| `pip install tracerag` 报找不到 | 国内镜像尚未同步，加 `-i https://pypi.org/simple` |
| compose 直接报错退出 | 缺 `.env` 里的三个必需密钥——用 `python scripts/gen_env.py` 生成，别手抄 |
| `/v1/query` 返回 503 且提示 LLM 未配置 | 没配 key。要么设 `DEEPSEEK_API_KEY`，要么用上面的离线覆盖层 |
| 返回 401 | 没带 `X-API-Key`，或 key 抄错（`.env` 里有且仅有一份） |
| 返回 429 | 触发限流；`GATEWAY_RATE_LIMIT_RPS/BURST` 可调，设 0 关闭 |
| 引用为空、`verdict=none` | 语料里确实没有；先确认文档已 `activate`，再用 `tracerag search <词>` 交叉验证 |
| PDF 解析出乱码/无内容 | 扫描件加 `--ocr`（本地 RapidOCR，约 30 秒/页）；双栏与页眉页脚已处理，可试 `--parser pdf` 强制 |

---

## 走完这条路径之后

- 想理解**为什么这样设计**：`docs/adr/`；
- 想看**质量怎么测**：`docs/evaluation.md` 与 `bench/reports/`；
- 想接**自己的应用**：网关支持 `X-API-Key` 与 `Authorization: Bearer <JWT>` 两种凭证，
  Query 服务单轮无状态，多轮改写由调用方负责（见 `docs/architecture.md`）。
