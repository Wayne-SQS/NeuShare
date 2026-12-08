"""写接口幂等键（Idempotency-Key）。

压测实测：100 个客户端超时中断的写请求**全部落库**——说明「客户端已放弃、服务端
仍在写」是常态。用户点一次上传、网络抖一下、前端重试一次，就会多出一条资源。

用法（前端/客户端只需加一个请求头）::

    POST /api/resource/upload
    Idempotency-Key: 5c1f...        # 同一逻辑操作复用同一个值（建议 UUID，随表单生成）

服务端行为：
- 首次请求：正常执行，并在 Redis 里缓存「状态码 + 响应体」24 小时；
- 重复请求（已完成）：直接回放缓存响应，加 ``X-Idempotent-Replay: true`` 头；
- 重复请求（正在进行）：最多等 6 秒，仍未完成则回 409，提示客户端稍后重试；
- 没带这个头 / Redis 不可用：完全透传，行为和现在一样（降级，不阻断业务）。
"""
import asyncio
import json
import logging

from starlette.datastructures import Headers

from app.core.config import settings
from app.db import redis as redis_db

log = logging.getLogger("idempotency")

_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
_LOCK_TTL = 30
_MAX_BODY = 256 * 1024


async def _cached(key: str):
    raw = await redis_db.raw_get(key)
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return None


async def _replay(send, item: dict) -> None:
    body = item.get("body", "").encode("utf-8")
    headers = [
        (b"content-type", b"application/json; charset=utf-8"),
        (b"content-length", str(len(body)).encode()),
        (b"x-idempotent-replay", b"true"),
    ]
    await send({"type": "http.response.start", "status": int(item.get("status", 200)), "headers": headers})
    await send({"type": "http.response.body", "body": body})


class IdempotencyMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not settings.idempotency_enabled:
            return await self.app(scope, receive, send)
        if scope["method"] not in _METHODS:
            return await self.app(scope, receive, send)

        headers = Headers(scope=scope)
        idem = headers.get("idempotency-key")
        if not idem or len(idem) > 128:
            return await self.app(scope, receive, send)

        cache_key = f"idem:{scope['method']}:{scope['path']}:{idem}"
        cached = await _cached(cache_key)
        if cached is not None:
            return await _replay(send, cached)

        acquired = await redis_db.raw_set_nx(cache_key + ":lock", "1", _LOCK_TTL)
        if acquired is None:
            # Redis 不可用 —— 退化为「不保证幂等」，但绝不阻断请求
            return await self.app(scope, receive, send)
        if not acquired:
            # 有另一个同 key 的请求在跑：短暂等待它的结果
            for _ in range(12):
                await asyncio.sleep(0.5)
                cached = await _cached(cache_key)
                if cached is not None:
                    return await _replay(send, cached)
            body = json.dumps(
                {"code": 409, "message": "同一请求正在处理中，请稍后重试", "data": None},
                ensure_ascii=False,
            ).encode("utf-8")
            await send({
                "type": "http.response.start",
                "status": 409,
                "headers": [
                    (b"content-type", b"application/json; charset=utf-8"),
                    (b"content-length", str(len(body)).encode()),
                ],
            })
            await send({"type": "http.response.body", "body": body})
            return

        chunks: list[bytes] = []
        size = 0
        status_holder = {"status": 500}
        too_big = False

        async def send_wrapper(message):
            nonlocal size, too_big
            if message["type"] == "http.response.start":
                status_holder["status"] = message["status"]
            elif message["type"] == "http.response.body":
                chunk = message.get("body", b"")
                size += len(chunk)
                if size > _MAX_BODY:
                    too_big = True
                if not too_big:
                    chunks.append(chunk)
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            try:
                if not too_big and status_holder["status"] == 200:
                    raw = b"".join(chunks).decode("utf-8", "ignore")
                    # 只缓存业务成功（信封 code=200），不缓存 500/业务失败
                    try:
                        code = json.loads(raw).get("code")
                    except (TypeError, ValueError):
                        code = None
                    if code == 200:
                        await redis_db.raw_set(
                            cache_key,
                            json.dumps({"status": 200, "body": raw}, ensure_ascii=False),
                            settings.idempotency_ttl,
                        )
            finally:
                await redis_db.raw_delete(cache_key + ":lock")
