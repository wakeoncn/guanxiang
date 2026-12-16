"""Web 端会话安全：HttpOnly Cookie 与同源校验。

与管理端严格分开：
  - 身份**只**来自 Cookie `guanxiang_web_session`（`typ=web`、`aud=web`），
    不读 Authorization、不读 X-User-Id 开发头；
  - 管理端令牌在这里校验失败，反之 Web 令牌在管理端也会被拒。

Cookie 一律 HttpOnly + SameSite=Lax；POST 类接口再做一次同源校验。
"""

from __future__ import annotations

import logging
import urllib.parse

import config
from fastapi import Depends, HTTPException, Request, Response

from app.deps import get_sys_conn
from app.session import decode_token

logger = logging.getLogger(__name__)

WEB_COOKIE_NAME = "guanxiang_web_session"

# 本地开发允许的来源（Vite 5175，含 localhost / 127.0.0.1 两种写法）
DEV_ORIGINS = {"http://127.0.0.1:5175", "http://localhost:5175"}


def set_web_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=WEB_COOKIE_NAME,
        value=token,
        max_age=config.WEB_SESSION_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=config.COOKIE_SECURE,
        path="/",
    )


def clear_web_cookie(response: Response) -> None:
    response.set_cookie(
        key=WEB_COOKIE_NAME,
        value="",
        max_age=0,
        httponly=True,
        samesite="lax",
        secure=config.COOKIE_SECURE,
        path="/",
    )


def _origin(value: str | None) -> str | None:
    if not value:
        return None
    parts = urllib.parse.urlsplit(value)
    if not parts.scheme or not parts.netloc:
        return None
    return f"{parts.scheme}://{parts.netloc}".lower()


def require_same_origin(request: Request) -> None:
    """POST/PUT/PATCH/DELETE 必须来自允许的来源（Origin 优先，缺省回退 Referer）。"""
    if request.method.upper() not in {"POST", "PUT", "PATCH", "DELETE"}:
        return
    allowed = {_origin(config.WEB_BASE_URL), *DEV_ORIGINS} - {None}
    actual = _origin(request.headers.get("origin") or request.headers.get("referer"))
    if actual is None or actual not in allowed:
        logger.warning(
            "拒绝跨源请求：%s %s（origin=%r）",
            request.method, request.url.path, request.headers.get("origin"),
        )
        raise HTTPException(status_code=403, detail="请求来源校验失败，请刷新页面重试")


def get_web_identity(
    request: Request,
    sys_conn=Depends(get_sys_conn),
) -> dict:
    """从 Cookie 解析 Web 身份 {user_id, name}；**不读** Bearer / 开发头。"""
    if not config.SESSION_SECRET:
        raise HTTPException(status_code=503, detail="会话服务未配置，请联系管理员")
    token = request.cookies.get(WEB_COOKIE_NAME)
    if not token:
        raise HTTPException(status_code=401, detail="未登录")
    try:
        payload = decode_token(token, config.SESSION_SECRET, audience="web")
    except Exception as e:  # noqa: BLE001 —— 过期/伪造/受众不符统一 401
        raise HTTPException(status_code=401, detail="登录已失效，请重新登录") from e
    if payload.get("typ") != "web" or not payload.get("user_id"):
        raise HTTPException(status_code=401, detail="登录已失效，请重新登录")

    with sys_conn.cursor() as cur:
        cur.execute(
            "SELECT id, name, status FROM sys_user WHERE id = %s AND status = 1",
            (int(payload["user_id"]),),
        )
        row = cur.fetchone()
    if not row or int(row.get("status") or 0) != 1:
        raise HTTPException(status_code=401, detail="登录已失效，请重新登录")
    return {"user_id": int(row["id"]), "name": row.get("name") or payload.get("name") or ""}
