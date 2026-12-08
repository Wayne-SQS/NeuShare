"""可观测性：请求 ID、结构化日志、Prometheus 指标。

上线前这里必须有东西，否则线上出问题只能 ``docker logs`` 瞎翻：
- 每个请求分配 / 透传 ``X-Request-ID``，并写进该请求的所有日志行；
- 每个请求一行 JSON 日志（method / path / status / 耗时 / 客户端 IP）；
- ``/metrics`` 暴露 Prometheus 文本格式的计数与耗时直方图（手写，不引第三方依赖）。

中间件用纯 ASGI 实现而不是 ``BaseHTTPMiddleware`` —— 后者会破坏流式响应
（下载接口返回 FileResponse，走 BaseHTTPMiddleware 容易挂起或丢 body）。
"""
import json
import logging
import time
import uuid
from contextvars import ContextVar

from starlette.datastructures import Headers, MutableHeaders

from app.core.config import settings

request_id_ctx: ContextVar[str] = ContextVar("request_id", default="-")

# 直方图桶（秒）——覆盖本项目实测的 p50~p99 区间
_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)

_counter: dict[tuple[str, str, int], int] = {}
_hist: dict[tuple[str, str], list] = {}  # [count, sum, [bucket counts...]]
_started_at = time.time()


def _label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def record(method: str, path: str, status: int, duration: float) -> None:
    _counter[(method, path, status)] = _counter.get((method, path, status), 0) + 1
    key = (method, path)
    slot = _hist.get(key)
    if slot is None:
        slot = [0, 0.0, [0] * len(_BUCKETS)]
        _hist[key] = slot
    slot[0] += 1
    slot[1] += duration
    for i, bound in enumerate(_BUCKETS):
        if duration <= bound:
            slot[2][i] += 1


def render_prometheus() -> str:
    lines = [
        "# HELP http_requests_total Total HTTP requests.",
        "# TYPE http_requests_total counter",
    ]
    for (method, path, status), n in sorted(_counter.items()):
        lines.append(
            f'http_requests_total{{method="{_label(method)}",path="{_label(path)}",status="{status}"}} {n}'
        )

    lines += [
        "# HELP http_request_duration_seconds HTTP request latency.",
        "# TYPE http_request_duration_seconds histogram",
    ]
    for (method, path), (count, total, buckets) in sorted(_hist.items()):
        cumulative = 0
        for bound, n in zip(_BUCKETS, buckets):
            cumulative += n
            lines.append(
                "http_request_duration_seconds_bucket"
                f'{{method="{_label(method)}",path="{_label(path)}",le="{bound}"}} {cumulative}'
            )
        lines.append(
            "http_request_duration_seconds_bucket"
            f'{{method="{_label(method)}",path="{_label(path)}",le="+Inf"}} {count}'
        )
        lines.append(
            "http_request_duration_seconds_sum"
            f'{{method="{_label(method)}",path="{_label(path)}"}} {total:.6f}'
        )
        lines.append(
            "http_request_duration_seconds_count"
            f'{{method="{_label(method)}",path="{_label(path)}"}} {count}'
        )

    lines += [
        "# HELP app_start_time_seconds Unix time the process started.",
        "# TYPE app_start_time_seconds gauge",
        f"app_start_time_seconds {_started_at:.0f}",
        "# HELP app_info Build/service info.",
        "# TYPE app_info gauge",
        'app_info{service="neushare-backend-py"} 1',
    ]
    return "\n".join(lines) + "\n"


class JsonFormatter(logging.Formatter):
    """One JSON object per line — friendly to Loki / 云厂商日志服务。"""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(record.created)),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "request_id": request_id_ctx.get(),
        }
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


class TextFormatter(logging.Formatter):
    """人类可读格式，但仍带上 request_id（从 contextvar 注入，不依赖 record 属性）。"""

    def format(self, record: logging.LogRecord) -> str:
        record.request_id = request_id_ctx.get()
        return super().format(record)


def setup_logging() -> None:
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    if root.handlers:
        handler = root.handlers[0]
    else:
        handler = logging.StreamHandler()
        root.addHandler(handler)
    handler.setFormatter(
        JsonFormatter() if settings.log_json
        else TextFormatter("%(asctime)s %(levelname)s %(name)s [%(request_id)s]: %(message)s")
    )


def _client_ip(scope) -> str:
    headers = Headers(scope=scope)
    forwarded = headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    client = scope.get("client")
    return client[0] if client else "-"


class RequestContextMiddleware:
    """Assign a request id, add security headers, emit one JSON log line, record metrics."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        headers = Headers(scope=scope)
        rid = headers.get("x-request-id") or uuid.uuid4().hex[:16]
        token = request_id_ctx.set(rid)
        start = time.perf_counter()
        status_holder = {"status": 500}

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                status_holder["status"] = message["status"]
                out = MutableHeaders(scope=message)
                out["X-Request-ID"] = rid
                out.setdefault("X-Content-Type-Options", "nosniff")
                out.setdefault("X-Frame-Options", "SAMEORIGIN")
                out.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            duration = time.perf_counter() - start
            route = scope.get("route")
            path = getattr(route, "path", None) or scope.get("path", "?")
            record(scope["method"], path, status_holder["status"], duration)
            logging.getLogger("access").info(
                "%s %s %s %.1fms ip=%s",
                scope["method"], path, status_holder["status"], duration * 1000, _client_ip(scope),
            )
            request_id_ctx.reset(token)


class BodySizeLimitMiddleware:
    """Reject oversized request bodies before they are read into memory.

    Content-Length is checked up-front; chunked bodies without a length header are
    additionally capped on the upload path (see ``resource_service.save_upload_file``).
    """

    def __init__(self, app):
        self.app = app
        self.limit = settings.max_upload_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            raw = Headers(scope=scope).get("content-length")
            if raw and raw.isdigit() and int(raw) > self.limit:
                body = json.dumps(
                    {"code": 413, "message": f"请求体过大（上限 {self.limit // (1024 * 1024)} MB）", "data": None},
                    ensure_ascii=False,
                ).encode("utf-8")
                await send({
                    "type": "http.response.start",
                    "status": 413,
                    "headers": [
                        (b"content-type", b"application/json; charset=utf-8"),
                        (b"content-length", str(len(body)).encode()),
                    ],
                })
                await send({"type": "http.response.body", "body": body})
                return
        await self.app(scope, receive, send)
