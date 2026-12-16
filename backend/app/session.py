"""登录会话令牌（JWT，HS256）。

生产依赖 config.SESSION_SECRET（环境变量）；测试可显式传入 secret。
payload：user_id（可空，纯管理员）/ admin_id（可空，业务用户）/ name / iat / exp。

令牌分两类，共用一把签名密钥，但**互不通用**：
  - 管理端 `typ="admin"`（默认）：可带 admin_id，无 aud；
  - Web 端 `typ="web", aud="web"`：只有业务 user_id，绝不带 admin_id。
Web 端校验必须传 `audience="web"`；管理端解码不传受众，因此 Web 令牌
会因 `aud` 校验失败而被拒（PyJWT：有 aud 但未声明期望受众 → InvalidAudienceError）。
"""

from __future__ import annotations

import time

import jwt


def encode_token(
    *,
    user_id: int | None,
    admin_id: int | None,
    name: str,
    secret: str,
    ttl_seconds: int,
    token_type: str = "admin",
    audience: str | None = None,
) -> str:
    if len(secret.encode("utf-8")) < 32:
        raise ValueError("会话签名密钥长度不足 32 字节，请用 secrets.token_hex(32) 生成")
    now = int(time.time())
    payload = {
        "user_id": user_id,
        "name": name or "",
        "iat": now,
        "exp": now + ttl_seconds,
        "typ": token_type,
    }
    # Web 令牌不携带 admin_id：即使载荷被读懂，也没有可冒用的管理员身份。
    if token_type != "web":
        payload["admin_id"] = admin_id
    if audience:
        payload["aud"] = audience
    return jwt.encode(payload, secret, algorithm="HS256")


def decode_token(token: str, secret: str, *, audience: str | None = None) -> dict:
    if audience is None:
        return jwt.decode(token, secret, algorithms=["HS256"])
    return jwt.decode(token, secret, algorithms=["HS256"], audience=audience)
