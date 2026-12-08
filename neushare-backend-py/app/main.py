"""FastAPI application entrypoint for the NeuShare Python backend (port 8080).

This is the only backend: the Spring Boot service was retired on 2026-11-18.
Port 8080 is kept because the Vue frontend, the HarmonyOS client and the AI
service all point at it (and neushare-ai already owns 8000). The response shape
is pinned by the frozen contract baseline in ``tests/contract/golden``.

生产加固（2026-12）：
- `/health` 真实探活（MySQL + Redis），`/metrics` 暴露 Prometheus 指标；
- 全站 request id + 结构化 JSON 日志（``app/core/observability.py``）；
- 请求体上限、写接口幂等键（``BodySizeLimitMiddleware`` / ``IdempotencyMiddleware``）；
- `/docs` 默认关闭，需要时用 ``ENABLE_DOCS=true`` 打开。
"""
import asyncio
import logging
import re
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from app.core.config import settings
from app.core.exceptions import (
    BusinessException,
    UnauthorizedException,
    register_exception_handlers,
)
from app.core.idempotency import IdempotencyMiddleware
from app.core.observability import (
    BodySizeLimitMiddleware,
    RequestContextMiddleware,
    render_prometheus,
    setup_logging,
)
from app.core.security import extract_bearer, verify_token_async
from app.db.session import engine, verify_connection
from app.db import redis as redis_db
from app.tasks import counter_calibration
from app.api.v1 import (
    resource as resource_router,
    category as category_router,
    banner as banner_router,
    formcard as formcard_router,
    auth as auth_router,
    post as post_router,
    comment as comment_router,
    post_comment as post_comment_router,
    stats as stats_router,
    user as user_router,
    favorite as favorite_router,
    follow as follow_router,
    notification as notification_router,
    admin as admin_router,
    ai_config as ai_config_router,
)

log = logging.getLogger("main")


def _init_sentry() -> None:
    """可选：配了 SENTRY_DSN 才初始化，没装 sentry-sdk 也不会影响启动。"""
    if not settings.sentry_dsn:
        return
    try:
        import sentry_sdk
    except ImportError:
        log.warning("SENTRY_DSN 已配置但 sentry-sdk 未安装，跳过错误上报")
        return
    sentry_sdk.init(
        dsn=settings.sentry_dsn,
        traces_sample_rate=settings.sentry_traces_sample_rate,
        environment="production",
    )
    log.info("sentry initialized")


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    _init_sentry()
    log.info("starting neushare-backend-py on port %s", settings.port)
    await verify_connection()
    await redis_db.init_redis()
    # 每日计数校准：后台睡到设定时点再跑，不阻塞启动，也不影响请求路径。
    # 多 worker 时靠 Redis 分布式锁保证只有一个进程真正执行。
    calib_task = None
    if settings.counter_calibration_enabled:
        calib_task = asyncio.create_task(counter_calibration.daily_loop())
    else:
        log.info("计数校准已关闭（COUNTER_CALIBRATION_ENABLED=false）")
    yield
    if calib_task is not None:
        calib_task.cancel()
        with suppress(asyncio.CancelledError):
            await calib_task
    log.info("neushare-backend-py shutting down")
    await redis_db.close_redis()


app = FastAPI(
    title="NeuShare Backend (Python)",
    lifespan=lifespan,
    docs_url="/docs" if settings.enable_docs else None,
    redoc_url="/redoc" if settings.enable_docs else None,
    openapi_url="/openapi.json" if settings.enable_docs else None,
)

# 注意：Starlette 里「后添加的中间件在最外层」。
# 目标顺序（外 → 内）：CORS → 请求体上限 → 请求上下文/日志 → 幂等。
app.add_middleware(IdempotencyMiddleware)
app.add_middleware(RequestContextMiddleware)
app.add_middleware(BodySizeLimitMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID", "X-Idempotent-Replay", "Retry-After"],
)

register_exception_handlers(app)

app.include_router(resource_router.router)
app.include_router(category_router.router)
app.include_router(banner_router.router)
app.include_router(formcard_router.router)
app.include_router(auth_router.router)
app.include_router(post_router.router)
app.include_router(comment_router.router)
app.include_router(post_comment_router.router)
app.include_router(stats_router.router)
app.include_router(user_router.router)
app.include_router(favorite_router.router)
app.include_router(follow_router.router)
app.include_router(notification_router.router)
app.include_router(admin_router.router)
app.include_router(ai_config_router.router)

# 静态文件：上传目录映射为 /files/**（与 Java WebMvcConfig 一致，供封面图 / 附件访问）
settings.upload_dir.mkdir(parents=True, exist_ok=True)
app.mount("/files", StaticFiles(directory=settings.upload_dir), name="files")


async def _db_ok() -> bool:
    try:
        async with asyncio.timeout(2):
            async with engine.connect() as conn:
                await conn.exec_driver_sql("SELECT 1")
        return True
    except Exception:  # noqa: BLE001
        return False


@app.get("/health")
async def health():
    """真实探活：数据库决定 200/503；Redis 只是降级项，不影响存活判定。"""
    db_ok = await _db_ok()
    redis_ok = await redis_db.ping()
    payload = {
        "status": "ok" if db_ok else "error",
        "service": "neushare-backend-py",
        "db": "ok" if db_ok else "down",
        "redis": "ok" if redis_ok else "degraded",
    }
    return JSONResponse(payload, status_code=200 if db_ok else 503)


@app.get("/health/live", include_in_schema=False)
async def health_live():
    """只证明进程活着（给 k8s liveness / 容器探针用，不查依赖）。"""
    return {"status": "ok"}


@app.get("/metrics", include_in_schema=False)
async def metrics():
    if not settings.metrics_enabled:
        return JSONResponse(status_code=404, content={"code": 404, "message": "接口不存在", "data": None})
    return PlainTextResponse(render_prometheus(), media_type="text/plain; version=0.0.4; charset=utf-8")


# 未匹配的 /api/** —— 必须最后注册，让上面的具体路由先匹配。
# Java 的真实行为（M0 实测）：
#   路径不存在 + 无 token -> HTTP 401 信封（JWT 拦截器先于路由）
#   路径不存在 + 有 token -> HTTP 200 / code=500（404 被全局处理器包成 500）
#   路径存在但方法不对     -> HTTP 200 / code=500（405 在拦截器之前抛出）
_API_METHODS = ["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"]

_KNOWN_PATH_RES = None


def _known_path_matched(path: str) -> bool:
    """Whether any registered route (any method) matches ``path``.

    ``app.routes`` does not expose individual APIRoute objects in this FastAPI
    version (included routers are wrapped), so the OpenAPI path templates —
    ``/api/resource/detail/{id}`` etc. — are compiled once instead.
    """
    global _KNOWN_PATH_RES
    if _KNOWN_PATH_RES is None:
        patterns = []
        for template in app.openapi().get("paths", {}):
            parts = re.split(r"\{[^}]+\}", template)
            patterns.append(re.compile("^" + "[^/]+".join(re.escape(p) for p in parts) + "$"))
        _KNOWN_PATH_RES = patterns
    return any(pattern.match(path) for pattern in _KNOWN_PATH_RES)


@app.api_route("/api/{unknown_path:path}", methods=_API_METHODS, include_in_schema=False)
async def unknown_api(unknown_path: str, request: Request):
    full_path = "/api/" + unknown_path
    if _known_path_matched(full_path):
        # 路径存在但方法不支持：Java 在 JWT 拦截器之前抛 405，被全局处理器包成 500 信封
        raise BusinessException("系统异常，请稍后重试")
    token = extract_bearer(request.headers.get("authorization"))
    if not token or await verify_token_async(token) is None:
        raise UnauthorizedException()
    raise BusinessException("系统异常，请稍后重试")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="0.0.0.0", port=settings.port, reload=False)
