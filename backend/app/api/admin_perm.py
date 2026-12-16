"""管理端权限接口：可见范围预览 + 维度注册 + 规则管理。

  POST   /api/admin/perm-preview                       某用户在某域的可见行数/值分布
  GET    /api/admin/perm-dimensions                    已注册权限维度（含停用）
  POST   /api/admin/perm-dimensions                    注册维度（任意语义维度可注册）
  PUT    /api/admin/perm-dimensions/{key}              改配（名称/域/解析方式/强管控/启停）
  DELETE /api/admin/perm-dimensions/{key}              停用（仍有生效规则则 409）
  GET    /api/admin/perm-dimensions/{key}/values       值字典（下拉来源）
  POST   /api/admin/perm-dimensions/{key}/sync-values  从来源表 DISTINCT 同步值字典
  GET    /api/admin/perm-rules                         某用户在某域的规则 + 有效权限视图
  PUT    /api/admin/perm-rules                         覆盖式保存规则

为什么预览与 CRUD 放在一起：预览是权限引擎的**可核对出口**——没有它，规则配错
只能等业务反馈。管理端保存规则前强制走预览，二者必须同源（app.permission）。

端点保持薄：业务在 app.permission.preview / app.admin.perm_admin；
PermAdminError → HTTP 状态与中文提示（异常处理器在 app.main）。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from app.admin.perm_admin import (
    KEEP,
    create_dimension,
    deactivate_dimension,
    list_dimensions,
    list_values,
    perm_view,
    save_rules,
    sync_values,
    update_dimension,
)
from app.authz import ROLE_BUSINESS_ADMIN, ROLE_SYSTEM_ADMIN, require_roles
from app.datasource.routing import business_conn_for_domain
from app.deps import get_sales_conn, get_sys_conn
from app.permission.preview import PreviewError, preview_user_scope
from app.schemas import (
    PermDimensionCreateRequest,
    PermDimensionUpdateRequest,
    PermPreviewRequest,
    PermRulesSaveRequest,
)

router = APIRouter(prefix="/api/admin", tags=["admin-perm"])

# 权限规则页对 system_admin / business_admin 开放（与计划 §6.3 导航可见性一致）
_perm_roles = require_roles(ROLE_SYSTEM_ADMIN, ROLE_BUSINESS_ADMIN)


@router.post("/perm-preview")
def perm_preview(
    req: PermPreviewRequest,
    _admin: dict = Depends(_perm_roles),
    sys_conn=Depends(get_sys_conn),
    sales_conn=Depends(get_sales_conn),
) -> dict:
    """只读计数预览：不返回业务明细，仅行数与维度值分布。"""
    try:
        # 预览必须连该域实际使用的查询源，否则计数与真实问数结果对不上
        with business_conn_for_domain(sys_conn, req.domain_id, sales_conn) as conn:
            return preview_user_scope(
                sys_conn,
                conn,
                user_id=req.user_id,
                domain_id=req.domain_id,
                year_months=req.year_months,
            )
    except PreviewError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@router.get("/perm-dimensions")
def get_perm_dimensions(
    _admin: dict = Depends(_perm_roles),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    return {"dimensions": list_dimensions(sys_conn)}


@router.post("/perm-dimensions")
def post_perm_dimension(
    req: PermDimensionCreateRequest,
    admin: dict = Depends(_perm_roles),
    sys_conn=Depends(get_sys_conn),
    sales_conn=Depends(get_sales_conn),
) -> dict:
    return create_dimension(
        sys_conn,
        dimension_key=req.dimension_key,
        dimension_name=req.dimension_name,
        source_table=req.source_table,
        source_column=req.source_column,
        domain_id=req.domain_id,
        resolve_kind=req.resolve_kind,
        resolve_table=req.resolve_table,
        resolve_column=req.resolve_column,
        governed=req.governed,
        sales_conn=sales_conn,
        admin_id=admin["admin_id"],
        admin_role=admin["role"],
    )


@router.put("/perm-dimensions/{dimension_key}")
def put_perm_dimension(
    dimension_key: str,
    req: PermDimensionUpdateRequest,
    admin: dict = Depends(_perm_roles),
    sys_conn=Depends(get_sys_conn),
    sales_conn=Depends(get_sales_conn),
) -> dict:
    domain_id = None if req.clear_domain else (req.domain_id if req.domain_id is not None else KEEP)
    return update_dimension(
        sys_conn,
        dimension_key,
        dimension_name=req.dimension_name,
        domain_id=domain_id,
        resolve_kind=req.resolve_kind,
        resolve_table=req.resolve_table,
        resolve_column=req.resolve_column,
        governed=req.governed,
        status=req.status,
        sales_conn=sales_conn,
        admin_id=admin["admin_id"],
        admin_role=admin["role"],
    )


@router.delete("/perm-dimensions/{dimension_key}")
def delete_perm_dimension(
    dimension_key: str,
    admin: dict = Depends(_perm_roles),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    return deactivate_dimension(
        sys_conn, dimension_key, admin_id=admin["admin_id"], admin_role=admin["role"]
    )


@router.get("/perm-dimensions/{dimension_key}/values")
def get_perm_values(
    dimension_key: str,
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    _admin: dict = Depends(_perm_roles),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    return list_values(sys_conn, dimension_key, limit=limit, offset=offset)


@router.post("/perm-dimensions/{dimension_key}/sync-values")
def post_perm_values_sync(
    dimension_key: str,
    admin: dict = Depends(_perm_roles),
    sys_conn=Depends(get_sys_conn),
    sales_conn=Depends(get_sales_conn),
) -> dict:
    return sync_values(
        sys_conn,
        sales_conn,
        dimension_key,
        admin_id=admin["admin_id"],
        admin_role=admin["role"],
    )


@router.get("/perm-rules")
def get_perm_rules(
    user_id: int = Query(..., gt=0),
    domain_id: int | None = Query(default=None, gt=0),
    _admin: dict = Depends(_perm_roles),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    return perm_view(sys_conn, user_id=user_id, domain_id=domain_id)


@router.put("/perm-rules")
def put_perm_rules(
    req: PermRulesSaveRequest,
    admin: dict = Depends(_perm_roles),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    return save_rules(
        sys_conn,
        user_id=req.user_id,
        domain_id=req.domain_id,
        rules=[item.model_dump() for item in req.rules],
        admin_id=admin["admin_id"],
        admin_role=admin["role"],
    )
