"""Web 业务记忆接口 `/api/web/memories` 与显式纠正。

身份只认 Cookie；写操作校验同源；所有读写都带当前 `user_id`。
记忆只影响提示词，不改变权限或 SQL。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.domain.service import has_domain_perm
from app.deps import get_sys_conn
from app.memory import service
from app.memory.errors import MemoryError
from app.ratelimit import RateLimiter
from app.web_security import get_web_identity, require_same_origin

router = APIRouter(prefix="/api/web", tags=["web-memory"])

_memory_limiter = RateLimiter(60, 60)
_correction_limiter = RateLimiter(10, 600)


class MemoryCreateRequest(BaseModel):
    domain_id: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=100)
    content: str = Field(min_length=1, max_length=2000)
    category: str = Field(min_length=1, max_length=32)
    memory_key: str | None = Field(default=None, max_length=64)


class MemoryUpdateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    content: str = Field(min_length=1, max_length=2000)
    category: str = Field(min_length=1, max_length=32)


class CorrectionRequest(BaseModel):
    content: str = Field(min_length=1, max_length=2000)
    category_hint: str | None = Field(default=None, max_length=32)


def _http(exc: MemoryError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.detail)


def _require_domain(conn, user_id: int, domain_id: int) -> None:
    if not has_domain_perm(conn, int(user_id), int(domain_id)):
        raise HTTPException(status_code=403, detail="你无此数据域权限")


def _require_rate(limiter: RateLimiter, user_id: int) -> None:
    if not limiter.allow(f"user:{user_id}"):
        raise HTTPException(status_code=429, detail="操作过于频繁，请稍后再试")


@router.get("/memories")
def list_memories(
    domain_id: int = Query(ge=1),
    identity: dict = Depends(get_web_identity),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    user_id = int(identity["user_id"])
    _require_domain(sys_conn, user_id, domain_id)
    return service.list_my_memories(
        sys_conn, user_id=user_id, domain_id=int(domain_id)
    )


@router.post(
    "/memories",
    status_code=201,
    dependencies=[Depends(require_same_origin)],
)
def create_memory(
    req: MemoryCreateRequest,
    identity: dict = Depends(get_web_identity),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    user_id = int(identity["user_id"])
    _require_domain(sys_conn, user_id, req.domain_id)
    _require_rate(_memory_limiter, user_id)
    try:
        return service.create_my_memory(
            sys_conn,
            user_id=user_id,
            domain_id=req.domain_id,
            title=req.title,
            content=req.content,
            category=req.category,
            memory_key=req.memory_key,
        )
    except MemoryError as exc:
        raise _http(exc) from exc


@router.put(
    "/memories/{memory_id}",
    dependencies=[Depends(require_same_origin)],
)
def update_memory(
    memory_id: int,
    req: MemoryUpdateRequest,
    identity: dict = Depends(get_web_identity),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    user_id = int(identity["user_id"])
    _require_rate(_memory_limiter, user_id)
    try:
        row = service.get_my_memory(
            sys_conn, user_id=user_id, memory_id=memory_id
        )
        _require_domain(sys_conn, user_id, int(row["domain_id"]))
        return service.update_my_memory(
            sys_conn,
            user_id=user_id,
            memory_id=memory_id,
            title=req.title,
            content=req.content,
            category=req.category,
        )
    except MemoryError as exc:
        raise _http(exc) from exc


@router.delete(
    "/memories/{memory_id}",
    dependencies=[Depends(require_same_origin)],
)
def delete_memory(
    memory_id: int,
    identity: dict = Depends(get_web_identity),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    user_id = int(identity["user_id"])
    _require_rate(_memory_limiter, user_id)
    try:
        row = service.get_my_memory(
            sys_conn, user_id=user_id, memory_id=memory_id
        )
        _require_domain(sys_conn, user_id, int(row["domain_id"]))
        service.delete_my_memory(
            sys_conn, user_id=user_id, memory_id=memory_id
        )
        return {"deleted": True}
    except MemoryError as exc:
        raise _http(exc) from exc


@router.post(
    "/asks/{ask_id}/corrections",
    status_code=202,
    dependencies=[Depends(require_same_origin)],
)
def create_correction(
    ask_id: int,
    req: CorrectionRequest,
    identity: dict = Depends(get_web_identity),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    user_id = int(identity["user_id"])
    _require_rate(_correction_limiter, user_id)
    try:
        return service.record_correction(
            sys_conn,
            user_id=user_id,
            ask_id=ask_id,
            content=req.content,
            category_hint=req.category_hint,
        )
    except MemoryError as exc:
        raise _http(exc) from exc
