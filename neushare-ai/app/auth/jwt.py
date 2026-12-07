"""JWT 校验 —— 与主后端 neushare-backend-py 共用同一个 JWT_SECRET。

令牌由主后端签发（app/core/security.py: HS256），payload 固定为
  sub = str(userId), claims: username / role
本服务只做校验、不签发，所以只需要放行算法并校验签名。
"""
from typing import Optional
import jwt
from app.config import settings


def verify_token(token: str) -> dict:
    # 历史遗留：早期 Java 后端按密钥长度自动选 HS256/384/512，56 字节的 secret 签的是 HS384。
    # 校验端放行全部 HS* 算法，只要签名密钥一致就能过，避免算法写死导致存量 token 全部 401。
    payload = jwt.decode(token, settings.jwt_secret, algorithms=["HS256", "HS384", "HS512"])
    return {
        "userId": int(payload["sub"]),
        "username": payload.get("username", ""),
        "role": payload.get("role", "user"),
    }


def extract_user(authorization: Optional[str]) -> Optional[dict]:
    if not authorization or not authorization.startswith("Bearer "):
        return None
    token = authorization[7:]
    try:
        return verify_token(token)
    except Exception:
        return None
