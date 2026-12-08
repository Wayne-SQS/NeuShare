"""JWT issuing/parsing (decode once) and password hashing.

JWT contract (identical to Java JwtUtil + neushare-ai):
  - sub = str(userId)
  - claims: username, role, jti, iat, exp
  - signed with the shared JWT_SECRET (HS256 here; neushare-ai accepts HS256/384/512)
  - verify accepts HS256/HS384/HS512 so tokens issued by Java (HS384 for a 56B key) validate

Passwords use standard bcrypt, compatible with Spring's BCryptPasswordEncoder hashes in the DB.

吊销（revocation）
------------------
24 小时长效 token 无法撤回 = 改密码、封号、登出都不生效。这里用两个 Redis 键解决，
且不增加任何数据库查询：

  - ``jwt:bl:<jti>``   登出黑名单，TTL 到 token 自然过期为止；
  - ``jwt:epoch:<uid>`` 改密码 / 强制下线的时间戳，token 的 ``iat`` 早于它就作废。

Redis 不可用时这两项自动失效（保持「能登录」优先于「能撤回」），启动日志有提示。
"""
import asyncio
import logging
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

import bcrypt
import jwt

from app.core.config import settings
from app.db import redis as redis_db

log = logging.getLogger("security")

_ALGS = ["HS256", "HS384", "HS512"]
# token 剩余寿命不足这个秒数时就不再写黑名单（省一个没人会读的键）
_MIN_BLACKLIST_TTL = 30


def create_token(user_id: int, username: str, role: str = "user") -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "username": username,
        "role": role,
        "jti": uuid.uuid4().hex,
        # iat 用浮点秒：吊销 epoch 也是浮点，才能精确区分「改密前后同一秒内签发」的 token
        "iat": now.timestamp(),
        "exp": int((now + timedelta(milliseconds=settings.jwt_expiration)).timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def _decode_payload(token: str) -> Optional[dict]:
    try:
        return jwt.decode(token, settings.jwt_secret, algorithms=_ALGS)
    except Exception:  # noqa: BLE001 - 任何解析失败都等价于「未登录」
        return None


def _to_user(payload: dict) -> dict:
    user = {
        "userId": int(payload["sub"]),
        "username": payload.get("username", ""),
        "role": payload.get("role", "user"),
    }
    if payload.get("jti"):
        user["jti"] = payload["jti"]
    if payload.get("iat") is not None:
        user["iat"] = float(payload["iat"])
    return user


def decode_token(token: str) -> Optional[dict]:
    """同步版本：只验签，不查吊销状态（用于不关心吊销的场景）。"""
    payload = _decode_payload(token)
    return _to_user(payload) if payload else None


async def _is_revoked(payload: dict) -> bool:
    jti = payload.get("jti")
    if jti and await redis_db.raw_get(f"jwt:bl:{jti}"):
        return True
    uid = payload.get("sub")
    iat = payload.get("iat")
    if uid and iat is not None:
        epoch = await redis_db.raw_get(f"jwt:epoch:{uid}")
        if epoch:
            try:
                if float(iat) < float(epoch):
                    return True
            except (TypeError, ValueError):
                pass
    return False


async def verify_token_async(token: Optional[str]) -> Optional[dict]:
    """验签 + 吊销检查。所有鉴权依赖（Depends）都走这个。"""
    if not token:
        return None
    payload = _decode_payload(token)
    if payload is None:
        return None
    if await _is_revoked(payload):
        return None
    return _to_user(payload)


async def revoke_token(user: dict) -> None:
    """登出：把这个 jti 拉黑到它自己过期为止。"""
    jti = user.get("jti")
    if not jti:
        return
    ttl = settings.jwt_expiration // 1000
    if ttl > _MIN_BLACKLIST_TTL:
        await redis_db.raw_set(f"jwt:bl:{jti}", "1", ttl)


async def revoke_all_for_user(user_id: int) -> None:
    """改密码 / 强制下线：让该用户此前签发的所有 token 立刻失效。"""
    ttl = settings.jwt_expiration // 1000 + 60
    await redis_db.raw_set(f"jwt:epoch:{user_id}", str(time.time()), ttl)


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=10)).decode("utf-8")


def verify_password(password: str, hashed: str) -> bool:
    if not hashed:
        return False
    try:
        return bcrypt.checkpw(password.encode("utf-8"), hashed.encode("utf-8"))
    except Exception:  # noqa: BLE001 - 库里的坏哈希不该变成 500
        return False


async def hash_password_async(password: str) -> str:
    """bcrypt 是 CPU 密集的同步调用，必须挪到线程池执行。

    直接在协程里调用会阻塞整个事件循环：实测 400 个并发错密码登录能把
    所有接口的 p50 拖到 4 秒（一条免费的 DoS 路径）。
    """
    return await asyncio.to_thread(hash_password, password)


async def verify_password_async(password: str, hashed: str) -> bool:
    return await asyncio.to_thread(verify_password, password, hashed)


def extract_bearer(authorization: Optional[str]) -> Optional[str]:
    if not authorization or not authorization.startswith("Bearer "):
        return None
    return authorization[7:]
