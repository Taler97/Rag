# Changelog

## 0.1.0 — 未发布

首个可安装版本。目标不是加功能，而是把"从一堆 PDF 到一个可信答案"这条路径补成任何一台干净机器都能走完。

### 可用性

- **新增 `tracerag ingest`**：目录递归 → 解析 → 切块 → 向量 → 探针 → 激活，一条命令完成。
  - 支持 `.pdf` / `.md` / `.txt`；PDF 走 pdfplumber（`pip install "tracerag[ingest]"`），只处理有文本层的 PDF，扫描件明确报 `empty_text_layer` 而不是产出空文档。
  - 内容未变自动跳过（`--force` 强制重入），单份失败不影响整批（`--fail-fast` 可改变）。
  - `--dry-run` 只解析并统计，不写库。
- **新增 `scripts/gen_env.py`**：一条命令生成带随机密钥的 `.env`。
- **新增 `tracerag --version`**。

### 部署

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
- 新增 `docs/first-run-plan.md`：这次补齐的完整计划、验收与未做项。

### 依赖清理

删掉声明了但从未被 import 的依赖：`tenacity`、`structlog`、`scikit-learn`、`ranx`、
`pytest-asyncio`（连 `eval` extra 一并移除）。验证方式是先从虚拟环境卸载它们再跑
全量 lint / mypy / pytest —— 而不是只看 grep。
`docs/development-guide.md` 的依赖清单同步改成实际使用的集合。

### 未做（见 `docs/first-run-plan.md`）

- 扫描件 OCR；docling 版面/表格解析器（`Parser` 端口已就位，可增量接入）。
- 冷启动门禁 G2（ingest + query 的端到端 CI 断言）。
- OpenAI 兼容端点：按设计放在 `examples/` 薄适配，不进核心。
