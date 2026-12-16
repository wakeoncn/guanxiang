"""分析接口 API Key 管理（管理员）。

  GET    /api/admin/api-keys        —— 密钥列表（不含哈希/明文）
  POST   /api/admin/api-keys        —— 签发密钥（明文仅本次响应返回）
  DELETE /api/admin/api-keys/{id}   —— 吊销（即时生效）

端点保持薄：业务在 app.apikey。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response

import config

from app.admin.audit import (
    ACTION_APIKEY_ISSUE,
    ACTION_APIKEY_REVOKE,
    record_admin_op,
)
from app.apikey import (
    ApiKeyNotFoundError,
    ApiKeyUserInvalidError,
    create_api_key,
    list_api_keys,
    revoke_api_key,
)
from app.authz import load_admin_role
from app.deps import get_admin_id, get_sys_conn
from app.domain.service import (
    NotDomainAdminError,
    load_user_domains,
    require_domain_admin,
)
from app.errors import error_response
from app.schemas import ApiKeyCreateRequest

router = APIRouter(prefix="/api/admin/api-keys", tags=["api-key"])


def _require_secure_auth() -> None:
    """长期密钥的签发/吊销必须走 JWT。

    开发模式（未配置 SESSION_SECRET）的请求头身份可被伪造，若允许签发，
    匿名访问者即可获得长期凭据，故直接禁用该管理接口。
    """
    if not config.SESSION_SECRET:
        raise HTTPException(
            status_code=503,
            detail="未配置 SESSION_SECRET，密钥管理接口已禁用（请配置后使用管理员登录）",
        )


@router.get("")
def admin_list_api_keys(
    admin_id: int = Depends(get_admin_id),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    _require_secure_auth()
    require_domain_admin(sys_conn, admin_id)
    return {"items": list_api_keys(sys_conn)}


@router.post("")
def admin_create_api_key(
    req: ApiKeyCreateRequest,
    response: Response,
    admin_id: int = Depends(get_admin_id),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    """签发密钥；api_key 明文字段仅本次响应返回，之后不可再取。"""
    _require_secure_auth()
    require_domain_admin(sys_conn, admin_id)
    response.headers["Cache-Control"] = "no-store"  # 明文密钥不进任何缓存
    domain_ids = req.domain_ids
    if domain_ids:
        _require_within_user_domains(sys_conn, req.user_id, domain_ids)
    result = create_api_key(
        sys_conn,
        user_id=req.user_id,
        name=req.name,
        expires_at=req.expires_at,
        domain_ids=domain_ids,
    )
    record_admin_op(
        sys_conn,
        admin_id=admin_id, admin_role=load_admin_role(sys_conn, admin_id),
        action=ACTION_APIKEY_ISSUE, target=f"api_key:{result['id']}",
        detail={
            "user_id": req.user_id,
            "name": req.name,
            "expires_at": result.get("expires_at"),
            "domain_ids": result.get("domain_ids"),
        },
    )
    return result


@router.delete("/{key_id}")
def admin_revoke_api_key(
    key_id: int,
    admin_id: int = Depends(get_admin_id),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    _require_secure_auth()
    require_domain_admin(sys_conn, admin_id)
    result = revoke_api_key(sys_conn, key_id)
    record_admin_op(
        sys_conn,
        admin_id=admin_id, admin_role=load_admin_role(sys_conn, admin_id),
        action=ACTION_APIKEY_REVOKE, target=f"api_key:{key_id}",
    )
    return result


def _require_within_user_domains(sys_conn, user_id: int, domain_ids: list[int]) -> None:
    """Key 级域收窄只能「只减不增」：限定的域必须都在绑定用户已有域内。"""
    owned = {d.get("id") for d in load_user_domains(sys_conn, user_id)}
    extra = sorted(set(domain_ids) - owned)
    if extra:
        raise HTTPException(
            status_code=422,
            detail="限定的数据域超出该用户已有权限：" + "、".join(str(i) for i in extra),
        )


def register_error_handlers(app) -> None:
    mapping = {
        ApiKeyNotFoundError: 404,
        ApiKeyUserInvalidError: 422,
        NotDomainAdminError: 403,
    }
    for exc_type, status in mapping.items():

        @app.exception_handler(exc_type)
        async def _handler(request, exc, status=status):  # noqa: ANN001, B023
            return error_response(request, status, str(exc))
