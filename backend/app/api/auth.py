"""管理员登录接口（用户名 + 密码）。

  POST /api/auth/login —— 校验用户名密码，签发 JWT
  GET  /api/auth/me    —— 当前登录身份（Bearer JWT 校验）

口令只以 PBKDF2-SHA256 哈希入库（见 app.password）；请求体里的明文口令不落日志、
不落库、不进审计详情。登录失败一律返回同一句「用户名或密码不正确」——不告诉
调用方是账号不存在还是密码错，避免把管理员账号名单送到爆破者手上。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse

from app.auth_identity import find_admin_by_username, resolve_business_user_id
from app.authz import ROLE_WEB_USER
from app.deps import get_current_identity, get_sys_conn
from app.password import hash_password, verify_password
from app.ratelimit import rate_limit
from app.schemas import LoginRequest
from app.session import encode_token

import config

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["auth"])

# 登录：每 IP 每分钟 10 次（比问数接口严，口令尝试是最值得暴力穷举的入口）
_login_rate_limit = rate_limit(10, 60)

# 账号不存在时也走一次等价的哈希计算，让「账号不存在」与「密码错误」耗时相当，
# 避免通过响应时间反推账号是否存在。
_DUMMY_HASH = hash_password("__no_such_account__")


@router.post("/login")
def login(
    req: LoginRequest,
    _rate=Depends(_login_rate_limit),
    sys_conn=Depends(get_sys_conn),
):
    if not config.SESSION_SECRET:
        raise HTTPException(status_code=503, detail="SESSION_SECRET 未配置，无法签发会话")

    row = find_admin_by_username(sys_conn, req.username)
    stored = (row or {}).get("password_hash") or ""
    password_ok = verify_password(req.password, stored or _DUMMY_HASH)
    if not row or not stored:
        password_ok = False

    if not password_ok or int(row.get("status") or 0) != 1:
        logger.warning("登录失败：username=%r（原因不区分账号不存在/密码错/已停用）", req.username)
        raise HTTPException(status_code=401, detail="用户名或密码不正确")

    if row.get("role_type") == ROLE_WEB_USER:
        # 问数用户只能从 /api/auth/web/login 进入，不能登录管理控制台
        raise HTTPException(status_code=403, detail="该账号仅可登录问数端")

    admin_id = int(row["id"])
    user_id = resolve_business_user_id(sys_conn, row)
    token = encode_token(
        user_id=user_id,
        admin_id=admin_id,
        name=row.get("name") or req.username,
        secret=config.SESSION_SECRET,
        ttl_seconds=config.SESSION_TTL_SECONDS,
    )
    logger.info("登录成功：admin_id=%s user_id=%s", admin_id, user_id)
    return JSONResponse(
        {
            "token": token,
            "admin_id": admin_id,
            "user_id": user_id,
            "name": row.get("name") or req.username,
            "role": row.get("role_type"),
            "is_admin": True,
        },
        headers={"Cache-Control": "no-store"},
    )


@router.get("/me")
def me(identity: dict = Depends(get_current_identity)) -> dict:
    return {
        "user_id": identity.get("user_id"),
        "admin_id": identity.get("admin_id"),
        "name": identity.get("name"),
    }
