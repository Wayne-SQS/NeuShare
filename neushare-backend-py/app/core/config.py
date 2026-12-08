"""Application configuration — all values come from environment variables.

No real secrets are hard-coded. JWT_SECRET MUST equal neushare-ai's JWT_SECRET
at runtime so tokens issued by either service are mutually verifiable (JWT interop).
"""
import os
import logging
from pathlib import Path
from urllib.parse import quote_plus

from dotenv import load_dotenv

# config.py lives at .../neushare-backend-py/app/core/config.py -> go up 3 levels
BASE_DIR = Path(__file__).resolve().parent.parent.parent  # .../neushare-backend-py
load_dotenv(BASE_DIR / ".env")

log = logging.getLogger("config")
# 安全红线：JWT_SECRET 必须由环境变量注入，且与 neushare-ai 共用同一个值。
# 公开仓库里曾出现过明文密钥，绝不再提供硬编码 fallback；缺配置时启动即失败，
# 比「悄悄用一个谁都知道的密钥签发 token」安全得多。


def _get(key, default=None):
    v = os.getenv(key)
    return v if v not in (None, "") else default


class Settings:
    # ---- JWT ----
    jwt_secret = _get("JWT_SECRET") or ""
    jwt_expiration = int(_get("JWT_EXPIRATION", "86400000"))  # ms, matches Java

    # ---- MySQL (asyncmy) ----
    mysql_host = _get("MYSQL_HOST", "127.0.0.1")
    mysql_port = int(_get("MYSQL_PORT", "3307"))
    mysql_user = _get("MYSQL_USER", "root")
    mysql_password = _get("MYSQL_PASSWORD", "")
    mysql_db = _get("MYSQL_DB", "neushare")

    # ---- Redis (optional — cache degrades gracefully when empty/unreachable) ----
    redis_url = _get("REDIS_URL", "")

    # ---- Uploads ----
    # 默认与 neushare-ai 的 UPLOADS_DIR 指向同一目录（仓库根 uploads/），
    # 否则本地跑两个服务时会各写各的：主后端存的文件 AI 侧读不到。
    upload_path = _get("UPLOAD_PATH", "../uploads")

    # ---- CORS ----
    cors_origins = [o.strip() for o in _get("CORS_ORIGINS", "http://localhost:3000").split(",") if o.strip()]

    # ---- V7 BYOK ----
    ai_key_encrypt_secret = _get("AI_KEY_ENCRYPT_SECRET", "")

    # ---- V5 search ----
    search_fulltext_enabled = _get("SEARCH_FULLTEXT_ENABLED", "true").lower() == "true"

    # ---- Service ----
    port = int(_get("PORT", "8080"))

    # ---- 安全 / 限流 / 幂等（上线必需项）----
    # 登录失败限流：同账号每分钟 N 次、同 IP 每分钟 M 次；连续失败到阈值后锁定 L 分钟。
    rate_limit_enabled = _get("RATE_LIMIT_ENABLED", "true").lower() == "true"
    login_limit_per_account = int(_get("LOGIN_LIMIT_PER_ACCOUNT", "10"))
    login_limit_per_ip = int(_get("LOGIN_LIMIT_PER_IP", "60"))
    login_fail_threshold = int(_get("LOGIN_FAIL_THRESHOLD", "5"))
    login_lock_minutes = int(_get("LOGIN_LOCK_MINUTES", "15"))
    # 写接口幂等键（Idempotency-Key 请求头），缓存时长默认 24h
    idempotency_enabled = _get("IDEMPOTENCY_ENABLED", "true").lower() == "true"
    idempotency_ttl = int(_get("IDEMPOTENCY_TTL", "86400"))
    # 请求体 / 上传文件上限，默认 50 MB
    max_upload_bytes = int(_get("MAX_UPLOAD_BYTES", str(50 * 1024 * 1024)))

    # ---- 可观测性 ----
    # 生产默认关闭 /docs（OpenAPI 会暴露全部内部接口形状）
    enable_docs = _get("ENABLE_DOCS", "false").lower() == "true"
    log_json = _get("LOG_JSON", "true").lower() == "true"
    metrics_enabled = _get("METRICS_ENABLED", "true").lower() == "true"
    sentry_dsn = _get("SENTRY_DSN", "")
    sentry_traces_sample_rate = float(_get("SENTRY_TRACES_SAMPLE_RATE", "0"))

    # ---- 数据库连接池 ----
    # pool_size 太小会在高并发检索下排队（压测：400 并发检索 p99 4.4s 主要是在等连接）
    db_pool_size = int(_get("DB_POOL_SIZE", "20"))
    db_max_overflow = int(_get("DB_MAX_OVERFLOW", "20"))
    db_pool_timeout = int(_get("DB_POOL_TIMEOUT", "30"))

    # ---- 计数校准（原 Java @Scheduled 定时任务的等价物，见 app/tasks/counter_calibration.py）----
    counter_calibration_enabled = _get("COUNTER_CALIBRATION_ENABLED", "true").lower() == "true"
    counter_calibration_hour = int(_get("COUNTER_CALIBRATION_HOUR", "3"))

    def validate(self) -> None:
        if not self.jwt_secret:
            raise RuntimeError(
                "JWT_SECRET 未配置。请在 .env 中设置，并与 neushare-ai 使用同一值（HS256/384/512）。"
            )
        if len(self.jwt_secret.encode("utf-8")) < 32:
            # HS256 的密钥太短等于形同虚设；历史上公开仓库里出现过短密钥
            raise RuntimeError("JWT_SECRET 至少需要 32 字节，否则签名强度不足。")

    @property
    def db_url(self) -> str:
        return (
            f"mysql+asyncmy://{self.mysql_user}:{quote_plus(self.mysql_password)}"
            f"@{self.mysql_host}:{self.mysql_port}/{self.mysql_db}?charset=utf8mb4"
        )

    @property
    def upload_dir(self) -> Path:
        p = Path(self.upload_path)
        if not p.is_absolute():
            p = (BASE_DIR / p).resolve()
        return p


settings = Settings()
settings.validate()
