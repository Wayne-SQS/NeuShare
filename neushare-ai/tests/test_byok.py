"""BYOK（用户自带 Key）取用链路的单测：缓存、降级、指纹。

不发外网、不连主后端：``_fetch`` 被 monkeypatch 掉。
"""
from __future__ import annotations

import asyncio
import os

os.environ.setdefault("JWT_SECRET", "test-only-secret-not-a-real-key-32bytes")

from app.services import byok  # noqa: E402


def _run(coro):
    return asyncio.run(coro)


def test_fingerprint_is_stable_and_short():
    a = byok.fingerprint("sk-abcdef123456")
    assert a == byok.fingerprint("sk-abcdef123456")
    assert len(a) == 8
    assert a != byok.fingerprint("sk-abcdef1234567")
    # 空 Key 的指纹必须是空串，否则缓存键会把「平台 Key」和某个用户混在一起
    assert byok.fingerprint("") == ""


def test_resolve_uses_backend_keys_once(monkeypatch):
    byok.clear_cache()
    calls = []

    async def fake_fetch(authorization):
        calls.append(authorization)
        return byok.UserKeys(deepseek="sk-user", tavily="tvly-user")

    monkeypatch.setattr(byok, "_fetch", fake_fetch)
    first = _run(byok.resolve_user_keys(7, "Bearer t"))
    second = _run(byok.resolve_user_keys(7, "Bearer t"))

    assert first.deepseek == "sk-user" and first.tavily == "tvly-user"
    assert second.deepseek == "sk-user"
    assert len(calls) == 1, "TTL 内不应重复打主后端"


def test_resolve_refetches_after_token_change(monkeypatch):
    byok.clear_cache()
    calls = []

    async def fake_fetch(authorization):
        calls.append(authorization)
        return byok.UserKeys(deepseek="sk-user")

    monkeypatch.setattr(byok, "_fetch", fake_fetch)
    _run(byok.resolve_user_keys(7, "Bearer a"))
    _run(byok.resolve_user_keys(7, "Bearer b"))
    assert len(calls) == 2, "换 token（重新登录）必须重新取"


def test_resolve_degrades_on_backend_failure_and_retries(monkeypatch):
    byok.clear_cache()
    calls = []

    async def boom(authorization):
        calls.append(1)
        raise RuntimeError("backend down")

    monkeypatch.setattr(byok, "_fetch", boom)
    keys = _run(byok.resolve_user_keys(9, "Bearer t"))
    assert keys == byok.UserKeys()
    # 失败不缓存：下一次请求还要重试，不能把用户永久锁在平台 Key
    _run(byok.resolve_user_keys(9, "Bearer t"))
    assert len(calls) == 2


def test_resolve_respects_switch_and_missing_token(monkeypatch):
    byok.clear_cache()
    calls = []

    async def fake_fetch(authorization):
        calls.append(1)
        return byok.UserKeys(deepseek="sk-user")

    monkeypatch.setattr(byok, "_fetch", fake_fetch)
    monkeypatch.setattr(byok.settings, "byok_enabled", False)
    assert _run(byok.resolve_user_keys(1, "Bearer t")) == byok.UserKeys()
    monkeypatch.setattr(byok.settings, "byok_enabled", True)
    assert _run(byok.resolve_user_keys(1, None)) == byok.UserKeys()
    assert calls == [], "关闭开关 / 无 token 时不应发起请求"
