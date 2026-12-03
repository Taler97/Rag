# RAG 智能知识库

> 把“能回答”做成“可验证、可回滚、可增长”的私有知识库。

面向企业内部的文档问答、制度检索、技术资料助手。项目重点不是再做一个聊天框，而是让每一次回答都有证据、每一次调参都有对照、每一次语料变化都可回滚。

---

## 快速开始

### 前置条件

| 依赖 | 建议版本 | 说明 |
|---|---|---|
| Python | 3.12+ | 后端服务与 CLI |
| PostgreSQL | 16 + pgvector | 默认端口 `15432` |
| Docker | 可选 | 只启动数据库或整套服务 |
| 模型服务 | OpenAI 兼容 | 默认 `http://127.0.0.1:8770`，提供 embedding / rerank |
| LLM API Key | DeepSeek / DashScope | 生成答案；不配置时可先跑检索 |

### 5 分钟跑通

以下命令以 Windows PowerShell 为例；Linux / macOS 把 `copy` 换成 `cp`。

```powershell
git clone <your-repo> rag
cd rag
python -m venv .venv
.venv\Scripts\activate
pip install -e ".[dev]"
copy .env.example .env
copy config.example.yaml config.yaml
```

启动 PostgreSQL：

```powershell
docker compose up -d rag-postgres
python -m rag.cli migrate
```

准备模型服务后，导入一份 IR（解析产物）：

```powershell
python -m rag.cli ingest-ir --ir <your.ir.json> --activate
```

启动 Query API：

```powershell
python -m uvicorn rag.api.app:app --host 127.0.0.1 --port 8081
```

发起第一次提问：

```powershell
Invoke-RestMethod -Uri http://127.0.0.1:8081/v1/query -Method Post `
  -ContentType "application/json" `
  -Body '{"query":"这份制度适用于哪些人？"}'
```

启动质量面板：

```powershell
python -m uvicorn rag.eval.api:app --host 127.0.0.1 --port 8083
```

浏览器打开：

```text
http://127.0.0.1:8083/v1/dashboard
```

### 用 Docker Compose 启动整套服务

```powershell
copy .env.example .env
# 填写 DASHSCOPE_API_KEY、GATEWAY_API_KEY
docker compose up -d --build
```

对外入口是 `http://127.0.0.1:8080`。ingest 容器通过 `host.docker.internal:8770` 访问开发机上的本地模型服务；生产环境请换成独立的模型网关。

Compose 默认只暴露 Gateway 的 `8080`；如果要从宿主机打开质量面板，给 `eval` 服务增加端口映射：`ports: ["127.0.0.1:8083:8083"]`。

### 验证是否正常

```powershell
curl http://127.0.0.1:8081/health
curl http://127.0.0.1:8080/health
curl http://127.0.0.1:8083/v1/dashboard/data
```

预期：`/health` 返回 `200`；本地模式下 `/v1/dashboard/data` 返回 trace、gate、实验和探针数据。

---

## 特色功能介绍

### 1. 检索不是“一把梭”，而是可解释的链路

- 向量召回 + 精排，支持父子块与精确引用；
- 每条 trace 记录召回、rerank、gate、生成、引用校验的耗时与结果；
- 支持 `request_id` 回查完整链路，定位是“没召回”“排错了”还是“生成了但没引用”。

客户价值：**出了问题能定位，不用靠猜。**

### 2. 可答性闸门：不知道就明确说不知道

回答前先判断证据是否足够，输出 `full` / `partial` / `none`：

| 判定 | 行为 |
|---|---|
| full | 正常回答，附引用 |
| partial | 只回答有证据的部分，明确缺口 |
| none | 拒答，不编造 |

客户价值：**降低“看起来很确定、实际是幻觉”的风险。**

### 3. 引用校验与 NLI 支持检查

- 校验引用编号是否存在、是否真的被答案使用；
- 可选 NLI 判断“证据是否支持这句话”；
- 输出引用列表、未使用引用、未知引用、支持率。

客户价值：**每条结论都能追溯到原文。**

### 4. 评测、归因、反馈形成闭环

- L1 检索指标：hit@1 / hit@5 / MRR；
- L2 闸门与上下文指标；
- L3 答案正确性、引用支持、反事实；
- 失败样本自动归因到阶段：检索、排序、闸门、上下文、生成；
- 用户反馈写回 trace，作为下一轮抽样与归因输入。

客户价值：**优化有数据依据，不是“感觉好多了”。**

### 5. 变更安全：shadow → canary → 护栏 → 自动回滚

```text
shadow 回放（不碰真实流量）
  → canary 小流量对照
  → p95 / 成本 / 回答率护栏
  → 越界自动回滚
  → 冷却期与周预算防振荡
```

- 实验按 `request_id + experiment_id` 稳定分桶；
- 护栏越界写 `rolled_back`，API 自动回 control；
- 7 天同参数冷却、30 天 2 次回滚冻结、每周变更预算；
- 配置版本作为审计与回滚锚点。

客户价值：**敢上线新策略，因为坏了能退回来。**

### 6. 语料增长与蓝绿重建

- 固定探针集，入库前后自动对比 hit@1 / hit@5 / p95；
- 语料 ×3 演练能识别“文档变多但质量下降”；
- `rag rebuild` 支持 legacy IR 与 RGB 两类目标库重建；
- 探针通过才建议切换，失败保留现场。

客户价值：**知识库从 100 篇涨到 1000 篇，不会静默变差。**

### 7. 运营面板与 CLI

- 动态 HTML 面板：trace、gate、arm、实验、失败类型、配置版本、探针；
- 静态导出：`rag dashboard --out dashboard.html`；
- 常用命令：`rag search`、`rag probe`、`rag canary`、`rag params`、`rag config`、`rag autopilot`、`rag rebuild`。

客户价值：**日常运营不需要读代码。**

---

## 为什么选这个项目

### 1. 不是“Demo 能答”，而是“效果可证明”

普通 RAG Demo 只展示一个回答；本项目同时给出：

- 检索命中与排序指标；
- 闸门判定与拒答率；
- 引用支持与失败归因；
- 每次实验的对照、显著性与回滚记录。

### 2. 变更可回滚，风险可控

从 prompt、召回参数到 rerank 融合策略，都能通过 shadow/canary 验证；越界自动回滚。对客户来说，最大的价值不是“永远不变”，而是“变坏了能快速恢复”。

### 3. 成本可控

- 本地 embedding / rerank，避免每次检索都调用云端；
- 按 query 记录 token 成本；
- 护栏直接限制单次成本与 p95；
- 低流量场景不做 bandit，不烧无意义的实验流量。

### 4. 数据可控，可私有化

- PostgreSQL + pgvector 单库；
- 模型可本地部署，也可切换云 API；
- 不依赖外部 SaaS 才能跑通；
- 适合制度、研发、客服等敏感文档。

### 5. 能随语料演进

很多系统在文档从 100 篇涨到 1000 篇后静默退化；本项目用固定探针、蓝绿重建、入库阻断把“增长”变成可验收的工程流程。

### 6. 工程交付完整

- 4 个服务边界：Gateway / Query / Ingest / Eval；
- 数据库迁移、配置版本、任务队列端口；
- 91 个单元测试 + 4 个跳过；集成测试 95 个通过；
- GitHub Actions 跑 ruff、mypy、pytest、go vet、go test；
- 有部署脚本、runbook、开发指南和客户文档。

### 一张表对比

| 维度 | 普通 RAG Demo | 本项目 |
|---|---|---|
| 回答 | 能生成 | 生成 + 引用 + 拒答 |
| 问题定位 | 看日志 | trace + 阶段归因 |
| 调参 | 手工试 | 评测 + shadow + canary |
| 变坏 | 很难发现 | 护栏 + 自动回滚 |
| 语料增长 | 重新导入 | 探针 + 蓝绿 + 阻断 |
| 数据 | 依赖云 | 本地优先，可切换 |

---

## 评测与透明边界

当前 300 条 benchmark query（机器 query，非生产流量）：

| 配置 | hit@1 | hit@5 | MRR |
|---|---:|---:|---:|
| 本地 rerank | 0.670 | 0.900 | 0.771 |
| 云端校准 | 0.763 | 0.960 | 0.851 |

这说明：

- 链路与评测是可靠的；
- 本地 reranker 与云端仍有差距；
- 我们选择把差距写出来，而不是用单一漂亮数字掩盖。

适用边界：

- 适合：私有文档、质量敏感、低到中等 QPS、需要审计与回滚；
- 不适合：多租户 SaaS、超大规模并发、完全无人值守的自动改 prompt。

---

## 交付清单

| 目录 | 内容 |
|---|---|
| `src/rag` | Query / Ingest / Eval / CLI / 存储 |
| `gateway` | Go API Gateway |
| `migrations` | PostgreSQL schema 与版本 |
| `deploy` | Dockerfile、24/7 Eval 部署脚本 |
| `docs` | 开发指南、runbook、数据说明 |
| `bench` | 评测集、探针、实验报告 |

部署后可用 `GET /v1/dashboard` 查看运行状态；生产部署见 `deploy/README.md`。

---

## 一句话总结

**如果只需要一个会聊天的 Demo，有很多选择；如果需要一套能证明效果、控制风险、随语料增长的私有 RAG，本项目就是为这个目标设计的。**
