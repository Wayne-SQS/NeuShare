"""事务重试器的确定性单测：不依赖 MySQL，伪造 1213 死锁验证重试与放弃路径。"""
from __future__ import annotations

import asyncio

import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.utils.tx import is_retryable, mysql_code, retry_on_deadlock


class FakeSession(AsyncSession):
    """只实现 rollback 的 session 桩，用来观察重试前是否回滚。"""

    def __init__(self):
        self.rolled = 0

    async def rollback(self):  # noqa: D401 - 覆盖父类
        self.rolled += 1


def deadlock(code: int = 1213):
    return OperationalError("INSERT ...", {}, Exception(code, "Deadlock found"))


def test_classifies_mysql_deadlock_codes():
    assert mysql_code(deadlock(1213)) == 1213
    assert mysql_code(deadlock(1205)) == 1205
    assert is_retryable(deadlock(1213)) is True
    assert is_retryable(deadlock(1205)) is True
    # 业务错误/非锁冲突不重试
    assert is_retryable(deadlock(1062)) is False
    assert is_retryable(RuntimeError("boom")) is False


def test_retries_once_then_succeeds():
    db = FakeSession()
    calls = {"n": 0}

    @retry_on_deadlock(attempts=3)
    async def op(session):
        calls["n"] += 1
        if calls["n"] < 2:
            raise deadlock()
        return "ok"

    assert asyncio.run(op(db)) == "ok"
    assert calls["n"] == 2
    assert db.rolled == 1  # 重试前必须回滚失败事务


def test_gives_up_after_attempts():
    db = FakeSession()

    @retry_on_deadlock(attempts=2)
    async def always_deadlock(session):
        raise deadlock()

    with pytest.raises(OperationalError):
        asyncio.run(always_deadlock(db))
    assert db.rolled == 1  # 最后一次不再重试，不再回滚


def test_does_not_retry_business_errors():
    db = FakeSession()
    calls = {"n": 0}

    @retry_on_deadlock(attempts=3)
    async def op(session):
        calls["n"] += 1
        raise deadlock(1062)  # 唯一键冲突不归它管

    with pytest.raises(OperationalError):
        asyncio.run(op(db))
    assert calls["n"] == 1 and db.rolled == 0
