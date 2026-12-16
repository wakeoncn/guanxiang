"""数据域接口（P9）。

  读：
    GET  /api/domains              —— 数据域列表
    GET  /api/domains/{id}/meta    —— 域内业务层查看（表/指标/模板/路由/设置）

  后台（业务/系统管理员）：
    GET    /api/admin/domains/{id}/{resource}        —— 业务层条目列表
    POST   /api/admin/domains/{id}/{resource}        —— 新建条目
    PUT    /api/admin/domains/{id}/{resource}/{item} —— 更新条目
    DELETE /api/admin/domains/{id}/{resource}/{item} —— 删除条目
    POST   /api/admin/domains                        —— 新建数据域
    PUT    /api/admin/domains/{id}                   —— 更新数据域
    DELETE /api/admin/domains/{id}                   —— 停用数据域

端点保持薄：业务逻辑在 app.domain.service。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.authz import DOMAIN_ROLES, require_roles
from app.deps import get_admin_id, get_sys_conn
from app.domain.service import (
    DomainNotFoundError,
    DomainPermissionDeniedError,
    InvalidBusinessResourceError,
    NotDomainAdminError,
    create_business_item,
    create_domain,
    delete_business_item,
    delete_domain,
    get_domain_meta,
    list_business_items,
    list_domains,
    require_domain_admin,
    resource_catalog,
    update_business_item,
    update_domain,
)
from app.errors import error_response
from app.schemas import BusinessLayerUpsertRequest, DomainCreateRequest, DomainPatchRequest

router = APIRouter(prefix="/api", tags=["domain"])

# 后台管理端点统一走 /api/admin 前缀 + 管理员鉴权
admin = APIRouter(prefix="/api/admin", tags=["domain-admin"])


@router.get("/domains")
def domains(
    _admin=Depends(require_roles(*DOMAIN_ROLES)),
    sys_conn=Depends(get_sys_conn),
):
    """数据域列表（管理端「数据管理」组；需管理员角色）。"""
    return {"items": list_domains(sys_conn)}


@router.get("/domains/{domain_id}/meta")
def domain_meta(
    domain_id: int,
    _admin=Depends(require_roles(*DOMAIN_ROLES)),
    sys_conn=Depends(get_sys_conn),
):
    """域内业务层查看（表/指标/模板/路由/设置；需管理员角色）。"""
    return get_domain_meta(sys_conn, domain_id)


# ---- 后台：业务层资源目录 ----

@admin.get("/domain-resources")
def admin_domain_resources(
    admin_id: int = Depends(get_admin_id),
    sys_conn=Depends(get_sys_conn),
):
    """业务层资源目录：字段清单与中文标签由服务端下发。

    前端不另抄一份字段白名单——两处定义迟早漂移，界面上就会出现服务端
    根本不接受的字段（填完提交才报错）。global=True 的资源（字段元数据 /
    同义词）无 domain_id 列，不按数据域隔离。
    """
    require_domain_admin(sys_conn, admin_id)
    return {"items": resource_catalog()}


# ---- 后台：数据域 CRUD ----

@admin.get("/domains")
def admin_list_domains(
    admin_id: int = Depends(get_admin_id),
    sys_conn=Depends(get_sys_conn),
):
    require_domain_admin(sys_conn, admin_id)
    # 后台列表含停用域，便于重新启用
    return {"items": list_domains(sys_conn, enabled_only=False)}


@admin.post("/domains")
def admin_create_domain(
    req: DomainCreateRequest,
    admin_id: int = Depends(get_admin_id),
    sys_conn=Depends(get_sys_conn),
):
    require_domain_admin(sys_conn, admin_id)
    return create_domain(
        sys_conn, domain_code=req.domain_code, domain_name=req.domain_name, description=req.description
    )


@admin.put("/domains/{domain_id}")
def admin_update_domain(
    domain_id: int,
    req: DomainPatchRequest,
    admin_id: int = Depends(get_admin_id),
    sys_conn=Depends(get_sys_conn),
):
    require_domain_admin(sys_conn, admin_id)
    return update_domain(
        sys_conn, domain_id, domain_name=req.domain_name,
        description=req.description, status=req.status,
    )


@admin.delete("/domains/{domain_id}")
def admin_delete_domain(
    domain_id: int,
    admin_id: int = Depends(get_admin_id),
    sys_conn=Depends(get_sys_conn),
):
    require_domain_admin(sys_conn, admin_id)
    return delete_domain(sys_conn, domain_id)


# ---- 后台：业务层条目 CRUD（以数据域为标签）----

@admin.get("/domains/{domain_id}/{resource}")
def admin_list_items(
    domain_id: int,
    resource: str,
    admin_id: int = Depends(get_admin_id),
    sys_conn=Depends(get_sys_conn),
):
    require_domain_admin(sys_conn, admin_id)
    return {"items": list_business_items(sys_conn, resource, domain_id)}


@admin.post("/domains/{domain_id}/{resource}")
def admin_create_item(
    domain_id: int,
    resource: str,
    req: BusinessLayerUpsertRequest,
    admin_id: int = Depends(get_admin_id),
    sys_conn=Depends(get_sys_conn),
):
    require_domain_admin(sys_conn, admin_id)
    return create_business_item(sys_conn, resource, domain_id, req.fields)


@admin.put("/domains/{domain_id}/{resource}/{item_id}")
def admin_update_item(
    domain_id: int,
    resource: str,
    item_id: int,
    req: BusinessLayerUpsertRequest,
    admin_id: int = Depends(get_admin_id),
    sys_conn=Depends(get_sys_conn),
):
    require_domain_admin(sys_conn, admin_id)
    return update_business_item(sys_conn, resource, domain_id, item_id, req.fields)


@admin.delete("/domains/{domain_id}/{resource}/{item_id}")
def admin_delete_item(
    domain_id: int,
    resource: str,
    item_id: int,
    admin_id: int = Depends(get_admin_id),
    sys_conn=Depends(get_sys_conn),
):
    require_domain_admin(sys_conn, admin_id)
    return delete_business_item(sys_conn, resource, domain_id, item_id)


def register_error_handlers(app) -> None:
    mapping = {
        DomainNotFoundError: 404,
        DomainPermissionDeniedError: 403,
        NotDomainAdminError: 403,
        InvalidBusinessResourceError: 422,
    }
    for exc_type, status in mapping.items():

        @app.exception_handler(exc_type)
        async def _handler(request, exc, status=status):  # noqa: ANN001, B023
            return error_response(request, status, str(exc))
