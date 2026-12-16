"""管理员角色鉴权（G1 起，G2 管理端复用）。

角色边界一律在**服务端**判定：前端导航过滤只是体验，不是权限边界。
角色取自 `sys_admin_user.role_type`（管理员账号独立于业务用户）：

  system_admin   —— 系统管理员（全权，含管理员账号与密钥导出）
  business_admin —— 业务管理员（数据域/语义层/审批/审计）
  data_admin     —— 数据管理员（数据接入/上传/元数据提案执行）

生产身份来源是管理员登录 JWT；未配置 SESSION_SECRET 的开发/测试模式下
沿用 X-Admin-Id 回退头（生产环境该回退不可达，见 app.deps.get_current_identity）。
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from fastapi import Depends, HTTPException

from app.deps import get_admin_id, get_sys_conn

logger = logging.getLogger(__name__)

ROLE_SYSTEM_ADMIN = "system_admin"
ROLE_BUSINESS_ADMIN = "business_admin"
ROLE_DATA_ADMIN = "data_admin"
# 问数用户：只能登录 Web 问数端，不能进管理控制台
ROLE_WEB_USER = "web_user"

ADMIN_ROLES = frozenset({ROLE_SYSTEM_ADMIN, ROLE_BUSINESS_ADMIN, ROLE_DATA_ADMIN})
# 账号管理允许创建的角色（含问数用户）
ACCOUNT_ROLES = ADMIN_ROLES | {ROLE_WEB_USER}

# 数据域与语义层（管理端「数据管理」组）可见角色
DOMAIN_ROLES = (ROLE_SYSTEM_ADMIN, ROLE_BUSINESS_ADMIN, ROLE_DATA_ADMIN)
# 数据接入与上传（含批次回滚）
INGEST_ROLES = (ROLE_DATA_ADMIN, ROLE_SYSTEM_ADMIN)
# 审批与审计（管理端「权限与用户」「安全与审计」组）
APPROVAL_ROLES = (ROLE_BUSINESS_ADMIN, ROLE_SYSTEM_ADMIN)


def load_admin_role(conn, admin_id: int) -> str | None:
    """管理员角色；账号不存在或已停用 → None（调用方按 403 处理）。"""
    sql = "SELECT role_type, status FROM sys_admin_user WHERE id = %s"
    with conn.cursor() as cur:
        cur.execute(sql, (admin_id,))
        row = cur.fetchone()
    if not row or int(row.get("status") or 0) != 1:
        return None
    return row.get("role_type")


def require_roles(*roles: str) -> Callable:
    """依赖工厂：要求当前管理员角色属于 roles，否则 403（中文提示）。

    用法：`Depends(require_roles(ROLE_DATA_ADMIN, ROLE_SYSTEM_ADMIN))`
    依赖项本身返回 {admin_id, role}，端点需要时可直接取用。
    """
    allowed = frozenset(roles)
    if not allowed:
        raise ValueError("require_roles 至少需要一个角色")

    def dependency(
        admin_id: int = Depends(get_admin_id),
        sys_conn=Depends(get_sys_conn),
    ) -> dict:
        role = load_admin_role(sys_conn, admin_id)
        if role is None:
            raise HTTPException(status_code=403, detail="管理员账号不存在或已停用")
        if role not in allowed:
            logger.warning("管理员角色不足：admin_id=%s role=%s", admin_id, role)
            raise HTTPException(status_code=403, detail="当前管理员角色无此操作权限")
        return {"admin_id": admin_id, "role": role}

    return dependency
