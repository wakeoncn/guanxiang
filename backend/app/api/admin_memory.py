"""管理端业务记忆接口（管理端「数据管理 → 业务记忆」）。

三种视图：全局记忆（修正/启用/归档）、用户记忆（查看/清理）、整理记录。
管理员任何写操作都会 `admin_locked=1`，之后汇总任务不再自动改写该行。

红线：
- 所有接口只给审批类角色（业务/系统管理员），数据管理员一律 403；
- 审计只记 id、字段名与计数，不记记忆正文；
- 手动整理与定时整理共用租约，已经有任务在跑时返回 409。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, BackgroundTasks, Depends, Query
from pydantic import BaseModel, Field

from app.admin.audit import (
    ACTION_MEMORY_GLOBAL_ACTIVATE,
    ACTION_MEMORY_GLOBAL_ARCHIVE,
    ACTION_MEMORY_GLOBAL_CREATE,
    ACTION_MEMORY_GLOBAL_UPDATE,
    ACTION_MEMORY_RUN,
    ACTION_MEMORY_USER_ARCHIVE,
    record_admin_op,
)
from app.authz import APPROVAL_ROLES, require_roles
from app.deps import get_sys_conn
from app.memory import constants as c
from app.memory import scheduler
from app.memory import service
from app.memory import store
from app.memory.errors import MemoryConflict

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/memory", tags=["admin-memory"])

_manage = require_roles(*APPROVAL_ROLES)


def get_memory_client():
    """整理任务用的模型客户端；返回 None = 按登记表真造（测试可替换）。"""
    return None


class GlobalCreateRequest(BaseModel):
    domain_id: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=100)
    content: str = Field(min_length=1, max_length=2000)
    category: str = Field(min_length=1, max_length=32)
    memory_key: str | None = Field(default=None, max_length=64)
    status: str = Field(default=c.STATUS_ACTIVE, max_length=16)


class GlobalUpdateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    content: str = Field(min_length=1, max_length=2000)
    category: str = Field(min_length=1, max_length=32)


class ArchiveRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=200)


@router.get("/globals")
def list_globals(
    domain_id: int | None = Query(default=None, ge=1),
    status: str | None = Query(default=None, max_length=16),
    keyword: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    admin: dict = Depends(_manage),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    return service.list_admin_globals(
        sys_conn,
        domain_id=domain_id,
        status=status,
        keyword=keyword,
        limit=limit,
        offset=offset,
    )


@router.post("/globals", status_code=201)
def create_global(
    req: GlobalCreateRequest,
    admin: dict = Depends(_manage),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    item = service.create_admin_global(
        sys_conn,
        admin_id=admin["admin_id"],
        domain_id=req.domain_id,
        title=req.title,
        content=req.content,
        category=req.category,
        memory_key=req.memory_key,
        status=req.status,
    )
    record_admin_op(
        sys_conn,
        admin_id=admin["admin_id"],
        admin_role=admin["role"],
        action=ACTION_MEMORY_GLOBAL_CREATE,
        target=str(item["id"]),
        detail={
            "domain_id": req.domain_id,
            "category": req.category,
            "status": item["status"],
        },
    )
    return item


@router.put("/globals/{global_id}")
def update_global(
    global_id: int,
    req: GlobalUpdateRequest,
    admin: dict = Depends(_manage),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    item = service.update_admin_global(
        sys_conn,
        admin_id=admin["admin_id"],
        global_id=global_id,
        title=req.title,
        content=req.content,
        category=req.category,
    )
    record_admin_op(
        sys_conn,
        admin_id=admin["admin_id"],
        admin_role=admin["role"],
        action=ACTION_MEMORY_GLOBAL_UPDATE,
        target=str(global_id),
        detail={"category": req.category, "version": item["version"]},
    )
    return item


@router.post("/globals/{global_id}/activate")
def activate_global(
    global_id: int,
    admin: dict = Depends(_manage),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    item = service.set_admin_global_status(
        sys_conn,
        admin_id=admin["admin_id"],
        global_id=global_id,
        status=c.STATUS_ACTIVE,
    )
    record_admin_op(
        sys_conn,
        admin_id=admin["admin_id"],
        admin_role=admin["role"],
        action=ACTION_MEMORY_GLOBAL_ACTIVATE,
        target=str(global_id),
        detail={"status": c.STATUS_ACTIVE},
    )
    return item


@router.post("/globals/{global_id}/archive")
def archive_global(
    global_id: int,
    req: ArchiveRequest | None = None,
    admin: dict = Depends(_manage),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    item = service.set_admin_global_status(
        sys_conn,
        admin_id=admin["admin_id"],
        global_id=global_id,
        status=c.STATUS_ARCHIVED,
        reason=(req.reason if req else None),
    )
    record_admin_op(
        sys_conn,
        admin_id=admin["admin_id"],
        admin_role=admin["role"],
        action=ACTION_MEMORY_GLOBAL_ARCHIVE,
        target=str(global_id),
        detail={"status": c.STATUS_ARCHIVED},
    )
    return item


@router.get("/users")
def list_user_memories(
    domain_id: int | None = Query(default=None, ge=1),
    user_id: int | None = Query(default=None, ge=1),
    status: str | None = Query(default=None, max_length=16),
    keyword: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    admin: dict = Depends(_manage),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    return service.list_admin_user_memories(
        sys_conn,
        domain_id=domain_id,
        user_id=user_id,
        status=status,
        keyword=keyword,
        limit=limit,
        offset=offset,
    )


@router.post("/users/{memory_id}/archive")
def archive_user_memory(
    memory_id: int,
    req: ArchiveRequest,
    admin: dict = Depends(_manage),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    result = service.archive_admin_user_memory(
        sys_conn,
        admin_id=admin["admin_id"],
        memory_id=memory_id,
        reason=req.reason,
    )
    record_admin_op(
        sys_conn,
        admin_id=admin["admin_id"],
        admin_role=admin["role"],
        action=ACTION_MEMORY_USER_ARCHIVE,
        target=str(memory_id),
        detail={"reason_chars": len(req.reason)},
    )
    return result


@router.get("/runs")
def list_runs(
    limit: int = Query(default=20, ge=1, le=100),
    admin: dict = Depends(_manage),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    return service.list_admin_runs(sys_conn, limit=limit)


def _run_manual(admin_id: int, client) -> None:
    try:
        scheduler.run_once(
            trigger=c.RUN_MANUAL, triggered_by=int(admin_id), client=client
        )
    except MemoryConflict:
        logger.info("手动整理：已有任务在运行，跳过")
    except Exception as exc:  # noqa: BLE001 —— 后台任务异常只记日志
        logger.warning("手动整理失败：%s", type(exc).__name__)


@router.post("/consolidate", status_code=202)
def trigger_consolidate(
    background: BackgroundTasks,
    admin: dict = Depends(_manage),
    sys_conn=Depends(get_sys_conn),
    client=Depends(get_memory_client),
) -> dict:
    if store.lease_owner(sys_conn) is not None:
        raise MemoryConflict("已有整理任务在运行，请稍后再试")
    record_admin_op(
        sys_conn,
        admin_id=admin["admin_id"],
        admin_role=admin["role"],
        action=ACTION_MEMORY_RUN,
        detail={"run_type": c.RUN_MANUAL},
    )
    background.add_task(_run_manual, admin["admin_id"], client)
    return {"accepted": True}
