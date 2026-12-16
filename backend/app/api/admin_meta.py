"""AI 元数据接口（G3-2c，管理端「数据接入」页）。

角色分工就是「谁跑、谁批」，刻意分成两组：

  - **发起提取任务**（`INGEST_ROLES`：数据管理员 / 系统管理员）——这是数据
    接入的本职工作，跑任务本身不改变任何可见范围；
  - **审批提案**（`APPROVAL_ROLES`：业务管理员 / 系统管理员）——审批会改变
    问数可见范围，所以跟「跑任务」的人分开。同一个人兼任两个角色也行，
    但那是配置的结果，不是接口的默认。

`pending` 提案对问数链路零影响：本模块的任何端点都不会写语义层，
真正写语义层的只有 `POST /{id}/approve` 走到的 `app.meta.apply`（约束 5）。

任务执行放在 BackgroundTasks 里，前端轮询 `GET /meta-jobs/{id}`。
后台任务**必须自己开一条系统库连接**：请求作用域的连接在响应返回时就关了。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, BackgroundTasks, Depends, Query
from pydantic import BaseModel, Field

from app.admin.audit import (
    ACTION_META_DESIGN_CREATE,
    ACTION_META_JOB_CREATE,
    ACTION_META_PROPOSAL_APPROVE,
    ACTION_META_PROPOSAL_EDIT,
    ACTION_META_PROPOSAL_REJECT,
    record_admin_op,
)
from app.authz import ADMIN_ROLES, APPROVAL_ROLES, INGEST_ROLES, require_roles
from app.db import connect_sys
from app.deps import get_llm, get_sys_conn
from app.errors import error_response
from app.meta import (
    JOB_FAILED,
    KIND_TABLE_DESIGN,
    MAX_JOB_TABLES,
    MetaError,
    proposals,
)
from app.meta import design, jobs
from app.meta.apply import apply_proposal

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin", tags=["admin-meta"])

_ingest = require_roles(*INGEST_ROLES)
_approve = require_roles(*APPROVAL_ROLES)
# 读取对所有管理员开放：审批人看不到待审提案就没法审批，
# 而「看一眼」不改变任何可见范围，没有收紧的理由。
_read = require_roles(*ADMIN_ROLES)


def get_opener():
    """业务库建连函数；返回 None = 用真实 pymysql（测试替换掉它）。"""
    return None


def get_sys_conn_factory():
    """后台任务用的系统库连接工厂。

    后台任务**不能**复用请求作用域的连接（响应返回时它已经关了），所以自己开
    一条；做成依赖是为了让测试能替换掉它——否则用例会真的去连生产库。
    """
    return connect_sys


class JobCreateRequest(BaseModel):
    datasource_id: int
    domain_id: int | None = None
    # 空 = 该库全部基表；上限与 jobs.MAX_JOB_TABLES 一致，超了服务层会截断并说明
    tables: list[str] = Field(default_factory=list, max_length=MAX_JOB_TABLES * 2)


class ProposalEditRequest(BaseModel):
    payload: dict


class ProposalRejectRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=proposals.MAX_REJECT_REASON)


class TableDesignRequest(BaseModel):
    """首传文件建表设计：给表头与采样行，AI 出提案。"""

    datasource_id: int
    domain_id: int | None = None
    headers: list[str] = Field(min_length=1, max_length=design.MAX_COLUMNS)
    sample_rows: list[dict] = Field(default_factory=list, max_length=20)
    domain_hint: str | None = None


# ---------------------------------------------------------------- 提取任务


def _run_job_in_background(job_id: int, *, conn_factory, llm, opener=None) -> None:
    """后台执行提取任务：自己开连接、自己关，异常只记日志。

    后台任务抛异常没人接，还会让任务永远停在 running——所以这里兜住一切。
    `llm` 由接口依赖现解析后传进来（而不是后台线程再解析一次）：
    这样用例可以替换它，也保证「发任务时启用的是哪个模型」与「实际用的是哪个」一致。
    """
    conn = None
    try:
        conn = conn_factory()
        jobs.run_job(conn, job_id, llm=llm, opener=opener)
    except Exception:  # noqa: BLE001
        logger.exception("后台提取任务异常：job_id=%s", job_id)
        if conn is not None:
            try:
                conn.rollback()
                _force_fail(conn, job_id)
            except Exception:  # noqa: BLE001
                logger.exception("提取任务状态回写失败：job_id=%s", job_id)
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass


def _force_fail(conn, job_id: int) -> None:
    """兜底收尾：run_job 自己都崩了，也要把状态从 running 挪开。"""
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_meta_job SET status = %s,"
            " message = %s, finished_at = NOW() WHERE id = %s AND status = 'running'",
            (JOB_FAILED, "任务异常终止，请重试；已生成的提案不受影响。", int(job_id)),
        )
    conn.commit()


@router.post("/meta-jobs")
def create_job(
    req: JobCreateRequest,
    background: BackgroundTasks,
    admin: dict = Depends(_ingest),
    sys_conn=Depends(get_sys_conn),
    opener=Depends(get_opener),
    conn_factory=Depends(get_sys_conn_factory),
    llm=Depends(get_llm),
):
    """发起提取任务并立即返回（任务在后台跑，前端轮询状态）。

    先落 pending 再返回，然后才排后台执行：这样「任务已创建」这个事实
    一定先于任何执行结果存在，前端不会看到一条不存在的任务。
    """
    job = jobs.create_job(
        sys_conn,
        datasource_id=req.datasource_id,
        domain_id=req.domain_id,
        created_by=admin["admin_id"],
        tables=req.tables,
    )
    record_admin_op(
        sys_conn,
        admin_id=admin["admin_id"],
        admin_role=admin["role"],
        action=ACTION_META_JOB_CREATE,
        target=str(job["id"]),
        detail={
            "datasource_id": req.datasource_id,
            "domain_id": req.domain_id,
            "table_count": len(req.tables),
        },
    )
    background.add_task(
        _run_job_in_background, job["id"],
        conn_factory=conn_factory, llm=llm, opener=opener,
    )
    return job


@router.get("/meta-jobs")
def list_jobs(
    datasource_id: int | None = None,
    status: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    admin: dict = Depends(_read),
    sys_conn=Depends(get_sys_conn),
):
    return jobs.list_jobs(
        sys_conn, datasource_id=datasource_id, status=status, limit=limit, offset=offset
    )


@router.get("/meta-jobs/{job_id}")
def get_job(
    job_id: int,
    admin: dict = Depends(_read),
    sys_conn=Depends(get_sys_conn),
):
    """任务状态（前端轮询用）。`finished` 为真就不必再轮询了。"""
    return jobs.get_job(sys_conn, job_id)


# ---------------------------------------------------------------- 提案


@router.get("/meta-proposals")
def list_proposals(
    status: str | None = None,
    kind: str | None = None,
    datasource_id: int | None = None,
    job_id: int | None = None,
    limit: int = Query(default=50, ge=1, le=proposals.MAX_LIST),
    offset: int = Query(default=0, ge=0),
    admin: dict = Depends(_read),
    sys_conn=Depends(get_sys_conn),
):
    """提案清单（默认待审批优先）。发起方与审批方都能看，否则没法交接。"""
    return proposals.list_proposals(
        sys_conn, status=status, kind=kind, datasource_id=datasource_id,
        job_id=job_id, limit=limit, offset=offset,
    )


@router.get("/meta-proposals/counts")
def count_proposals(
    datasource_id: int | None = None,
    admin: dict = Depends(_read),
    sys_conn=Depends(get_sys_conn),
):
    """按状态计数（导航角标 / 工作台待办）。三个状态一定都有键，缺的补 0。"""
    return proposals.count_by_status(sys_conn, datasource_id=datasource_id)


@router.get("/meta-proposals/{proposal_id}")
def get_proposal(
    proposal_id: int,
    admin: dict = Depends(_read),
    sys_conn=Depends(get_sys_conn),
):
    return proposals.get_proposal(sys_conn, proposal_id)


@router.get("/meta-proposals/{proposal_id}/ddl-preview")
def preview_ddl(
    proposal_id: int,
    admin: dict = Depends(_approve),
    sys_conn=Depends(get_sys_conn),
):
    """建表提案：AI 写的 DDL 草案 vs 服务端会执行的语句。

    这是给审批人看的对照——「AI 写的 SQL 不执行」这条规矩得让人看得见，
    否则它只是文档里的一句话。
    """
    row = proposals.get_proposal(sys_conn, proposal_id)
    return design.draft_ddl(proposals.effective_payload(row))


@router.put("/meta-proposals/{proposal_id}")
def edit_proposal(
    proposal_id: int,
    req: ProposalEditRequest,
    admin: dict = Depends(_approve),
    sys_conn=Depends(get_sys_conn),
):
    """管理员改提案（人的判断高于模型）。只在待审批时可改。"""
    item = proposals.edit_proposal(sys_conn, proposal_id, req.payload)
    record_admin_op(
        sys_conn,
        admin_id=admin["admin_id"],
        admin_role=admin["role"],
        action=ACTION_META_PROPOSAL_EDIT,
        target=str(proposal_id),
        detail={"kind": item.get("kind"), "table": item.get("target_table")},
    )
    return item


@router.post("/meta-proposals/{proposal_id}/approve")
def approve_proposal(
    proposal_id: int,
    admin: dict = Depends(_approve),
    sys_conn=Depends(get_sys_conn),
    opener=Depends(get_opener),
):
    """采纳并生效——**唯一**会让 AI 结果影响问数的入口。

    生效失败时提案仍是 pending（服务层整体回滚），返回 422 + 中文原因。
    """
    summary = apply_proposal(
        sys_conn, proposal_id, reviewer_id=admin["admin_id"], opener=opener
    )
    record_admin_op(
        sys_conn,
        admin_id=admin["admin_id"],
        admin_role=admin["role"],
        action=ACTION_META_PROPOSAL_APPROVE,
        target=str(proposal_id),
        detail={
            "kind": summary.get("kind"),
            "table": summary.get("target_table"),
            "counts": summary.get("counts"),
            "dropped": summary.get("dropped_columns"),
        },
    )
    return summary


@router.post("/meta-proposals/{proposal_id}/reject")
def reject_proposal(
    proposal_id: int,
    req: ProposalRejectRequest,
    admin: dict = Depends(_approve),
    sys_conn=Depends(get_sys_conn),
):
    """驳回（理由必填）。驳回不改语义层，所以不需要 opener。"""
    item = proposals.reject_proposal(
        sys_conn, proposal_id, reviewer_id=admin["admin_id"], reason=req.reason
    )
    record_admin_op(
        sys_conn,
        admin_id=admin["admin_id"],
        admin_role=admin["role"],
        action=ACTION_META_PROPOSAL_REJECT,
        target=str(proposal_id),
        # 理由取请求里的原文，而不是回读那一行：审计要记的是管理员**填了什么**，
        # 回读万一读不到（连接、权限、并发），审计里就会出现一条「理由为空的驳回」
        detail={"reason": req.reason.strip(), "table": item.get("target_table")},
    )
    return item


# ---------------------------------------------------------------- 首传建表设计


@router.post("/table-designs")
def create_table_design(
    req: TableDesignRequest,
    admin: dict = Depends(_ingest),
    sys_conn=Depends(get_sys_conn),
    llm=Depends(get_llm),
):
    """首传文件 → AI 建表设计提案（pending，需审批后才建表）。

    这一步**不建表、不写语义层**：AI 出的表名/列/DDL 全是候选，
    管理员在审批页改完再采纳。DDL 草案也只存着给人看——真正执行的语句
    由 `app.meta.design` 按校验过的列清单重建。
    """
    payload = llm.propose_table_design(
        req.headers, req.sample_rows, domain_hint=req.domain_hint
    )
    if not payload:
        raise MetaError("AI 未能根据该文件给出建表设计，请检查表头是否包含列名行")

    table_name = str(payload.get("table_name") or "").strip()
    if not table_name:
        raise MetaError("AI 未给出表名，无法生成建表提案")

    proposal = proposals.create_proposal(
        sys_conn,
        kind=KIND_TABLE_DESIGN,
        target_table=table_name,
        payload=payload,
        datasource_id=req.datasource_id,
        domain_id=req.domain_id,
        confidence=payload.get("confidence"),
    )
    if proposal is None:
        raise MetaError(f"表 {table_name} 已有待审批的建表提案，请先在提案列表处理")

    record_admin_op(
        sys_conn,
        admin_id=admin["admin_id"],
        admin_role=admin["role"],
        action=ACTION_META_DESIGN_CREATE,
        target=table_name,
        detail={"datasource_id": req.datasource_id, "headers": len(req.headers)},
    )
    return proposal


def register_error_handlers(app) -> None:
    """元数据管线错误 → HTTP：状态码与中文提示都由服务层给出。"""

    @app.exception_handler(MetaError)
    async def _meta_error(request, exc: MetaError):  # noqa: ANN001
        return error_response(request, exc.status, exc.detail)
