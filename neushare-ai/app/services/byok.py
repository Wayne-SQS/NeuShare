"""BYOK：按用户解析 AI Key（用户自带额度，自身不落库明文）。

链路
----
主后端 ``neushare-backend-py`` 用 AES-256-GCM 把用户 Key 加密存进
``ai_user_api_config``，并提供 ``GET /api/ai/config/internal``（要用户 JWT）
返回该用户的明文 Key。本服务每轮对话前取一次，带短 TTL 缓存。

为什么不在 AI 侧自己解密
------------------------
主密钥 ``AI_KEY_ENCRYPT_SECRET`` 只配置在主后端，AI 服务不持有；跨服务只传一次
明文，且明文只在本进程内存里存活 ``TTL`` 秒，不写日志、不写盘、不进响应。

降级（任何一步失败都不阻断对话）
--------------------------------
* 用户没配 Key → 返回空串，调用方回落到平台 Key（``DEEPSEEK_API_KEY``）；
* 主后端不可用 / 未登录 / 超时 → 同样返回空串，且**不缓存失败结果**，
  下一次请求会重试，不会因为一次抖动把用户锁在平台 Key 上。
"""
from __future__ import annotations

import hashlib
import logging
import time
from dataclasses import dataclass

import httpx

from app.config import settings

log = logging.getLogger("byok")


@dataclass(frozen=True)
class UserKeys:
    """用户自己的 Key；空串表示未配置，由调用方回落平台 Key。"""

    deepseek: str = ""
    tavily: str = ""

    @property
    def deepseek_fingerprint(self) -> str:
        """只用于 agent 缓存键，不可逆、不泄露 Key 本身。"""
        return fingerprint(self.deepseek)


def fingerprint(key: str) -> str:
    """Key 指纹（sha256 前 8 位）：缓存键用，日志里也只允许出现这个。"""
    return hashlib.sha256((key or "").encode("utf-8")).hexdigest()[:8] if key else ""


# token 哈希 -> (过期时间戳, UserKeys)
_CACHE: dict[str, tuple[float, UserKeys]] = {}
_CACHE_MAX = 512


def _cache_key(user_id, authorization: str) -> str:
    # 用 token 哈希而不是 user_id：换 token（重新登录）后立即重新取，不会读到旧缓存
    digest = hashlib.sha256((authorization or "").encode("utf-8")).hexdigest()[:32]
    return f"{user_id}:{digest}"


def clear_cache() -> None:
    """测试 / 改 Key 后主动失效（用户 PUT /api/ai/config 之后由主后端通知或前端触发）。"""
    _CACHE.clear()


async def _fetch(authorization: str) -> UserKeys:
    """向主后端要明文 Key；单独抽出来便于单测 monkeypatch。"""
    url = f"{settings.backend_url}/api/ai/config/internal"
    async with httpx.AsyncClient(timeout=3.0) as client:
        resp = await client.get(url, headers={"Authorization": authorization})
        resp.raise_for_status()
        payload = (resp.json() or {}).get("data") or {}
        return UserKeys(
            deepseek=str(payload.get("deepseekKey") or "").strip(),
            tavily=str(payload.get("tavilyKey") or "").strip(),
        )


async def resolve_user_keys(user_id, authorization: str | None) -> UserKeys:
    """取当前用户的 Key（带缓存）；拿不到就返回空，由调用方回落平台 Key。"""
    if not getattr(settings, "byok_enabled", True) or not authorization:
        return UserKeys()

    key = _cache_key(user_id, authorization)
    now = time.time()
    cached = _CACHE.get(key)
    if cached and cached[0] > now:
        return cached[1]

    try:
        keys = await _fetch(authorization)
    except Exception as e:  # noqa: BLE001 - 主后端抖动不能阻断对话
        log.warning("byok resolve failed, falling back to platform key: %s", type(e).__name__)
        return UserKeys()

    # 只缓存成功结果；同时做个软上限，防止爆量用户把内存顶爆
    if len(_CACHE) >= _CACHE_MAX:
        for k in sorted(_CACHE, key=lambda k: _CACHE[k][0])[: _CACHE_MAX // 4]:
            _CACHE.pop(k, None)
    _CACHE[key] = (now + float(getattr(settings, "byok_ttl_seconds", 60)), keys)
    if keys.deepseek:
        log.info("byok active: user=%s deepseek=%s tavily=%s", user_id,
                 keys.deepseek_fingerprint, "yes" if keys.tavily else "no")
    return keys
