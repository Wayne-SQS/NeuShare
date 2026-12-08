"""Auth routes — login / register / profile / password / logout.

上线加固（2026-12）：
- 登录按「账号 + IP」双维度限流，连续失败到阈值后锁定账号一段时间；
- 注册按 IP 限流，防止脚本批量刷号；
- 新增 ``POST /api/auth/logout``，把当前 token 的 jti 拉黑（Redis）；
- 改密码会让该用户此前签发的所有 token 立即失效（见 auth_service.update_password）。
"""
import logging

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import ratelimit
from app.core.config import settings
from app.core.exceptions import BusinessException, RateLimitedException
from app.core.response import success
from app.core.security import revoke_token
from app.db.session import get_db
from app.middleware.auth import get_current_user
from app.services import auth_service

router = APIRouter(prefix="/api/auth", tags=["auth"])

log = logging.getLogger("auth")
_FAIL_MSG = "用户名或密码错误"


def _client_ip(request: Request) -> str:
    """nginx / 负载均衡后面拿真实 IP；直连时用 socket 地址。"""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "-"


async def _check_login_limits(request: Request, username: str) -> None:
    if not settings.rate_limit_enabled:
        return
    name = str(username or "").strip().lower()
    locked, ttl = await ratelimit.is_locked(f"rl:login:lock:{name}")
    if locked:
        raise RateLimitedException(
            f"账号已锁定，请 {max(ttl // 60, 1)} 分钟后重试", ttl or settings.login_lock_minutes * 60
        )
    ok, retry = await ratelimit.hit(f"rl:login:acct:{name}", settings.login_limit_per_account, 60)
    if not ok:
        raise RateLimitedException("登录过于频繁，请稍后再试", retry)
    ok, retry = await ratelimit.hit(
        f"rl:login:ip:{_client_ip(request)}", settings.login_limit_per_ip, 60
    )
    if not ok:
        raise RateLimitedException("该 IP 登录过于频繁，请稍后再试", retry)


async def _record_login_failure(username: str) -> None:
    if not settings.rate_limit_enabled:
        return
    name = str(username or "").strip().lower()
    window = max(settings.login_lock_minutes, 1) * 60
    key = f"rl:login:fail:{name}"
    await ratelimit.hit(key, 10 ** 9, window)
    if await ratelimit.current_count(key) >= settings.login_fail_threshold:
        await ratelimit.lock(f"rl:login:lock:{name}", window)
        await ratelimit.reset(key)
        # 锁定日志便于运维排查「是不是被撞库了」
        log.warning("account locked after repeated failures: %s", name)


async def _clear_login_failures(username: str) -> None:
    await ratelimit.reset(f"rl:login:fail:{str(username or '').strip().lower()}")


@router.post("/login")
async def login(payload: dict, request: Request, db: AsyncSession = Depends(get_db)):
    # 与 Java @Valid LoginDTO 对齐：空字段报「xxx不能为空」，code=400
    blank = []
    if not str(payload.get("username") or "").strip():
        blank.append("用户名不能为空")
    if not str(payload.get("password") or "").strip():
        blank.append("密码不能为空")
    if blank:
        raise BusinessException(", ".join(blank), 400)

    username = payload.get("username")
    await _check_login_limits(request, username)
    try:
        result = await auth_service.login(db, username, payload.get("password"))
    except BusinessException as exc:
        if exc.message == _FAIL_MSG:
            await _record_login_failure(username)
        raise
    await _clear_login_failures(username)
    return success(result, "登录成功")


@router.post("/register")
async def register(payload: dict, request: Request, db: AsyncSession = Depends(get_db)):
    if settings.rate_limit_enabled:
        ok, retry = await ratelimit.hit(f"rl:register:ip:{_client_ip(request)}", 10, 3600)
        if not ok:
            raise RateLimitedException("注册过于频繁，请稍后再试", retry)
    await auth_service.register(db, payload)
    return success(None, "注册成功")


@router.post("/logout")
async def logout(user: dict = Depends(get_current_user)):
    """吊销当前 token（Redis 黑名单），Redis 不可用时为无害的 no-op。"""
    await revoke_token(user)
    return success(None, "已退出登录")


@router.get("/info")
async def get_user_info(db: AsyncSession = Depends(get_db), user: dict = Depends(get_current_user)):
    vo = await auth_service.get_user_vo(db, user["userId"])
    return success(vo)


@router.put("/info")
async def update_user_info(
    payload: dict,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    await auth_service.update_info(db, user["userId"], payload)
    return success(None, "更新成功")


@router.put("/password")
async def update_password(
    oldPassword: str = Query(...),
    newPassword: str = Query(...),
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    await auth_service.update_password(db, user["userId"], oldPassword, newPassword)
    return success(None, "密码修改成功")
