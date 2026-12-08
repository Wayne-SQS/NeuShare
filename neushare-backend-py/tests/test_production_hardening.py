"""上线加固模块的确定性单测（不需要 MySQL / Redis）。

覆盖：迁移脚本切分、JWT 吊销（黑名单 / 改密 epoch）、限流窗口与锁定、
上传分块上限、幂等中间件的回放行为。
"""
from __future__ import annotations

import asyncio
import json

import pytest

from app.core import ratelimit, security
from app.core.config import settings
from app.core.exceptions import BusinessException
from app.core.idempotency import IdempotencyMiddleware
from app.db import redis as redis_db
from app.services import resource_service


# ---------------- 迁移脚本切分 ----------------


def test_split_statements_handles_delimiter_and_comments():
    from tools.migrate import split_statements

    sql = """
-- 注释行不产生语句
USE neushare;

DELIMITER $$
CREATE PROCEDURE p()
BEGIN
  SELECT 1;
  SELECT 2;
END$$
DELIMITER ;

ALTER TABLE t ADD COLUMN c INT;
"""
    statements = split_statements(sql)
    assert len(statements) == 3
    assert statements[0] == "USE neushare"
    assert "CREATE PROCEDURE" in statements[1] and statements[1].rstrip().endswith("END")
    assert statements[2].startswith("ALTER TABLE")


def test_split_statements_ignores_comment_only_blocks():
    from tools.migrate import split_statements

    assert split_statements("-- 只有注释\n-- 还是注释\n") == []


# ---------------- JWT 吊销 ----------------


@pytest.fixture
def fake_redis(monkeypatch):
    store: dict[str, str] = {}

    async def raw_get(key):
        return store.get(key)

    async def raw_set(key, value, ttl=None):
        store[key] = value
        return True

    async def raw_delete(key):
        store.pop(key, None)
        return True

    async def raw_set_nx(key, value, ttl):
        if key in store:
            return False
        store[key] = value
        return True

    async def raw_ttl(key):
        return 60 if key in store else -1

    monkeypatch.setattr(redis_db, "raw_get", raw_get)
    monkeypatch.setattr(redis_db, "raw_set", raw_set)
    monkeypatch.setattr(redis_db, "raw_delete", raw_delete)
    monkeypatch.setattr(redis_db, "raw_set_nx", raw_set_nx)
    monkeypatch.setattr(redis_db, "raw_ttl", raw_ttl)
    return store


def test_token_carries_jti_and_verifies(fake_redis):
    token = security.create_token(7, "alice", "student")
    user = asyncio.run(security.verify_token_async(token))
    assert user is not None
    assert user["userId"] == 7 and user["role"] == "student"
    assert user["jti"] and user["iat"]


def test_logout_blacklist_rejects_token(fake_redis):
    token = security.create_token(7, "alice")
    user = asyncio.run(security.verify_token_async(token))
    asyncio.run(security.revoke_token(user))
    assert asyncio.run(security.verify_token_async(token)) is None


def test_password_change_epoch_invalidates_old_tokens(fake_redis):
    token = security.create_token(7, "alice")
    assert asyncio.run(security.verify_token_async(token)) is not None
    asyncio.run(security.revoke_all_for_user(7))
    assert asyncio.run(security.verify_token_async(token)) is None
    # 改密之后重新签发的 token 必须仍然可用
    fresh = security.create_token(7, "alice")
    assert asyncio.run(security.verify_token_async(fresh)) is not None


def test_garbage_token_is_rejected():
    assert asyncio.run(security.verify_token_async("not-a-jwt")) is None
    assert security.decode_token("") is None


# ---------------- 限流 ----------------


@pytest.fixture(autouse=True)
def _reset_limiter(monkeypatch):
    """每个用例都从空的限流状态开始（内存实现 + 假 Redis）。"""
    ratelimit._mem.clear()
    ratelimit._locks.clear()

    async def raw_incr(key, ttl):
        return None  # 强制走内存实现

    async def raw_get(key):
        return None

    async def raw_ttl(key):
        return -1

    async def raw_set(key, value, ttl=None):
        return False

    async def raw_delete(key):
        return True

    monkeypatch.setattr(redis_db, "raw_incr", raw_incr)
    monkeypatch.setattr(redis_db, "raw_get", raw_get)
    monkeypatch.setattr(redis_db, "raw_ttl", raw_ttl)
    monkeypatch.setattr(redis_db, "raw_set", raw_set)
    monkeypatch.setattr(redis_db, "raw_delete", raw_delete)
    yield
    ratelimit._mem.clear()
    ratelimit._locks.clear()


def test_rate_limit_allows_up_to_limit_then_blocks():
    async def scenario():
        results = [await ratelimit.hit("k", 2, 60) for _ in range(3)]
        return results

    results = asyncio.run(scenario())
    assert [ok for ok, _ in results] == [True, True, False]
    assert results[-1][1] > 0  # retry_after


def test_lock_blocks_then_releases():
    async def scenario():
        await ratelimit.lock("acct", 60)
        locked, ttl = await ratelimit.is_locked("acct")
        await ratelimit.unlock("acct")
        after, _ = await ratelimit.is_locked("acct")
        return locked, ttl, after

    locked, ttl, after = asyncio.run(scenario())
    assert locked is True and ttl > 0
    assert after is False


def test_reset_clears_counter():
    async def scenario():
        await ratelimit.hit("k", 1, 60)
        assert await ratelimit.current_count("k") == 1
        await ratelimit.reset("k")
        return await ratelimit.current_count("k")

    assert asyncio.run(scenario()) == 0


# ---------------- 上传上限 ----------------


class FakeUpload:
    def __init__(self, filename: str, total: int, chunk: int = 1024 * 1024):
        self.filename = filename
        self._left = total
        self._chunk = chunk

    async def read(self, size: int = -1):
        if self._left <= 0:
            return b""
        n = min(self._chunk, self._left)
        self._left -= n
        return b"x" * n


def test_upload_rejects_oversized_stream(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "max_upload_bytes", 3 * 1024 * 1024, raising=False)
    monkeypatch.setattr(type(settings), "upload_dir", property(lambda self: tmp_path))

    with pytest.raises(BusinessException) as exc:
        asyncio.run(resource_service.save_upload_file(FakeUpload("big.pdf", 5 * 1024 * 1024)))
    assert "过大" in exc.value.message
    # 半截文件必须被清掉，不能留个孤儿
    assert list(tmp_path.iterdir()) == []


def test_upload_saves_within_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(type(settings), "upload_dir", property(lambda self: tmp_path))
    name = asyncio.run(resource_service.save_upload_file(FakeUpload("ok.pdf", 2048, 512)))
    assert name.endswith(".pdf")
    assert (tmp_path / name).stat().st_size == 2048


def test_upload_rejects_bad_extension(tmp_path, monkeypatch):
    monkeypatch.setattr(type(settings), "upload_dir", property(lambda self: tmp_path))
    with pytest.raises(BusinessException) as exc:
        asyncio.run(resource_service.save_upload_file(FakeUpload("evil.exe", 10)))
    assert "不支持的文件类型" in exc.value.message


# ---------------- 幂等中间件 ----------------


class _EchoApp:
    def __init__(self):
        self.calls = 0

    async def __call__(self, scope, receive, send):
        self.calls += 1
        body = json.dumps({"code": 200, "message": "操作成功", "data": None}).encode()
        await send({
            "type": "http.response.start",
            "status": 200,
            "headers": [(b"content-type", b"application/json; charset=utf-8")],
        })
        await send({"type": "http.response.body", "body": body})


def _scope(method="POST", key="abc", path="/api/resource/create"):
    return {
        "type": "http",
        "method": method,
        "path": path,
        "query_string": b"",
        "headers": [(b"idempotency-key", key.encode())],
    }


async def _call(app, scope):
    messages = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        messages.append(message)

    await app(scope, receive, send)
    status = next(m["status"] for m in messages if m["type"] == "http.response.start")
    headers = dict(
        (k.decode().lower(), v.decode())
        for m in messages if m["type"] == "http.response.start"
        for k, v in m["headers"]
    )
    body = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
    return status, headers, body


def test_idempotency_replays_instead_of_reexecuting(fake_redis):
    inner = _EchoApp()
    app = IdempotencyMiddleware(inner)

    status1, headers1, body1 = asyncio.run(_call(app, _scope()))
    status2, headers2, body2 = asyncio.run(_call(app, _scope()))

    assert inner.calls == 1, "重复请求不应再次执行下游应用"
    assert status1 == status2 == 200
    assert body1 == body2
    assert headers1.get("x-idempotent-replay") is None
    assert headers2.get("x-idempotent-replay") == "true"


def test_idempotency_ignores_get_requests(fake_redis):
    inner = _EchoApp()
    app = IdempotencyMiddleware(inner)
    asyncio.run(_call(app, _scope(method="GET")))
    asyncio.run(_call(app, _scope(method="GET")))
    assert inner.calls == 2
