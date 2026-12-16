"""管理端基础接口：当前管理员身份 + 工作台聚合。

  GET /api/admin/me/role               —— 角色、中文名、可见导航、能力清单
  GET /api/admin/dashboard/summary     —— 指标卡（实时聚合）
  GET /api/admin/dashboard/trend       —— 近 N 日查询趋势（缺日补 0）
  GET /api/admin/dashboard/todos       —— 待办（按角色裁剪）

端点保持薄：业务在 app.admin.dashboard；导航规格在 app.admin.nav。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.admin.dashboard import load_summary, load_todos, load_trend
from app.admin.nav import capabilities_for, nav_for, role_name
from app.authz import ADMIN_ROLES, require_roles
from app.deps import get_current_identity, get_sys_conn

router = APIRouter(prefix="/api/admin", tags=["admin-dashboard"])

# 三种管理员都能登录控制台；具体页面/动作由 nav 与各接口的角色要求决定
_any_admin = require_roles(*sorted(ADMIN_ROLES))


@router.get("/me/role")
def admin_me(
    admin: dict = Depends(_any_admin),
    identity: dict = Depends(get_current_identity),
) -> dict:
    """当前管理员的角色与可见导航（前端据此渲染侧栏与页内按钮）。

    `has_business_identity` 是「这个管理员是否也绑定了业务用户」：没有的话，
    按数据范围查询（数据查询页）会被分析接口 401 拒绝。提前告知，
    前端才能把入口置灰并说明原因，而不是等用户点下去再被弹回登录页。
    """
    role = admin["role"]
    return {
        "admin_id": admin["admin_id"],
        "role": role,
        "role_name": role_name(role),
        "nav": nav_for(role),
        "capabilities": capabilities_for(role),
        "has_business_identity": identity.get("user_id") is not None,
    }


@router.get("/dashboard/summary")
def dashboard_summary(
    _admin: dict = Depends(_any_admin),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    return load_summary(sys_conn)


@router.get("/dashboard/trend")
def dashboard_trend(
    days: int = 7,
    _admin: dict = Depends(_any_admin),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    return load_trend(sys_conn, days=days)


@router.get("/dashboard/todos")
def dashboard_todos(
    admin: dict = Depends(_any_admin),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    return load_todos(sys_conn, admin["role"])
