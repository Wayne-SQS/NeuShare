"""Rate limiter keyed by user id, per minute.

Redis first (shared across uvicorn workers / multiple instances), in-memory
fallback when Redis is missing — otherwise ``RATE_LIMIT_PER_MINUTE=10`` silently
becomes "10 per worker", which is the same class of bug as having no limit at all.

The AI endpoints are sync ``def`` functions (they run in the threadpool), so a
sync Redis client is the right tool here: no event-loop concerns.
"""
import logging
import threading
import time
from collections import defaultdict, deque

from app.config import settings

log = logging.getLogger("ratelimit")

# ---- in-memory fallback ----
_buckets: dict[int, deque] = defaultdict(deque)
_buckets_lock = threading.Lock()
_WINDOW = 60.0

# ---- redis ----
_redis = None
_redis_ready = False
_redis_lock = threading.Lock()


def _client():
    """Lazily build + cache a sync Redis client. Returns None if unavailable."""
    global _redis, _redis_ready
    if _redis_ready:
        return _redis
    with _redis_lock:
        if _redis_ready:
            return _redis
        _redis_ready = True
        url = getattr(settings, "redis_url", "") or ""
        if not url:
            log.info("REDIS_URL empty - AI rate limit runs per process")
            return None
        try:
            import redis

            client = redis.Redis.from_url(
                url, decode_responses=True, socket_connect_timeout=1, socket_timeout=1
            )
            client.ping()
            _redis = client
            log.info("AI rate limit sharing state via Redis: %s", url)
        except Exception as e:  # noqa: BLE001
            log.warning("Redis unavailable for AI rate limit, falling back to memory: %s", e)
            _redis = None
        return _redis


def _memory_allowed(user_id: int) -> bool:
    now = time.time()
    with _buckets_lock:
        q = _buckets[user_id]
        while q and q[0] <= now - _WINDOW:
            q.popleft()
        if len(q) >= settings.rate_limit_per_minute:
            return False
        q.append(now)
        return True


def is_allowed(user_id: int) -> bool:
    limit = settings.rate_limit_per_minute
    if limit <= 0:
        return True

    client = _client()
    if client is not None:
        try:
            key = f"ai:rl:{user_id}:{int(time.time()) // 60}"
            n = client.incr(key)
            if n == 1:
                client.expire(key, 65)
            return int(n) <= limit
        except Exception as e:  # noqa: BLE001 - Redis 抖动不能阻断聊天
            log.warning("redis rate limit failed, using memory fallback: %s", e)
    return _memory_allowed(user_id)
