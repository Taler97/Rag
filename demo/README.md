# traceRag Demo

最小演示站：注册 / 登录 / 图形验证码 / 提问 / 引用展示。

## 本地启动

1. 启动认证服务（8084）和 Query 服务（8081）；
2. 启动 BFF：

```bash
uvicorn demo.app:app --host 127.0.0.1 --port 8085
```

3. 打开 `http://127.0.0.1:8085`。

环境变量：

| 变量 | 默认 | 说明 |
|---|---|---|
| `DEMO_AUTH_URL` | `http://127.0.0.1:8084` | 认证服务 |
| `DEMO_QUERY_URL` | `http://127.0.0.1:8081` | Query 服务 |
| `DEMO_ASK_PER_MINUTE` | `20` | 每 IP 每分钟提问上限 |
| `DEMO_MAX_QUESTION_CHARS` | `500` | 问题长度 |

## Docker Compose

```bash
docker compose up -d demo
```

端口 `127.0.0.1:8085`；生产用 Caddy/Nginx 加 HTTPS，并只暴露 Demo 入口。

## 公网 HTTPS

1. 在 DNS 添加：

```text
demo.carboncc.xyz  A  8.155.139.50
```

2. 安全组放行 80 / 443。
3. 在 A 上运行 Caddy（host network，配置见 `deploy/Caddyfile.demo`）：

```bash
docker run -d --name tracerag-caddy --restart unless-stopped --network=host \
  -v /opt/tracerag-caddy/Caddyfile:/etc/caddy/Caddyfile \
  -v tracerag_caddy_data:/data -v tracerag_caddy_config:/config \
  caddy:2
```

4. 验证：

```bash
curl -I https://demo.carboncc.xyz
```

Demo 容器和 Query 只绑定 `127.0.0.1`；公网只暴露 Caddy 的 80/443。

## 安全

- 前端不保存 Query API key；BFF 持有上游地址；
- 认证 token 只存在浏览器 localStorage；
- BFF 对 `/api/ask` 做每 IP 限流；
- 认证服务自己做验证码、密码和登录失败限制；
- Demo 只应绑定内网/本机，公网需要 HTTPS 和 WAF/限流。
