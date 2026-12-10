# 文档

README 只保留项目概览和最短上手路径；细节按主题拆分：

| 文档 | 适合谁 | 内容 |
|---|---|---|
| **[quickstart-15min.md](quickstart-15min.md)** | **第一次上手** | **主线：15 分钟从 PDF 到一次可核对的问答** |
| [getting-started.md](getting-started.md) | 第一次运行 | 安装、Docker、配置、导入、验证 |
| [configuration.md](configuration.md) | 部署/调参 | 环境变量、YAML、模型 provider |
| [usage.md](usage.md) | 日常使用 | CLI、HTTP API、面板、实验流程 |
| [architecture.md](architecture.md) | 开发/评审 | 服务边界、请求链路、数据模型 |
| [model-gateway.md](model-gateway.md) | 开发/运维 | 自研模型网关：接口契约、注册表、限流与计价、独立化路径（草案） |
| [proposal-cost-accounting.md](proposal-cost-accounting.md) | 开发/运维 | 废弃成本判定提案：删护栏/面板/预算分支，不做计价，附归档规则（待批准） |
| [deployment-matrix.md](deployment-matrix.md) | 交付/售前 | 客户部署差异矩阵：18 个差异轴、L0–L3 分档、最小配置面、交付 checklist |
| [proposal-embedding-dim.md](proposal-embedding-dim.md) | 开发/交付 | 提案：去掉向量维度写死（L3→L1），安装期命令 + 启动校验（待批准） |
| [proposal-corpus-profile.md](proposal-corpus-profile.md) | 开发/交付 | 提案：语料画像探针（采样体检 + parser/切分建议）与 `chunking.*` 配置（待批准） |
| [proposal-init-wizard.md](proposal-init-wizard.md) | 交付/运维 | 已实现：`tracerag init` 初始化向导与 `config check` 自检 |
| [answerability.md](answerability.md) | 算法/产品 | 闸门判决、拒答策略、degraded 处理 |
| [trace.md](trace.md) | 开发/运维 | 一次请求留下什么、怎么回查 |
| [gold.md](gold.md) | 算法/评测 | gold 的角色、冷启动、反馈沉淀 |
| [evaluation.md](evaluation.md) | 算法/评测 | 指标、benchmark、探针、报告 |
| [operations.md](operations.md) | 运维 | 部署、24/7、升级、排障 |
| [auth.md](auth.md) | 认证/前端 | 注册、登录、验证码、JWT |
| [status.md](status.md) | 所有人 | Roadmap、限制、FAQ |
| [development-guide.md](development-guide.md) | 贡献者（不是上手材料） | 设计决策、历史实验、实现细节；90 KB，按需检索 |
| [runbook.md](runbook.md) | 运维 | 命令速查与故障处理 |
| [data.md](data.md) | 数据/评测 | 数据集格式与资产 |

根目录还有：

- [CONTRIBUTING.md](../CONTRIBUTING.md)：贡献流程；
- [SECURITY.md](../SECURITY.md)：安全策略；
- [CODE_OF_CONDUCT.md](../CODE_OF_CONDUCT.md)：行为准则；
- [deploy/README.md](../deploy/README.md)：部署细节。
