"""审计日志接口（G2-8）。

  GET /api/admin/audit/actions       —— 动作键 → 中文名（筛选下拉的唯一来源）
  GET /api/admin/audit/queries       —— 问数审计（谁问了什么、跑了什么 SQL）
  GET /api/admin/audit/ops           —— 管理操作审计（谁改了什么）
  GET /api/admin/audit/export.csv    —— CSV 导出（仅系统管理员）

两条规矩：
  1. **导出只给系统管理员**（约束 13 + `CAPABILITY_ROLES["audit.export"]`）：
     导出会把大量业务明细带出系统，比在页面上翻看危险得多。
  2. **导出到顶如实告知**：响应头 `X-Export-Truncated` + `X-Export-Limit`
     明说这份文件不全。静默截断的审计导出会被当成全量证据使用。

端点保持薄：业务在 app.admin.audit。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Response

from app.admin.audit import (
    ACTION_NAMES,
    DEFAULT_PAGE_SIZE,
    EXPORT_MAX_ROWS,
    MAX_LIST_LIMIT,
    admin_ops_page,
    export_rows,
    list_query_logs,
    to_csv,
)
from app.authz import APPROVAL_ROLES, ROLE_SYSTEM_ADMIN, require_roles
from app.deps import get_sys_conn

router = APIRouter(prefix="/api/admin/audit", tags=["admin-audit"])

_read_roles = require_roles(*APPROVAL_ROLES)
_export_roles = require_roles(ROLE_SYSTEM_ADMIN)

# 日期过滤统一用 YYYY-MM-DD：接口层只做形状校验，越界由服务端参数化处理
_DATE = Query(default=None, max_length=10, pattern=r"^\d{4}-\d{2}-\d{2}$")


@router.get("/actions")
def get_actions(_admin: dict = Depends(_read_roles)) -> dict:
    """动作键清单（按中文名排序，便于前端稳定渲染与快照测试）。"""
    items = [
        {"action": key, "label": label}
        for key, label in sorted(ACTION_NAMES.items(), key=lambda kv: kv[1])
    ]
    return {"items": items}


@router.get("/queries")
def get_query_logs(
    user_id: int | None = Query(default=None, ge=1),
    api_key_id: int | None = Query(default=None, ge=1),
    keyword: str | None = Query(default=None, max_length=64),
    start: str | None = _DATE,
    end: str | None = _DATE,
    limit: int = Query(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_LIST_LIMIT),
    offset: int = Query(default=0, ge=0),
    _admin: dict = Depends(_read_roles),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    return list_query_logs(
        sys_conn,
        user_id=user_id,
        api_key_id=api_key_id,
        keyword=keyword,
        start=start,
        end=end,
        limit=limit,
        offset=offset,
    )


@router.get("/ops")
def get_admin_ops(
    admin_id: int | None = Query(default=None, ge=1),
    action: str | None = Query(default=None, max_length=64),
    start: str | None = _DATE,
    end: str | None = _DATE,
    limit: int = Query(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_LIST_LIMIT),
    offset: int = Query(default=0, ge=0),
    _admin: dict = Depends(_read_roles),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    return admin_ops_page(
        sys_conn,
        admin_id=admin_id,
        action=action,
        start=start,
        end=end,
        limit=limit,
        offset=offset,
    )


@router.get("/export.csv")
def export_csv(
    kind: str = Query(default="ops", pattern="^(ops|queries)$"),
    user_id: int | None = Query(default=None, ge=1),
    api_key_id: int | None = Query(default=None, ge=1),
    admin_id: int | None = Query(default=None, ge=1),
    action: str | None = Query(default=None, max_length=64),
    keyword: str | None = Query(default=None, max_length=64),
    start: str | None = _DATE,
    end: str | None = _DATE,
    limit: int = Query(default=EXPORT_MAX_ROWS, ge=1, le=EXPORT_MAX_ROWS),
    _admin: dict = Depends(_export_roles),
    sys_conn=Depends(get_sys_conn),
) -> Response:
    filters: dict = {"start": start, "end": end}
    if kind == "ops":
        filters.update(admin_id=admin_id, action=action)
    else:
        filters.update(user_id=user_id, api_key_id=api_key_id, keyword=keyword)
    result = export_rows(sys_conn, kind=kind, limit=limit, **filters)
    body = to_csv(kind, result["rows"])
    filename = f"guanxiang-audit-{kind}.csv"
    return Response(
        # UTF-8 BOM：不加的话 Excel（尤其 Windows 中文版）会把中文读成乱码
        content="﻿" + body,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Export-Rows": str(len(result["rows"])),
            "X-Export-Limit": str(result["limit"]),
            "X-Export-Truncated": "1" if result["truncated"] else "0",
            "Cache-Control": "no-store",
        },
    )
