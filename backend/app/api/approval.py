"""权限申请/审批接口（P5 / P13）。

  POST /api/apply         —— 提交申请（身份 / 分类 / 数据域）
  GET  /api/apply/pending —— 待审批列表（业务管理员视角）
  GET  /api/apply/mine    —— 我的申请记录（用户视角）
  GET  /api/me/permissions—— 我的权限快照（数据域 / 组织节点 / 分类）
  POST /api/approve       —— 单级审批（通过 / 驳回）

端点保持薄：业务逻辑在 app.approval.service。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.approval.service import (
    AlreadyProcessedError,
    ApplyNotFoundError,
    InvalidApplyError,
    NotBusinessAdminError,
    approve_permission,
    apply_permission,
    apply_permissions,
    enrich_applies,
    list_applies,
    load_user_permissions,
)
from app.admin.audit import ACTION_APPLY_APPROVE, record_admin_op
from app.authz import APPROVAL_ROLES, require_roles
from app.deps import get_sys_conn, get_user_id
from app.errors import error_response
from app.ratelimit import rate_limit
from app.schemas import ApplyBatchRequest, ApplyRequest, ApproveRequest

router = APIRouter(prefix="/api", tags=["approval"])

# 申请/审批：每 IP 60 次/分钟
_write_rate_limit = rate_limit(60, 60)


@router.post("/apply")
def submit_apply(
    req: ApplyRequest,
    _rate=Depends(_write_rate_limit),
    user_id: int = Depends(get_user_id),
    sys_conn=Depends(get_sys_conn),
):
    return apply_permission(
        sys_conn,
        user_id=user_id,
        apply_type=req.apply_type,
        target=req.target,
        reason=req.reason,
    )


@router.post("/apply/batch")
def submit_apply_batch(
    req: ApplyBatchRequest,
    _rate=Depends(_write_rate_limit),
    user_id: int = Depends(get_user_id),
    sys_conn=Depends(get_sys_conn),
):
    return apply_permissions(
        sys_conn,
        user_id=user_id,
        items=[item.model_dump() for item in req.items],
        reason=req.reason,
    )


@router.get("/apply/pending")
def pending_applies(
    _admin=Depends(require_roles(*APPROVAL_ROLES)),
    sys_conn=Depends(get_sys_conn),
):
    return {"items": enrich_applies(sys_conn, list_applies(sys_conn, status="pending"))}


@router.get("/apply/mine")
def my_applies(
    user_id: int = Depends(get_user_id),
    sys_conn=Depends(get_sys_conn),
):
    return {"items": list_applies(sys_conn, user_id=user_id)}


@router.get("/me/permissions")
def my_permissions(
    user_id: int = Depends(get_user_id),
    sys_conn=Depends(get_sys_conn),
):
    return load_user_permissions(sys_conn, user_id)


@router.post("/approve")
def submit_approval(
    req: ApproveRequest,
    _rate=Depends(_write_rate_limit),
    approver: dict = Depends(require_roles(*APPROVAL_ROLES)),
    sys_conn=Depends(get_sys_conn),
):
    result = approve_permission(
        sys_conn,
        apply_no=req.apply_no,
        approver_id=approver["admin_id"],
        action=req.action,
        comment=req.comment,
    )
    record_admin_op(
        sys_conn,
        admin_id=approver["admin_id"], admin_role=approver["role"],
        action=ACTION_APPLY_APPROVE, target=req.apply_no,
        detail={"result_status": result.get("status"), "comment": req.comment},
    )
    return result


# 异常 → HTTP 语义（薄层映射，内部细节不外泄）
def register_error_handlers(app) -> None:
    mapping = {
        InvalidApplyError: 422,
        ApplyNotFoundError: 404,
        AlreadyProcessedError: 409,
        NotBusinessAdminError: 403,
    }

    for exc_type, status in mapping.items():

        @app.exception_handler(exc_type)
        async def _handler(request, exc, status=status):  # noqa: B023
            return error_response(request, status, str(exc))
