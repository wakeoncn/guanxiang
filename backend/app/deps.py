"""FastAPI 依赖：用户身份、LLM、数据库连接。

身份：
  生产 —— 用户名密码登录签发 JWT，`Authorization: Bearer <token>`；
  开发/测试 —— 未配置 config.SESSION_SECRET 时回退 X-User-Id / X-Admin-Id 头，
              便于本地联调与既有测试。
"""

from __future__ import annotations

import logging

import config
from fastapi import Depends, Header, HTTPException

from app import apikey
from app.datasource.registry import check_hint
from app.datasource.routing import QuerySourceNotConfigured, open_business_conn
from app.db import connect_sys
from app.llm import LLMClient, default_client
from app.session import decode_token

logger = logging.getLogger(__name__)


def get_sys_conn():
    conn = connect_sys()
    try:
        yield conn
    finally:
        conn.close()


def get_llm(sys_conn=Depends(get_sys_conn)) -> LLMClient:
    """启用中的大模型客户端（每个请求现解析一次）。

    不做进程内单例：管理员在「安全与审计 → 大模型」里换了模型，下一次调用
    就要用新的，否则「界面上已经切了」与「实际还在用旧的」会长期分叉。
    解析用的是这条请求现成的系统库连接，多一条带索引的 SELECT 不值得省。
    """
    return default_client(sys_conn)


def get_sales_conn(sys_conn=Depends(get_sys_conn)):
    """业务库连接：**只从数据源注册表解析**（平台查询源 `is_default = 1`）。

    连接信息不再来自 `.env` 里的 `SALES_*`——那是「内置业务库」的老形态，
    管理员在「数据接入」里看不到、也改不了。现在没配查询源、查询源停用、
    密码环境变量缺失，都会得到 503 + 一句能照着做的中文提示。
    """
    try:
        conn = open_business_conn(sys_conn)
    except QuerySourceNotConfigured as e:
        raise HTTPException(status_code=503, detail=e.detail) from e
    except Exception as e:  # noqa: BLE001 —— 连不上是部署问题，不是 500
        logger.info("平台查询源连接失败：%s", type(e).__name__)
        raise HTTPException(
            status_code=503, detail=f"查询数据源连不上：{check_hint(e)}"
        ) from e
    try:
        yield conn
    finally:
        conn.close()


def _bearer(authorization: str | None) -> str | None:
    if authorization and authorization.startswith("Bearer "):
        return authorization[7:].strip()
    return None


def get_current_identity(
    authorization: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_admin_id: str | None = Header(default=None),
) -> dict:
    """解析当前登录身份 {user_id, admin_id, name}。

    生产（config.SESSION_SECRET 已配置）：校验 JWT，无 token 或失效 → 401。
    开发/测试（config.SESSION_SECRET 为空）：回退 X-User-Id / X-Admin-Id 头。
    """
    token = _bearer(authorization)
    if token:
        try:
            identity = decode_token(token, config.SESSION_SECRET)
        except Exception as e:
            raise HTTPException(status_code=401, detail="登录已失效，请重新登录") from e
        if identity.get("typ") == "web":
            # Web 端 Cookie 令牌不能当管理端身份使用（decode 的 aud 校验已拦，这里再显式挡一次）
            raise HTTPException(status_code=401, detail="登录已失效，请重新登录")
        return identity
    if not config.SESSION_SECRET:
        uid = int(x_user_id) if x_user_id else 1
        aid = int(x_admin_id) if x_admin_id else 1
        return {"user_id": uid, "admin_id": aid, "name": ""}
    raise HTTPException(status_code=401, detail="未登录")


def get_user_id(identity: dict = Depends(get_current_identity)) -> int:
    """当前业务用户 id（问数/申请视角）。"""
    uid = identity.get("user_id")
    if uid is None:
        raise HTTPException(status_code=401, detail="缺少业务用户身份")
    return uid


def get_admin_id(identity: dict = Depends(get_current_identity)) -> int:
    """当前管理员 id（审批/上传视角）；无管理员身份 → 403。"""
    aid = identity.get("admin_id")
    if aid is None:
        raise HTTPException(status_code=403, detail="需要管理员权限")
    return aid


def get_analysis_identity(
    x_api_key: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_admin_id: str | None = Header(default=None),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    """分析接口身份（/api/analysis/*）：X-Api-Key 优先，缺失时回退 JWT / 开发头。

    API Key 供 AI 工具（AI 助手等，无法走控制台登录）使用：身份只含绑定
    业务用户，永不携带 admin_id（技能不能以管理员身份绕过域权限）。
    有 X-Api-Key 但无效/已吊销 → 401，不回退 JWT，避免语义混乱。
    开发模式（未配置 SESSION_SECRET）的请求头身份可被伪造，分析接口一律不授予管理员。
    """
    if x_api_key:
        key = apikey.resolve_api_key(sys_conn, x_api_key.strip())
        if key is None:
            # 无效/吊销/绑定用户停用/过期统一 401（不向调用方区分原因）
            raise HTTPException(status_code=401, detail="API 密钥无效、已过期或已停用")
        return {
            "user_id": key["user_id"],
            "name": key.get("name") or "",
            # Key 级域收窄（None=随绑定用户全部域）；调用方据此判 403
            "domain_ids": key.get("domain_ids"),
            # 调用明细归因（sys_audit_log.api_key_id）与用量计数
            "api_key_id": key["id"],
        }
    identity = get_current_identity(authorization, x_user_id, x_admin_id)
    if not _bearer(authorization) and not config.SESSION_SECRET:
        # 开发模式回退头：只取业务用户身份，管理员权限必须走 JWT
        return {**identity, "admin_id": None}
    return identity
