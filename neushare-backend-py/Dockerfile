# NeuShare Python 主后端（FastAPI）
# 端口仍是 8080：Web 与鸿蒙端的 BASE_URL 无需改动，Nginx 与 compose 服务名保持 backend
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Asia/Shanghai \
    WEB_CONCURRENCY=2

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 8080

# --workers：单进程实测封顶 ~430 rps，压测时 p99 也明显被单事件循环串行化。
# --proxy-headers/--forwarded-allow-ips：让 request.client.host 拿到 nginx 传来的真实 IP
#   （登录限流按 IP 计数，这一项不对就会把所有请求都算在 nginx 的 IP 上）。
# --no-access-log：访问日志由 app/core/observability.py 输出结构化 JSON，避免两份重复。
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port 8080 --workers ${WEB_CONCURRENCY} --proxy-headers --forwarded-allow-ips='*' --no-access-log"]

# 容器自检：不依赖 curl，直接用标准库打 liveness（liveness 不查 DB，避免 DB 抖动导致容器反复重启）
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/health/live', timeout=3).status==200 else 1)"
