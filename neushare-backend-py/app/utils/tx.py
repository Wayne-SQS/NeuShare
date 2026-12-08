"""事务级重试：把 MySQL 死锁（1213）/锁等待超时（1205）变成对用户透明的重试。

高频点赞/收藏/关注（尤其"点了又取消"的开关风暴）会在
「唯一索引插入/删除」与「计数行 UPDATE」之间产生死锁，MySQL 会随机挑一个事务
回滚（1213）。这类冲突重试一次几乎必然成功，直接抛 500 反而让用户以为操作失败。

用法（只用于会改库的 service 函数，session 必须作为位置参数或 db= 传入）：

    @retry_on_deadlock()
    async def like(db, resource_id, user_id):
        ...
"""
from __future__ import annotations

import asyncio
import functools
import logging
import random

from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

log = logging.getLogger(__name__)

# 1213 = Deadlock found；1205 = Lock wait timeout exceeded
_RETRYABLE_CODES = {1213, 1205}


def mysql_code(exc: BaseException) -> int | None:
    """取出 asyncmy/MySQL 的原始错误码（SQLAlchemy 封装在 exc.orig.args[0]）。"""
    orig = getattr(exc, "orig", None)
    args = getattr(orig, "args", ()) or ()
    if args and isinstance(args[0], int):
        return args[0]
    return None


def is_retryable(exc: BaseException) -> bool:
    return isinstance(exc, OperationalError) and mysql_code(exc) in _RETRYABLE_CODES


def _find_session(args, kwargs) -> AsyncSession | None:
    for value in (*args, *kwargs.values()):
        if isinstance(value, AsyncSession):
            return value
    return None


def retry_on_deadlock(attempts: int = 3):
    def decorator(fn):
        @functools.wraps(fn)
        async def wrapper(*args, **kwargs):
            db = _find_session(args, kwargs)
            for attempt in range(1, attempts + 1):
                try:
                    return await fn(*args, **kwargs)
                except OperationalError as exc:
                    if db is None or not is_retryable(exc) or attempt == attempts:
                        raise
                    # 失败的事务必须整体回滚，再从头执行一次
                    await db.rollback()
                    log.warning("事务死锁，重试 %s/%s（%s）", attempt, attempts, fn.__name__)
                    await asyncio.sleep(0.02 * attempt + random.random() * 0.02)
        return wrapper
    return decorator
