"""管理端用户接口（G2-4 检索 / G2-7 详情·停用·组织树）。

  GET  /api/admin/users?keyword=&limit=&offset=
  GET  /api/admin/users/{user_id}        —— 档案 + 权限快照
  POST /api/admin/users/{user_id}/status —— 启用 / 停用（写审计）
  GET  /api/admin/org-nodes              —— 组织树（只读）

端点保持薄：业务在 app.admin.users。写操作一律 record_admin_op（约束 7）。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.admin.audit import ACTION_USER_STATUS, record_admin_op
from app.admin.users import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    ORG_TREE_LIMIT,
    InvalidUserStatusError,
    UserNotFoundError,
    org_tree,
    search_users,
    set_user_status,
    user_detail,
)
from app.authz import ROLE_BUSINESS_ADMIN, ROLE_SYSTEM_ADMIN, require_roles
from app.deps import get_sys_conn

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin", tags=["admin-users"])

# 与导航一致：「用户与组织」页对 system/business 管理员开放
_user_roles = require_roles(ROLE_SYSTEM_ADMIN, ROLE_BUSINESS_ADMIN)


class UserStatusRequest(BaseModel):
    """业务用户启停：0 停用 / 1 启用。"""

    status: int = Field(..., ge=0, le=1, description="0 停用 / 1 启用")


@router.get("/users")
def get_users(
    keyword: str | None = Query(default=None, max_length=64),
    status: int | None = Query(default=None, ge=0, le=1),
    limit: int = Query(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(default=0, ge=0),
    _admin: dict = Depends(_user_roles),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    return search_users(
        sys_conn, keyword=keyword, status=status, limit=limit, offset=offset
    )


@router.get("/users/{user_id}")
def get_user_detail(
    user_id: int,
    _admin: dict = Depends(_user_roles),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    try:
        return user_detail(sys_conn, user_id)
    except UserNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None


@router.post("/users/{user_id}/status")
def post_user_status(
    user_id: int,
    req: UserStatusRequest,
    admin: dict = Depends(_user_roles),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    try:
        result = set_user_status(sys_conn, user_id, req.status)
    except UserNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except InvalidUserStatusError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    record_admin_op(
        sys_conn,
        admin_id=admin["admin_id"],
        admin_role=admin["role"],
        action=ACTION_USER_STATUS,
        target=str(user_id),
        detail={"status": req.status},
    )
    return result


@router.get("/org-nodes")
def get_org_nodes(
    include_people: int = Query(default=0, ge=0, le=1),
    _admin: dict = Depends(_user_roles),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    return org_tree(sys_conn, include_people=bool(include_people), limit=ORG_TREE_LIMIT)
