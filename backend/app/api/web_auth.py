"""Web 问数端登录接口（复用管理员账号体系）。

  GET  /api/auth/web/config  —— 登录方式开关（公开）
  POST /api/auth/web/login   —— 用户名 + 口令 → 绑定业务用户 → 写会话 Cookie
  POST /api/auth/web/logout  —— 清会话 Cookie

Web 端只签发 `typ=web`、`aud=web` 的 HttpOnly Cookie JWT，不含 admin_id；
管理端 Bearer 令牌与 Web Cookie 互不授予。`web_user` 角色只能走本入口，
不能登录管理控制台。
"""

from __future__ import annotations

import logging

import config
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.auth_identity import find_admin_by_username, resolve_business_user_id
from app.deps import get_sys_conn
from app.password import hash_password, verify_password
from app.ratelimit import rate_limit
from app.session import encode_token
from app.web_security import clear_web_cookie, require_same_origin, set_web_cookie

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["web-auth"])

_login_rate_limit = rate_limit(10, 60)

# 账号不存在时也走一次等价哈希，避免通过响应时间反推账号是否存在
_DUMMY_HASH = hash_password("__no_such_account__")


class WebLoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=200)


@router.get("/web/config")
def web_config() -> dict:
    """公开配置：只告诉前端登录入口是否开放，不含任何凭据。"""
    return {"login_enabled": True, "mode": "account"}


@router.post("/web/login")
def web_login(
    req: WebLoginRequest,
    request: Request,
    _rate=Depends(_login_rate_limit),
    sys_conn=Depends(get_sys_conn),
):
    require_same_origin(request)
    if not config.SESSION_SECRET:
        raise HTTPException(status_code=503, detail="会话服务未配置，请联系管理员")

    username = req.username.strip()
    row = find_admin_by_username(sys_conn, username)
    stored = (row or {}).get("password_hash") or ""
    password_ok = verify_password(req.password, stored or _DUMMY_HASH)
    if (
        not row
        or not stored
        or not password_ok
        or int(row.get("status") or 0) != 1
    ):
        logger.warning("问数端登录失败：username=%r", username)
        raise HTTPException(status_code=401, detail="用户名或密码不正确")

    user_id = resolve_business_user_id(sys_conn, row)
    if user_id is None:
        logger.warning("问数端登录未绑定业务用户：admin_id=%s", row.get("id"))
        raise HTTPException(
            status_code=403, detail="该账号未开通问数权限，请联系管理员"
        )

    token = encode_token(
        user_id=user_id,
        admin_id=None,
        name=row.get("name") or username,
        secret=config.SESSION_SECRET,
        ttl_seconds=config.WEB_SESSION_TTL_SECONDS,
        token_type="web",
        audience="web",
    )
    response = JSONResponse(
        {"user_id": user_id, "name": row.get("name") or username},
        headers={"Cache-Control": "no-store"},
    )
    set_web_cookie(response, token)
    logger.info("问数端登录成功：user_id=%s", user_id)
    return response


@router.post("/web/logout")
def web_logout(request: Request):
    require_same_origin(request)
    response = JSONResponse({"ok": True}, headers={"Cache-Control": "no-store"})
    clear_web_cookie(response)
    return response
