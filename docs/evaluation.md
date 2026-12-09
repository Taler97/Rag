# 评测

评测目标：让每次检索、闸门、生成、参数变更都有可复现的数字。

## 指标

| 层 | 指标 | 说明 |
|---|---|---|
| L1 检索 | hit@1 / hit@5 / MRR | 金标 chunk 是否在 top-k |
| L2 闸门 | full / partial / none、拒答率、AUC | 该答的答、该拒的拒 |
| L2 上下文 | gold context 命中、污染率、预算 | 给模型的证据是否足够干净 |
| L3 答案 | 正确性、引用支持、反事实 | 答案是否被证据支持 |
| 运行 | p95、成本、错误率 | 能否上线 |

## 当前 benchmark

300 条机器 query（不是生产流量）：

| 配置 | hit@1 | hit@5 | MRR |
|---|---:|---:|---:|
| 本地 rerank | 0.670 | 0.900 | 0.771 |
| 云端校准 | 0.763 | 0.960 | 0.851 |

结论：

- 链路和评测可靠；
- 本地 reranker 与云端仍有差距；
- 机器 query 会高估真实分布，生产必须用真人 query 复核。

## 数据集

- `bench/datasets/`：query、qrels、探针；
- `bench/reports/`：shadow、gate、RRF、蓝绿、soak；
- `bench/datasets/probes_30.jsonl`：30 条固定探针；
- `bench/datasets/probes_rgb_30.jsonl`：RGB 探针；
- `rgb_zh_fact_reconstructed.jsonl`：从现有库反推的演练输入，不是原始 RGB。

格式见 [data.md](data.md)。

## 命令

### 固定探针

```bash
tracerag probe --queries bench/datasets/probes_30.jsonl \
  --baseline bench/reports/probe_baseline_30.json \
  --out bench/reports/probe_latest.json
```

### 排序策略回放

```bash
tracerag shadow --limit 300 --out bench/reports/shadow.json
```

### RGB 引文/反事实

```bash
tracerag eval-rgb --path bench/datasets/rgb_zh_fact_reconstructed.jsonl --out bench/reports/rgb_eval.json
```

### 报告要求

涉及检索、切分、embedding、闸门、生成、引用规则的 PR，必须附：

- 数据集与版本；
- `config_version` / `index_version`；
- 改动前后指标；
- 退化是否可接受；
- 报告路径（`bench/reports/`）。

## 评测边界

- 固定探针是回归测试，不是完整质量证明；
- 低流量下不做在线 bandit；
- 没有足够标签的指标不伪造，guardrails 会标 `skipped`；
- 生产验收需要真实流量、真人抽样和外部监控。

## 相关文档

- [gold.md](gold.md)：gold 的角色、冷启动与反馈沉淀；
- [answerability.md](answerability.md)：闸门判决与策略；
- [development-guide.md](development-guide.md)：历史实验与负结果；
- [data.md](data.md)：数据格式；
- [status.md](status.md)：当前指标限制。
