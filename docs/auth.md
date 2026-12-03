# 认证中心

独立的 FastAPI 服务，负责：

- 邮箱验证码注册；
- 图形验证码 + 密码登录；
- JWT access token / 刷新令牌签发；
- 登录事件与刷新令牌记录。

默认端口：`8084`。

## 启动

```bash
tracerag migrate
python -m uvicorn tracerag.auth.api:app --host 127.0.0.1 --port 8084
```

或 Docker Compose：

```bash
docker compose up -d auth
```

网关会代理 `/v1/auth/*`，并豁免 Gateway API key；认证服务自己做验证码与失败次数限制。

## 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/health` | 健康检查 |
| `POST` | `/v1/auth/register/code` | 发送注册邮箱验证码 |
| `POST` | `/v1/auth/register` | 邮箱验证码注册，返回 tokens |
| `GET` | `/v1/auth/captcha` | 获取图形验证码 SVG |
| `POST` | `/v1/auth/login` | 邮箱 + 密码 + 图形验证码登录 |
| `POST` | `/v1/auth/refresh` | 刷新令牌轮换 |
| `GET` | `/v1/auth/me` | 当前用户 |
| `POST` | `/v1/auth/logout` | 撤销刷新令牌 |

## 注册流程

```text
POST /v1/auth/register/code  {email}
  → 生成 6 位验证码，存 hash，发邮件
POST /v1/auth/register       {email,password,code}
  → 校验验证码，创建用户，返回 access + refresh
```

```bash
curl -X POST http://127.0.0.1:8084/v1/auth/register/code \
  -H "Content-Type: application/json" \
  -d '{"email":"customer@example.com"}'

curl -X POST http://127.0.0.1:8084/v1/auth/register \
  -H "Content-Type: application/json" \
  -d '{"email":"customer@example.com","password":"S3cure-pass!","code":"123456"}'
```

开发模式（`auth.email_dev_mode=true`）会在响应里返回 `debug_code`，同时把验证码写日志；生产必须关闭。

生产发信用 Resend：

```text
POST https://api.resend.com/emails
Authorization: Bearer <RESEND_API_KEY>
```

服务端调用，前端不接触 key。

## 登录流程

```text
GET  /v1/auth/captcha        → captcha_id + SVG
POST /v1/auth/login          {email,password,captcha_id,captcha_code}
  → 校验图形验证码 + 密码 + 失败次数，返回 tokens
```

验证码一次性使用；错误也会消费，防止重放。

## Token

```json
{
  "access_token": "<jwt>",
  "refresh_token": "<opaque>",
  "token_type": "bearer",
  "expires_in": 1800,
  "user_id": "<uuid>",
  "email": "customer@example.com"
}
```

- access token：HS256 JWT，默认 30 分钟；
- refresh token：随机不透明串，数据库只存 SHA-256；默认 14 天；
- refresh 会轮换并撤销旧 token；
- access token 无状态，logout 只撤销 refresh；短 TTL 控制风险。

## 安全设计

- 密码：`scrypt` + 随机 salt，不存明文；
- 邮箱验证码：HMAC 后存库，6 位、10 分钟有效、最多 5 次尝试；
- 图形验证码：SVG，5 分钟有效，一次性；
- 登录失败：15 分钟内 10 次后 429；
- 注册验证码：同邮箱 1 小时最多 5 次，60 秒内不可重发；
- 刷新令牌：SHA-256 存库，轮换撤销；
- 生产必须替换 `auth.jwt_secret`，关闭 `email_dev_mode`，配置 `email_provider=resend` 与 Resend API key。

## 配置

```yaml
auth:
  jwt_secret: change-me-to-a-long-random-string
  jwt_issuer: rag-auth
  jwt_audience: rag-demo
  access_ttl_minutes: 30
  refresh_ttl_days: 14
  captcha_ttl_seconds: 300
  email_code_ttl_seconds: 600
  email_code_resend_seconds: 60
  email_provider: resend
  email_dev_mode: false
  resend_api_key: re_xxxxxxxx
  resend_from: no-reply@your-domain.com
  resend_base_url: https://api.resend.com
  # 可选：不用 Resend 时才配 SMTP
  smtp_host: ""
  smtp_port: 587
  smtp_user: ""
  smtp_password: ""
  smtp_from: no-reply@example.com
  smtp_starttls: true
  cors_origins:
    - https://demo.example.com
```

环境变量示例：

```text
TRACERAG_AUTH__JWT_SECRET=...
TRACERAG_AUTH__EMAIL_DEV_MODE=false
TRACERAG_AUTH__EMAIL_PROVIDER=resend
TRACERAG_AUTH__RESEND_API_KEY=re_xxxxxxxx
TRACERAG_AUTH__RESEND_FROM=no-reply@your-domain.com
TRACERAG_AUTH__SMTP_HOST=smtp.example.com
TRACERAG_AUTH__SMTP_USER=...
TRACERAG_AUTH__SMTP_PASSWORD=...
```

## 数据表

| 表 | 用途 |
|---|---|
| `rag.auth_users` | 用户、密码 hash、状态 |
| `rag.auth_email_codes` | 邮箱验证码 hash、过期、尝试次数 |
| `rag.auth_captchas` | 图形验证码 hash、过期 |
| `rag.auth_login_events` | 登录成功/失败事件 |
| `rag.auth_refresh_tokens` | 刷新令牌 hash、撤销 |

## 与 Demo 网站集成

- 前端只调用认证中心的公开接口；
- 登录后把 access token 放 `Authorization: Bearer`；
- access 过期用 refresh 换新；
- 不要在前端保存 `jwt_secret`、Resend key 或 SMTP 密码；
- 公开 Demo 仍需在 Gateway 做 IP/日配额限流。
