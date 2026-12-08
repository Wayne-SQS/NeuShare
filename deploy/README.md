# HTTPS 部署

生产必须走 HTTPS：JWT 是 Bearer token，明文过公网等于把登录态送人。

## 1. 拿到证书

**正式环境（推荐 Let's Encrypt）**

```bash
certbot certonly --standalone -d neushare.example.com --email you@example.com --agree-tos
cp /etc/letsencrypt/live/neushare.example.com/{fullchain,privkey}.pem deploy/certs/
```

证书续期后要 `docker compose restart frontend`（或配 certbot 的 `--deploy-hook`）。

**内网 / 自测**

```powershell
# Windows
powershell -ExecutionPolicy Bypass -File deploy/gen-selfsigned.ps1 -Cn localhost
```

```bash
# Linux / Git Bash
bash deploy/gen-selfsigned.sh localhost 365
```

> 自签证书浏览器会报警，这是预期的；只用于测试。
> 用自签证书时 `nginx -t` 会额外提示 `"ssl_stapling" ignored, issuer certificate not found`，
> 属正常现象（真实证书带完整链时不会出现），可以忽略。
> 注意自签证书不受信任，鸿蒙 App 与移动端在正式环境必须用真证书。

## 2. 启动

```bash
docker compose -f docker-compose.yml -f deploy/docker-compose.tls.yml up -d --build
```

确认：

```bash
curl -I http://你的域名            # 期望 308 跳 https
curl -I https://你的域名           # 期望 200 + Strict-Transport-Security
curl https://你的域名/health       # 期望 {"status":"ok","db":"ok","redis":"ok",...}
```

## 3. 必须同步改的配置

| 位置 | 变量 | 值 |
|---|---|---|
| 根目录 `.env` | `CORS_ORIGINS` | `https://你的域名` |
| 鸿蒙端 | `BASE_URL` | `https://你的域名` |
| 前端 | 无需改 | 使用相对路径 `/api`，同源 |

## 4. 注意事项

- **HSTS 先别急着开**：确认整站 HTTPS 正常、证书续期流程跑通后再开，否则回滚时浏览器会一直强跳 https。
  `deploy/nginx.tls.conf` 里已经写好，紧急情况把那一行 `add_header Strict-Transport-Security` 注释掉再重启。
- **证书目录权限**：`privkey.pem` 只给运行用户读，不要提交进 git（`.gitignore` 已排除 `deploy/certs/`）。
- **HTTP/2**：`deploy/nginx.tls.conf` 里 `http2 on;` 需要 nginx ≥ 1.25；更老版本改成 `listen 443 ssl http2;`。
