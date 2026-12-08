"""Auth dependencies (FastAPI Depends) replacing the Java JWT interceptors.

Mirrors WebMvcConfig's two-layer model:
  - get_current_user   : token required, else 401 (JwtInterceptor)
  - get_optional_user  : token optional; valid token writes identity, absent/invalid -> None (OptionalJwtInterceptor)
  - get_current_admin  : get_current_user + role == "admin", else 403

Token is decoded exactly once per request; claims returned as {userId, username, role}
(plus jti/iat for revocation bookkeeping). 吊销检查（登出黑名单 / 改密 epoch）在
``security.verify_token_async`` 里完成，Redis 不可用时自动跳过。
"""
from typing import Optional

from fastapi import Depends, Header

from app.core.security import extract_bearer, verify_token_async
from app.core.exceptions import UnauthorizedException, ForbiddenException


async def get_current_user(authorization: Optional[str] = Header(None)) -> dict:
    user = await verify_token_async(extract_bearer(authorization))
    if not user:
        raise UnauthorizedException()
    return user


async def get_optional_user(authorization: Optional[str] = Header(None)) -> Optional[dict]:
    token = extract_bearer(authorization)
    if not token:
        return None
    return await verify_token_async(token)


async def get_current_admin(user: dict = Depends(get_current_user)) -> dict:
    if user.get("role") != "admin":
        raise ForbiddenException()
    return user
