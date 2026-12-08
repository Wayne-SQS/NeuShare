"""固定窗口限流 + 失败锁定，优先 Redis，无 Redis 时退化为进程内计数。

为什么需要
----------
压测实测：400 次错误密码登录全部放行、失败 0 秒封禁，单账号爆破的成本只有
网络延迟。上线前必须给登录（以及其他敏感写接口）加一道闸。

两种后端
--------
- Redis 可用：``INCR + EXPIRE``，多个 uvicorn worker / 多实例共享同一份计数。
- Redis 不可用：进程内固定窗口字典。单进程有效，多 worker 时各算各的 —— 属于
  「降级但仍可用」，启动日志会打一条 warning 提醒。

窗口是固定的（不是滑动），实现简单、内存恒定，对爆破防护足够。
"""
import asyncio
import logging
import time

from app.db import redis as redis_db

log = logging.getLogger("ratelimit")

_warned = False

# 计数器：key -> (窗口序号, 计数)
_mem: dict[str, tuple[int, int]] = {}
# 锁定：key -> 到期时间戳（与计数器分开存，避免两种语义混用）
_locks: dict[str, float] = {}
_mem_lock = asyncio.Lock()
_PRUNE_EVERY = 512


def _degraded_warn() -> None:
    global _warned
    if not _warned:
        _warned = True
        log.warning("Redis 不可用，限流退化为单进程计数（多 worker 下不共享）")


def _prune(now_bucket: int) -> None:
    """Drop buckets from an older window so the dict cannot grow forever."""
    if len(_mem) < _PRUNE_EVERY:
        return
    stale = [k for k, (bucket, _) in _mem.items() if bucket < now_bucket]
    for k in stale:
        _mem.pop(k, None)
    now = time.time()
    for k in [k for k, until in _locks.items() if until <= now]:
        _locks.pop(k, None)


async def _mem_incr(key: str, window: int) -> int:
    async with _mem_lock:
        bucket = int(time.time()) // window
        cur = _mem.get(key)
        if cur is None or cur[0] != bucket:
            _mem[key] = (bucket, 1)
            _prune(bucket)
            return 1
        count = cur[1] + 1
        _mem[key] = (bucket, count)
        return count


async def reset(key: str) -> None:
    """Clear a counter / lock (e.g. after a successful login)."""
    async with _mem_lock:
        _mem.pop(key, None)
        _locks.pop(key, None)
    await redis_db.raw_delete(key)


async def hit(key: str, limit: int, window: int) -> tuple[bool, int]:
    """Count one hit and report whether it is still inside ``limit``.

    Returns ``(allowed, retry_after_seconds)``; ``retry_after`` is 0 when allowed.
    """
    if limit <= 0:
        return True, 0

    n = await redis_db.raw_incr(key, window)
    if n is None:
        _degraded_warn()
        n = await _mem_incr(key, window)

    if n <= limit:
        return True, 0

    ttl = await redis_db.raw_ttl(key)
    if ttl <= 0:
        ttl = window
    return False, ttl


async def is_locked(key: str) -> tuple[bool, int]:
    """Whether ``key`` was locked (by :func:`lock`). Returns (locked, ttl)."""
    raw = await redis_db.raw_get(key)
    if raw is not None:
        ttl = await redis_db.raw_ttl(key)
        return True, ttl if ttl > 0 else 0
    async with _mem_lock:
        until = _locks.get(key)
    if until is None:
        return False, 0
    left = int(until - time.time())
    return (left > 0), max(left, 0)


async def lock(key: str, seconds: int) -> None:
    ok = await redis_db.raw_set(key, "1", seconds)
    if not ok:
        _degraded_warn()
        async with _mem_lock:
            _locks[key] = time.time() + seconds


async def unlock(key: str) -> None:
    await reset(key)


async def current_count(key: str) -> int:
    raw = await redis_db.raw_get(key)
    if raw is not None:
        try:
            return int(raw)
        except (TypeError, ValueError):
            return 0
    async with _mem_lock:
        cur = _mem.get(key)
    return cur[1] if cur else 0
