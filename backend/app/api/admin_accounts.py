"""管理端管理员账号接口（G2-8c，仅系统管理员）。

  GET  /api/admin/accounts               —— 列表（含停用）+ 角色下拉规格
  POST /api/admin/accounts               —— 新建（可同时给登录名 + 口令）
  PUT  /api/admin/accounts/{admin_id}    —— 改姓名 / 角色 / 范围 / 手机号 / 登录名 / 口令
  POST /api/admin/accounts/{admin_id}/status —— 启用 / 停用

端点保持薄：业务在 app.admin.accounts。写操作一律 record_admin_op（约束 7）。
手机号只在写入方向出现（新建/改号），读出方向一律打码。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.admin.accounts import (
    MAX_LIST,
    AdminAccountNotFoundError,
    DuplicateAdminPhoneError,
    DuplicateAdminUsernameError,
    InvalidAdminPhoneError,
    InvalidAdminRoleError,
    InvalidAdminUsernameError,
    LastSystemAdminError,
    create_account,
    list_accounts,
    set_account_status,
    update_account,
)
from app.admin.audit import (
    ACTION_ACCOUNT_CREATE,
    ACTION_ACCOUNT_STATUS,
    ACTION_ACCOUNT_UPDATE,
    record_admin_op,
)
from app.admin.nav import role_specs
from app.authz import ROLE_SYSTEM_ADMIN, require_roles
from app.deps import get_sys_conn

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin", tags=["admin-accounts"])

# 账号管理只给系统管理员：能改「谁是管理员」的人，实际上拥有全部权限
_account_roles = require_roles(ROLE_SYSTEM_ADMIN)


class AccountCreateRequest(BaseModel):
    """新建管理员。`username` + `password` 给了才能登录；只给一个是入参错误。"""

    name: str = Field(..., min_length=1, max_length=100)
    role_type: str = Field(..., max_length=32)
    phone: str | None = Field(default=None, max_length=32, description="可选，仅用于关联业务用户")
    scope: str | None = Field(default=None, max_length=500)
    username: str | None = Field(default=None, max_length=64, description="登录名")
    # 口令只在这里出现一次：签名后立刻变成哈希，不进任何响应与日志
    password: str | None = Field(default=None, max_length=200, description="初始口令")


class AccountUpdateRequest(BaseModel):
    """只改提供的字段。

    `scope` 传空串即清空（系统管理员的范围本就该为空）；不传则保持原样。
    """

    name: str | None = Field(default=None, max_length=100)
    role_type: str | None = Field(default=None, max_length=32)
    scope: str | None = Field(default=None, max_length=500)
    phone: str | None = Field(default=None, max_length=32)
    username: str | None = Field(default=None, max_length=64)
    password: str | None = Field(default=None, max_length=200, description="重置口令")


class AccountStatusRequest(BaseModel):
    """管理员启停：0 停用 / 1 启用。"""

    status: int = Field(..., ge=0, le=1, description="0 停用 / 1 启用")


def _fail(exc: Exception) -> HTTPException:
    """业务异常 → HTTP：唯一键冲突是 409，其余是入参问题（422）。"""
    status = 409 if isinstance(exc, (DuplicateAdminPhoneError, DuplicateAdminUsernameError)) else 422
    return HTTPException(status_code=status, detail=str(exc))


@router.get("/accounts")
def get_accounts(
    limit: int = Query(default=MAX_LIST, ge=1, le=MAX_LIST),
    _admin: dict = Depends(_account_roles),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    """管理员列表 + 角色规格（下拉选项由服务端给，前端不另抄一套）。"""
    body = list_accounts(sys_conn, limit=limit)
    body["roles"] = role_specs()
    return body


@router.post("/accounts")
def post_account(
    req: AccountCreateRequest,
    admin: dict = Depends(_account_roles),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    try:
        result = create_account(
            sys_conn,
            phone=req.phone,
            name=req.name,
            role_type=req.role_type,
            scope=req.scope,
            username=req.username,
            password=req.password,
        )
    except (
        DuplicateAdminPhoneError,
        DuplicateAdminUsernameError,
        InvalidAdminRoleError,
        InvalidAdminPhoneError,
        InvalidAdminUsernameError,
        ValueError,
    ) as exc:
        raise _fail(exc) from None
    record_admin_op(
        sys_conn,
        admin_id=admin["admin_id"],
        admin_role=admin["role"],
        action=ACTION_ACCOUNT_CREATE,
        target=str(result["id"]),
        # 手机号是 PII、口令是凭据，都不进审计明细
        detail={"name": result["name"], "role_type": result["role_type"], "can_login": result["can_login"]},
    )
    return result


@router.put("/accounts/{admin_id}")
def put_account(
    admin_id: int,
    req: AccountUpdateRequest,
    admin: dict = Depends(_account_roles),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    payload = req.model_dump(exclude_unset=True)
    try:
        result = update_account(
            sys_conn,
            admin_id,
            name=payload.get("name"),
            role_type=payload.get("role_type"),
            scope=payload.get("scope"),
            phone=payload.get("phone"),
            username=payload.get("username"),
            password=payload.get("password"),
        )
    except AdminAccountNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except LastSystemAdminError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except (
        DuplicateAdminPhoneError,
        DuplicateAdminUsernameError,
        InvalidAdminRoleError,
        InvalidAdminPhoneError,
        InvalidAdminUsernameError,
        ValueError,
    ) as exc:
        raise _fail(exc) from None
    # 审计只记字段名，不记值：值里可能有手机号与口令
    record_admin_op(
        sys_conn,
        admin_id=admin["admin_id"],
        admin_role=admin["role"],
        action=ACTION_ACCOUNT_UPDATE,
        target=str(admin_id),
        detail={"fields": sorted(payload)},
    )
    return result


@router.post("/accounts/{admin_id}/status")
def post_account_status(
    admin_id: int,
    req: AccountStatusRequest,
    admin: dict = Depends(_account_roles),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    try:
        result = set_account_status(sys_conn, admin_id, req.status)
    except AdminAccountNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except LastSystemAdminError as exc:
        # 409：不是格式问题，是「这么做会把平台锁死」
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    record_admin_op(
        sys_conn,
        admin_id=admin["admin_id"],
        admin_role=admin["role"],
        action=ACTION_ACCOUNT_STATUS,
        target=str(admin_id),
        detail={"status": req.status},
    )
    return result
