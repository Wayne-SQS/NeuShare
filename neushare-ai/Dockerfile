# NeuShare AI 服务（FastAPI + LangGraph + FAISS）
# 镜像较大（torch / sentence-transformers / faiss-cpu 合计约 2 GB），建议内网构建后复用
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Asia/Shanghai

WORKDIR /app

# faiss / 部分依赖无预编译 wheel 时需要编译工具链；curl 给下面的 MinerU CLI 用
RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential curl ca-certificates \
 && rm -rf /var/lib/apt/lists/*

# MinerU 云端解析 CLI（7.5 MB Go 单二进制，2026-12）。
# 只有 MINERU_ALLOW_REMOTE=true 且上传者授权时才会被调用，默认完全不参与主链路。
# 下载失败**不算构建失败**：没有这份二进制时会自动降级回本地 pypdf / OCR。
RUN sh -c 'curl -fsSL --max-time 180 https://cdn-mineru.openxlab.org.cn/open-api-cli/install.sh | sh' \
 && ln -sf /root/.mineru/bin/mineru-open-api /usr/local/bin/mineru-open-api \
 || echo "[warn] MinerU CLI 未安装，课件解析将退回本地实现"

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 8000

# 单 worker：FAISS 索引 + embedding 模型常驻内存（约 1~2 GB），多 worker 会成倍占用。
# 吞吐不够优先加实例、前面挂负载均衡，而不是在本机加 worker。
# --proxy-headers：SSE 与限流都要拿真实 IP。
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]

# /ai/health 只做自检（联网状态/降级/索引），不调 LLM，适合做存活探测
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/ai/health', timeout=4).status==200 else 1)"
