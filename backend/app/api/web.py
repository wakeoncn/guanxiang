"""Web 问数接口 `/api/web/*`（业务用户）。

职责边界：
  - 只做协议适配、归属判断、配额与后台任务调度；
  - SQL 执行走 `run_analysis_query` / `run_filter_query`，分析走 `web_agent`；
  - 身份**只**来自 Cookie（见 `app.web_security.get_web_identity`）。

归属：所有线程/任务查询都带 `user_id`，他人资源统一 404（不泄露是否存在）。
后台任务：`BackgroundTasks` 单进程执行，`claim_ask` 原子抢占 + 心跳，
异常一律落 `failed`，不留永久 running。
"""

from __future__ import annotations

import json
import logging
import queue
import time
from datetime import datetime

import config
import pymysql
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator

from app import llm_config
from app.analysis.filter import run_filter_query
from app.analysis.service import AnalysisPermissionError, load_domain_schema
from app.datasource import registry
from app.datasource.routing import QuerySourceNotConfigured, open_business_conn
from app.datasource.sqlite import SqlitePathError
from app.db import connect_sys
from app.deps import get_sales_conn, get_sys_conn
from app.domain.service import has_domain_perm, load_user_domains
from app.errors import error_response, generate_error_code, public_error
from app.llm import DEFAULT_LLM_TIMEOUT, default_client
from app.llm_config import LLMNotConfigured
from app.memory import service as memory_service
from app.memory.inject import (
    safe_load_memory_context,
    safe_load_memory_context_multi,
)
from app.ratelimit import RateLimiter
from app.schemas import FilterQueryRequest
from app.web_agent import depths, store
from app.web_agent.events import broker
from app.web_agent.prompts import LAYOUT_SYSTEM, chart_manifest
from app.web_agent.report import build_report, normalize_fragment, unreferenced_charts
from app.web_agent.runner import AgentError, run_analysis
from app.web_agent.tools import DomainScope
from app.web_security import get_web_identity, require_same_origin

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/web", tags=["web"])

MAX_THREADS = 50
MAX_CONCURRENT_PER_USER = 2
MAX_CONCURRENT_GLOBAL = 4
MAX_ASKS_PER_DAY = 50
# 一个线程覆盖的数据域上限；超过后提示词目录与分析步数都不划算。
MAX_DOMAINS_PER_THREAD = 4

# 提问频率（按用户）；每日总量与并发数走数据库计数（多进程下仍准确）
_ask_limiter = RateLimiter(config.WEB_ASK_LIMIT, config.WEB_ASK_WINDOW_SECONDS)
_filter_limiter = RateLimiter(30, 60)
_report_limiter = RateLimiter(60, 60)
_retry_limiter = RateLimiter(10, 600)

# SSE 心跳间隔：代理/浏览器在没有数据时会断流，定时发注释行保活
SSE_PING_SECONDS = 15
TERMINAL_STATUSES = ("done", "failed")
TERMINAL_EVENTS = ("done", "failed")


class CreateThreadRequest(BaseModel):
    # 旧客户端只传 domain_id；新客户端传 domain_ids（首个即主域）。
    domain_id: int | None = Field(None, gt=0, description="数据域 id（旧字段）")
    domain_ids: list[int] | None = Field(
        None, description="数据域 id 列表，最多 4 个"
    )
    question: str = Field(..., min_length=1, max_length=2000, description="自然语言问题")
    depth: str | None = Field(
        None, max_length=32, description="思考深度：fast/cross_domain/multi_domain/extended/maximum"
    )

    @field_validator("question")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        text = (value or "").strip()
        if not text:
            raise ValueError("问题不能为空")
        return text


class AskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=2000, description="追问内容")
    depth: str | None = Field(
        None, max_length=32, description="追问可改档；省略则沿用线程深度"
    )

    @field_validator("question")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        text = (value or "").strip()
        if not text:
            raise ValueError("问题不能为空")
        return text


def _check_ask_quota(conn, user_id: int) -> None:
    if not _ask_limiter.allow(f"user:{user_id}"):
        raise HTTPException(status_code=429, detail="提问过于频繁，请稍后再试")
    if store.count_today_asks(conn, user_id=user_id) >= MAX_ASKS_PER_DAY:
        raise HTTPException(status_code=429, detail="今日提问次数已达上限，请明天再试")
    if store.count_active_asks(conn, user_id=user_id) >= MAX_CONCURRENT_PER_USER:
        raise HTTPException(status_code=409, detail="你还有分析正在运行，请等它完成")
    if store.count_active_asks(conn) >= MAX_CONCURRENT_GLOBAL:
        raise HTTPException(status_code=409, detail="当前分析任务较多，请稍后再试")


def _require_llm(sys_conn) -> None:
    llm_config.require_default(sys_conn)


def _resolve_domain_ids(req: CreateThreadRequest) -> list[int]:
    """归一化数据域列表：去重保序、正整数、1..4 个；首个即主域。

    校验放在端点内并抛字符串 detail：前端把 422 的 detail 直接展示，
    Pydantic 的列表形错误对业务用户没有意义。
    """
    raw: list[int] = []
    if req.domain_id is not None:
        raw.append(int(req.domain_id))
    raw.extend(int(value) for value in req.domain_ids or [])
    ordered = list(dict.fromkeys(raw))
    if not ordered:
        raise HTTPException(status_code=422, detail="请选择数据域")
    if any(value <= 0 for value in ordered):
        raise HTTPException(status_code=422, detail="数据域不合法")
    if len(ordered) > MAX_DOMAINS_PER_THREAD:
        raise HTTPException(
            status_code=422,
            detail=f"一次最多选择 {MAX_DOMAINS_PER_THREAD} 个数据域",
        )
    return ordered


def _require_domain_perms(sys_conn, user_id: int, domain_ids: list[int]) -> None:
    for domain_id in domain_ids:
        if not has_domain_perm(sys_conn, user_id, domain_id):
            raise HTTPException(status_code=403, detail="你无此数据域权限")


def _thread_payload(row: dict, names: dict[int, str] | None = None) -> dict:
    """线程响应：解码域名列表，去掉裸 JSON 字段；需要时补域名。"""
    data = dict(row)
    domain_ids = store.thread_domain_ids(data)
    data.pop("domain_ids_json", None)
    data["domain_ids"] = domain_ids
    data["depth"] = depths.load_depth(
        data.get("depth"), domain_count=len(domain_ids)
    ).key
    if names is not None:
        data["domains"] = [
            {
                "id": domain_id,
                "domain_name": names.get(domain_id) or f"数据域 {domain_id}",
            }
            for domain_id in domain_ids
        ]
    return data


def _resolve_depth(value: str | None, domain_count: int) -> depths.DepthPreset:
    """解析显式档位；省略/空串按域数自动取档，非法值 422 中文说明。"""
    try:
        return depths.parse_depth(value, domain_count=domain_count)
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"思考深度不合法，请选择：{depths.depth_labels()}",
        ) from exc


# --------------------------------------------------------------------------- #
# 身份与元数据
# --------------------------------------------------------------------------- #


@router.get("/me")
def web_me(identity: dict = Depends(get_web_identity), sys_conn=Depends(get_sys_conn)) -> dict:
    domains = load_user_domains(sys_conn, identity["user_id"])
    return {
        "user_id": identity["user_id"],
        "name": identity.get("name") or "",
        "domain_count": len(domains),
    }


@router.get("/domains")
def web_domains(
    identity: dict = Depends(get_web_identity), sys_conn=Depends(get_sys_conn)
) -> dict:
    return {"items": load_user_domains(sys_conn, identity["user_id"])}


@router.get("/schema")
def web_schema(
    domain_id: int,
    identity: dict = Depends(get_web_identity),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    return load_domain_schema(
        sys_conn,
        user_id=identity["user_id"],
        domain_id=domain_id,
        is_admin=False,
    )


# --------------------------------------------------------------------------- #
# 线程与任务
# --------------------------------------------------------------------------- #


@router.post(
    "/threads",
    status_code=202,
    dependencies=[Depends(require_same_origin)],
)
def create_thread(
    req: CreateThreadRequest,
    background: BackgroundTasks,
    identity: dict = Depends(get_web_identity),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    user_id = identity["user_id"]
    domain_ids = _resolve_domain_ids(req)
    depth = _resolve_depth(req.depth, len(domain_ids))
    _require_domain_perms(sys_conn, user_id, domain_ids)
    _require_llm(sys_conn)
    _check_ask_quota(sys_conn, user_id)

    thread_id = store.create_thread(
        sys_conn,
        user_id=user_id,
        domain_id=domain_ids[0],
        domain_ids=domain_ids,
        title=req.question[:60],
        depth=depth.key,
    )
    ask = store.create_ask(
        sys_conn,
        thread_id=thread_id,
        user_id=user_id,
        question=req.question,
        depth=depth.key,
    )
    memory_service.record_question_observations(
        sys_conn,
        user_id=user_id,
        domain_ids=domain_ids,
        thread_id=thread_id,
        ask_id=ask["id"],
        question=req.question,
    )
    background.add_task(_run_ask_job, ask["id"])
    return {"thread_id": thread_id, "ask": ask}


@router.get("/threads")
def list_threads(
    limit: int = Query(default=MAX_THREADS, ge=1, le=100),
    identity: dict = Depends(get_web_identity),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    rows = store.list_threads(
        sys_conn, user_id=identity["user_id"], limit=limit
    )
    return {"items": [_thread_payload(row) for row in rows]}


@router.get("/threads/{thread_id}")
def thread_detail(
    thread_id: int,
    identity: dict = Depends(get_web_identity),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    thread = store.get_thread(
        sys_conn, thread_id=thread_id, user_id=identity["user_id"]
    )
    if not thread:
        raise HTTPException(status_code=404, detail="线程不存在")
    names = {
        int(item["id"]): item.get("domain_name") or ""
        for item in load_user_domains(sys_conn, identity["user_id"])
    }
    return {
        "thread": _thread_payload(thread, names),
        "asks": store.list_asks(
            sys_conn, thread_id=thread_id, user_id=identity["user_id"]
        ),
    }


@router.post(
    "/threads/{thread_id}/asks",
    status_code=202,
    dependencies=[Depends(require_same_origin)],
)
def create_ask(
    thread_id: int,
    req: AskRequest,
    background: BackgroundTasks,
    identity: dict = Depends(get_web_identity),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    user_id = identity["user_id"]
    thread = store.get_thread(sys_conn, thread_id=thread_id, user_id=user_id)
    if not thread:
        raise HTTPException(status_code=404, detail="线程不存在")
    domain_ids = store.thread_domain_ids(thread)
    explicit_depth = bool(str(req.depth or "").strip())
    if explicit_depth:
        depth = _resolve_depth(req.depth, len(domain_ids)).key
    else:
        depth = store.thread_depth(thread, len(domain_ids))
    _require_domain_perms(sys_conn, user_id, domain_ids)
    _require_llm(sys_conn)
    if store.has_active_ask(sys_conn, thread_id=thread_id):
        raise HTTPException(status_code=409, detail="本线程还有分析未完成，请稍等")
    _check_ask_quota(sys_conn, user_id)

    if explicit_depth:
        store.set_thread_depth(
            sys_conn, thread_id=thread_id, user_id=user_id, depth=depth
        )
    ask = store.create_ask(
        sys_conn,
        thread_id=thread_id,
        user_id=user_id,
        question=req.question,
        depth=depth,
    )
    memory_service.record_question_observations(
        sys_conn,
        user_id=user_id,
        domain_ids=domain_ids,
        thread_id=thread_id,
        ask_id=ask["id"],
        question=req.question,
    )
    background.add_task(_run_ask_job, ask["id"])
    return {"thread_id": thread_id, "ask": ask}


@router.delete(
    "/threads/{thread_id}",
    dependencies=[Depends(require_same_origin)],
)
def delete_thread(
    thread_id: int,
    identity: dict = Depends(get_web_identity),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    thread = store.get_thread(
        sys_conn, thread_id=thread_id, user_id=identity["user_id"]
    )
    if not thread:
        raise HTTPException(status_code=404, detail="线程不存在")
    if store.has_active_ask(sys_conn, thread_id=thread_id):
        raise HTTPException(status_code=409, detail="线程还有分析未完成，暂时不能删除")
    if not store.delete_thread(
        sys_conn, thread_id=thread_id, user_id=identity["user_id"]
    ):
        raise HTTPException(status_code=404, detail="线程不存在")
    return {"deleted": True}


# --------------------------------------------------------------------------- #
# 任务状态与报告
# --------------------------------------------------------------------------- #


def _json_load(raw, default):
    if not raw:
        return default
    if isinstance(raw, (list, dict)):
        return raw
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


def _ask_payload(row: dict) -> dict:
    return {
        "id": row["id"],
        "thread_id": row["thread_id"],
        "seq": row["seq"],
        "question": row["question"],
        "depth": depths.load_depth(row.get("depth"), domain_count=1).key,
        "status": row["status"],
        "stage": row.get("stage"),
        "answer_md": row.get("answer_md"),
        "charts": _json_load(row.get("charts_json"), []),
        "steps": _json_load(row.get("steps_json"), []),
        "warnings": _json_load(row.get("warnings_json"), []),
        "error": row.get("error_message"),
        "report_ready": bool(row.get("report_ready")),
        "cost_ms": row.get("cost_ms"),
        "prompt_tokens": row.get("prompt_tokens"),
        "completion_tokens": row.get("completion_tokens"),
        "created_at": row.get("created_at"),
        "finished_at": row.get("finished_at"),
    }


@router.get("/asks/{ask_id}")
def ask_status(
    ask_id: int,
    identity: dict = Depends(get_web_identity),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    row = store.get_ask(sys_conn, ask_id=ask_id, user_id=identity["user_id"])
    if not row:
        raise HTTPException(status_code=404, detail="任务不存在")
    return _ask_payload(row)


@router.post(
    "/asks/{ask_id}/retry",
    status_code=202,
    dependencies=[Depends(require_same_origin)],
)
def retry_ask(
    ask_id: int,
    background: BackgroundTasks,
    identity: dict = Depends(get_web_identity),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    """手动重试：失败任务重跑分析；简化版式报告只重跑版式。"""
    user_id = identity["user_id"]
    if not _retry_limiter.allow(f"user:{user_id}"):
        raise HTTPException(status_code=429, detail="重试过于频繁，请稍后再试")
    row = store.get_ask(sys_conn, ask_id=ask_id, user_id=user_id)
    if not row:
        raise HTTPException(status_code=404, detail="任务不存在")

    status = row.get("status")
    if status in ("pending", "running"):
        raise HTTPException(status_code=409, detail="分析仍在进行中，请等它完成")

    if status == "failed":
        _require_llm(sys_conn)
        if store.count_active_asks(sys_conn, user_id=user_id) >= MAX_CONCURRENT_PER_USER:
            raise HTTPException(status_code=409, detail="你还有分析正在运行，请等它完成")
        if not store.reset_failed_ask(sys_conn, ask_id=ask_id, user_id=user_id):
            raise HTTPException(status_code=409, detail="任务状态已变化，请刷新后再试")
        background.add_task(_run_ask_job, ask_id)
        return {"mode": "analysis", "ask_id": ask_id}

    warnings = _json_load(row.get("warnings_json"), [])
    has_fallback = any(
        isinstance(item, dict) and item.get("code") == "LAYOUT_FALLBACK"
        for item in warnings
    )
    if status != "done" or not has_fallback:
        raise HTTPException(status_code=409, detail="当前报告无需重试")
    _require_llm(sys_conn)
    if not store.reset_for_layout(sys_conn, ask_id=ask_id, user_id=user_id):
        raise HTTPException(status_code=409, detail="任务状态已变化，请刷新后再试")
    background.add_task(_run_layout_job, ask_id)
    return {"mode": "layout", "ask_id": ask_id}


def _sse_frame(event: dict) -> str:
    return (
        f"event: {event.get('type') or 'message'}\n"
        f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"
    )


def _snapshot_event(row: dict) -> dict:
    return {
        "type": "snapshot",
        "id": row["id"],
        "status": row["status"],
        "stage": row.get("stage"),
        "depth": depths.load_depth(row.get("depth"), domain_count=1).key,
        "answer_md": row.get("answer_md"),
        "steps": _json_load(row.get("steps_json"), []),
        "charts": _json_load(row.get("charts_json"), []),
        "warnings": _json_load(row.get("warnings_json"), []),
        "error": row.get("error_message"),
        "report_ready": bool(row.get("report_ready")),
    }


def _sse_stream(
    inbox: queue.Queue,
    snapshot: dict,
    status: str,
    *,
    wait_seconds: float = SSE_PING_SECONDS,
):
    """先发数据库快照，再转发实时事件；完成/失败后立即收尾。"""
    yield _sse_frame(snapshot)
    if status in TERMINAL_STATUSES:
        return
    while True:
        try:
            event = inbox.get(timeout=wait_seconds)
        except queue.Empty:
            yield ": ping\n\n"
            continue
        yield _sse_frame(event)
        if event.get("type") in TERMINAL_EVENTS:
            return


@router.get("/asks/{ask_id}/events")
def ask_events(
    ask_id: int,
    identity: dict = Depends(get_web_identity),
    sys_conn=Depends(get_sys_conn),
) -> StreamingResponse:
    """实时进度（SSE）。先订阅再读快照，避免两步之间漏掉事件。"""
    inbox = broker.open_subscription(ask_id)
    try:
        row = store.get_ask(sys_conn, ask_id=ask_id, user_id=identity["user_id"])
    except Exception:
        broker.close_subscription(ask_id, inbox)
        raise
    if not row:
        broker.close_subscription(ask_id, inbox)
        raise HTTPException(status_code=404, detail="任务不存在")

    snapshot = _snapshot_event(row)
    status = str(row.get("status") or "")

    def _generate():
        try:
            yield from _sse_stream(inbox, snapshot, status)
        finally:
            broker.close_subscription(ask_id, inbox)

    return StreamingResponse(
        _generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/asks/{ask_id}/report")
def ask_report(
    ask_id: int,
    download: int = Query(default=0, ge=0, le=1),
    identity: dict = Depends(get_web_identity),
    sys_conn=Depends(get_sys_conn),
) -> Response:
    if not _report_limiter.allow(f"user:{identity['user_id']}"):
        raise HTTPException(status_code=429, detail="报告读取过于频繁，请稍后再试")
    row = store.get_ask(sys_conn, ask_id=ask_id, user_id=identity["user_id"])
    if not row:
        raise HTTPException(status_code=404, detail="任务不存在")
    report_row = store.get_ask_report(
        sys_conn, ask_id=ask_id, user_id=identity["user_id"]
    )
    if not report_row:
        raise HTTPException(status_code=409, detail="报告尚未生成，请稍后再试")

    charts = _json_load(row.get("charts_json"), [])
    finished = row.get("finished_at")
    generated_at = finished if isinstance(finished, datetime) else None
    page = build_report(
        question=row.get("question") or "观象问数报告",
        answer_md=row.get("answer_md") or "",
        charts=charts,
        fragment=report_row.get("report_fragment"),
        generated_at=generated_at,
    )

    headers = {
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "X-Frame-Options": "DENY",
    }
    if download:
        headers["Content-Disposition"] = (
            f'attachment; filename="ask-{ask_id}.html"; '
            f"filename*=UTF-8''%E8%A7%82%E8%B1%A1%E9%97%AE%E6%95%B0-{ask_id}.html"
        )
    return Response(
        content=page,
        media_type="text/html; charset=utf-8",
        headers=headers,
    )


# --------------------------------------------------------------------------- #
# 快速查询（维度筛选，不写 SQL）
# --------------------------------------------------------------------------- #


@router.post(
    "/filter-query",
    dependencies=[Depends(require_same_origin)],
)
def web_filter_query(
    req: FilterQueryRequest,
    identity: dict = Depends(get_web_identity),
    sys_conn=Depends(get_sys_conn),
    sales_conn=Depends(get_sales_conn),
) -> dict:
    user_id = identity["user_id"]
    if not _filter_limiter.allow(f"user:{user_id}"):
        raise HTTPException(status_code=429, detail="查询过于频繁，请稍后再试")
    return run_filter_query(
        sys_conn,
        sales_conn,
        user_id=user_id,
        domain_id=req.domain_id,
        table=req.table,
        columns=req.columns,
        filters=[item.model_dump() for item in req.filters],
        limit=req.limit,
        offset=req.offset,
        year_months=req.year_months,
        purpose=req.purpose or "web_filter",
        is_admin=False,
        api_key_id=None,
    )


# --------------------------------------------------------------------------- #
# 后台任务
# --------------------------------------------------------------------------- #


def _load_ask_for_worker(conn, ask_id: int) -> dict | None:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, thread_id, user_id, seq, question, depth, status, stage, answer_md, "
            "charts_json, steps_json, context_json, report_fragment, warnings_json, "
            "error_message, report_ready, cost_ms, prompt_tokens, completion_tokens "
            "FROM sys_web_ask WHERE id = %s",
            (int(ask_id),),
        )
        return cur.fetchone()


def _load_history(conn, *, thread_id: int, seq: int) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT question, answer_md, context_json FROM sys_web_ask "
            "WHERE thread_id = %s AND seq < %s AND status = 'done' "
            "ORDER BY seq DESC LIMIT 3",
            (int(thread_id), int(seq)),
        )
        rows = cur.fetchall() or []
    history = []
    for row in reversed(rows):
        context = _json_load(row.get("context_json"), {})
        queries = context.get("queries") if isinstance(context, dict) else None
        history.append({
            "question": row.get("question") or "",
            "answer_md": row.get("answer_md") or "",
            "queries": queries or [],
        })
    return history


def _layout_prompt(
    question: str,
    answer_md: str,
    charts: list[dict],
    warnings: list[dict],
    memory_block: str | None = None,
) -> str:
    warning_text = "；".join(
        str(item.get("message") or "") for item in warnings
    ) or "无"
    memory_part = f"{memory_block.strip()}\n\n" if memory_block else ""
    return (
        f"## 用户问题\n{question}\n\n"
        f"{memory_part}"
        f"## 分析结论（数字不要改动）\n{answer_md}\n\n"
        f"## 图表清单（共 {len(charts)} 张，数值由平台注入）\n"
        f"{chart_manifest(charts)}\n\n"
        f"## 系统校验告警\n{warning_text}\n\n"
        "## 现在请排版\n"
        "只输出 HTML 片段；每张图用一次对应的 data-chart 占位；不要写数字以外的改算。"
    )


LAYOUT_FALLBACK_WARNING = {
    "code": "LAYOUT_FALLBACK",
    "message": "版式生成失败，已使用简化版式；可点击「重新生成版式」再试一次",
}


def _generate_fragment(llm, *, question: str, answer_md: str, charts: list[dict],
                       warnings: list[dict],
                       memory_block: str | None = None) -> tuple[str, list[dict]]:
    """第二次 LLM 只负责版式；失败时返回空片段，由报告壳回落。

    `timeout` 是空闲超时（两次数据块之间的等待），配合 `stream=True`
    只要模型持续输出就不会被整段等待掐断。
    """
    if not answer_md:
        return "", []
    try:
        reply = llm.complete(
            [
                {"role": "system", "content": LAYOUT_SYSTEM},
                {"role": "user", "content": _layout_prompt(
                    question, answer_md, charts, warnings,
                    memory_block=memory_block,
                )},
            ],
            temperature=0.3,
            max_tokens=8192,
            timeout=DEFAULT_LLM_TIMEOUT,
            stream=True,
        )
    except Exception as exc:  # noqa: BLE001 —— 版式失败不该让整轮分析失败
        logger.warning("版式生成失败，使用简化版式：%s", type(exc).__name__)
        return "", [dict(LAYOUT_FALLBACK_WARNING)]

    raw = (reply.text or "").strip()
    fragment = normalize_fragment(raw, charts)
    warnings_out: list[dict] = []
    if not fragment:
        warnings_out.append(dict(LAYOUT_FALLBACK_WARNING))
        return "", warnings_out
    for chart_id in unreferenced_charts(fragment, charts):
        warnings_out.append({
            "code": "CHART_MISSING",
            "message": f"图表 {chart_id} 未在报告中展示",
        })
    return fragment, warnings_out


def _run_ask_job(ask_id: int) -> None:
    """后台执行一轮分析；任何异常都落 failed，不留 running。

    进度是双通道：实时事件走进程内总线（SSE），同时把步骤与半成品结论
    节流落库，断线重连或换设备也能看到当前进度。
    """
    sys_conn = connect_sys()
    opened_conns: list = []
    live_steps: list[dict] = []
    live_text = ""
    last_text_persist = 0.0

    def _set_stage(stage: str) -> None:
        store.update_stage(sys_conn, ask_id=ask_id, stage=stage)
        broker.publish(ask_id, {"type": "stage", "stage": stage})

    def _persist(**fields) -> None:
        try:
            store.update_progress(sys_conn, ask_id=ask_id, **fields)
        except Exception:  # noqa: BLE001 —— 进度写不进去不该中断分析
            logger.warning("任务进度落库失败：ask=%s", ask_id, exc_info=True)

    def _on_event(event: dict) -> None:
        nonlocal live_text, last_text_persist
        broker.publish(ask_id, event)
        kind = event.get("type")
        if kind == "step" and isinstance(event.get("step"), dict):
            live_steps.append(event["step"])
            _persist(steps=live_steps)
        elif kind == "text":
            live_text = str(event.get("text") or "")
            now = time.monotonic()
            if now - last_text_persist >= 0.5:
                last_text_persist = now
                _persist(answer_md=live_text)

    def _partial() -> dict:
        return {
            "answer_md": live_text or None,
            "steps": live_steps or None,
        }

    try:
        if not store.claim_ask(sys_conn, ask_id=ask_id):
            return
        ask = _load_ask_for_worker(sys_conn, ask_id)
        if not ask:
            return
        thread = store.get_thread(
            sys_conn, thread_id=ask["thread_id"], user_id=ask["user_id"]
        )
        if not thread:
            store.fail_ask(sys_conn, ask_id=ask_id, message="线程不存在")
            return

        domain_ids = store.thread_domain_ids(thread)
        preset = depths.load_depth(ask.get("depth"), domain_count=len(domain_ids))
        # 取数连接跟数据域走：不同域可以各自绑定不同的查询源。中途任何一域
        # 失败，已打开的连接都要在 finally 关闭，避免泄漏。
        scopes: list[DomainScope] = []
        names: dict[int, str] = {}
        for domain_id in domain_ids:
            schema = load_domain_schema(
                sys_conn,
                user_id=ask["user_id"],
                domain_id=domain_id,
                is_admin=False,
            )
            conn = open_business_conn(sys_conn, domain_id=domain_id)
            opened_conns.append(conn)
            # 以实际打开的连接为准（load_domain_schema 已按域给出；这里兜底）
            schema["dialect"] = getattr(conn, "driver", "mysql")
            scopes.append(DomainScope(
                domain_id=domain_id, schema=schema, conn=conn
            ))
            names[domain_id] = (
                (schema.get("domain") or {}).get("domain_name") or ""
            )
        llm = default_client(sys_conn)
        history = _load_history(
            sys_conn, thread_id=ask["thread_id"], seq=int(ask["seq"])
        )
        # 业务记忆只影响提示词；读取失败不阻断本轮分析。
        memory = (
            safe_load_memory_context(
                sys_conn, user_id=ask["user_id"], domain_id=domain_ids[0]
            )
            if len(domain_ids) == 1
            else safe_load_memory_context_multi(
                sys_conn, user_id=ask["user_id"],
                domain_ids=domain_ids, domain_names=names,
            )
        )

        _set_stage("querying")

        def _beat() -> None:
            store.heartbeat(sys_conn, ask_id=ask_id)

        result = run_analysis(
            llm,
            sys_conn=sys_conn,
            sales_conn=scopes[0].conn,
            user_id=ask["user_id"],
            domain_id=domain_ids[0],
            ask_id=ask_id,
            question=ask["question"],
            schema=scopes[0].schema,
            domains=scopes if len(scopes) > 1 else None,
            history=history,
            memory_block=memory.analysis_block,
            max_steps=preset.rounds,
            max_sql_calls=preset.max_sql_calls,
            on_step=_beat,
            on_event=_on_event,
        )

        _set_stage("reporting")
        fragment, layout_warnings = _generate_fragment(
            llm,
            question=ask["question"],
            answer_md=result.answer_md,
            charts=result.charts,
            warnings=result.warnings,
            memory_block=memory.layout_block,
        )
        warnings = list(result.warnings) + layout_warnings
        store.finish_ask(
            sys_conn,
            ask_id=ask_id,
            answer_md=result.answer_md,
            charts=result.charts,
            steps=result.steps,
            context=result.context,
            report_fragment=fragment,
            warnings=warnings,
            cost_ms=result.cost_ms,
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
        )
        memory_service.record_answer_excerpt(
            sys_conn, ask_id=ask_id, answer_md=result.answer_md
        )
        broker.publish(ask_id, {"type": "done", "report_ready": True})
    except AgentError as exc:
        _fail(sys_conn, ask_id, str(exc), _partial())
    except AnalysisPermissionError as exc:
        _fail(sys_conn, ask_id, str(exc) or "你无此数据域权限", _partial())
    except QuerySourceNotConfigured as exc:
        _fail(sys_conn, ask_id, exc.detail, _partial())
    except (registry.DatasourceError, SqlitePathError, pymysql.err.MySQLError) as exc:
        # 数据源类故障（连不上 / 文件不存在 / 库报错）必须说清是哪一类问题：
        # 兜底文案会把「网络不通」和「程序缺陷」混成一句，管理员无从下手（约束 17）。
        code = generate_error_code()
        reason = _datasource_reason(exc)
        logger.exception("Web 分析任务数据源异常：ask=%s code=%s", ask_id, code)
        _fail(
            sys_conn,
            ask_id,
            public_error(code, f"数据源访问失败：{reason}"),
            _partial(),
        )
    except Exception:  # noqa: BLE001 —— 后台任务必须自己兜底
        logger.exception("Web 分析任务失败：ask=%s", ask_id)
        _fail(
            sys_conn,
            ask_id,
            "分析失败，请稍后重试；若持续失败请联系管理员",
            _partial(),
        )
    finally:
        for conn in opened_conns:
            try:
                conn.close()
            except Exception:  # noqa: BLE001 —— 关闭失败不该影响任务状态
                logger.warning("关闭业务连接失败：ask=%s", ask_id, exc_info=True)
        sys_conn.close()


def _datasource_reason(exc: Exception) -> str:
    """数据源异常 → 一句可照着排查的中文结论（**不含主机、账号、密码**）。

    密码未配置与 SQLite 文件路径这两类有自己的中文说明，原样用；其余走
    `registry.check_hint`（按驱动错误码说话，不拼主机名）。
    """
    if isinstance(exc, (registry.DatasourceSecretMissingError, SqlitePathError)):
        return str(exc)
    return registry.check_hint(exc)


def _fail(conn, ask_id: int, message: str, partial: dict) -> None:
    """落 failed 并把失败推给在线的前端（离线者靠下次快照）。"""
    try:
        store.fail_ask(conn, ask_id=ask_id, message=message, **partial)
    except Exception:  # noqa: BLE001 —— 兜底落库失败也不能吞掉实时通知
        logger.warning("任务失败状态落库失败：ask=%s", ask_id, exc_info=True)
    memory_service.record_answer_excerpt(
        conn, ask_id=ask_id, answer_md=partial.get("answer_md")
    )
    broker.publish(ask_id, {"type": "failed", "error": message})


def _run_layout_job(ask_id: int) -> None:
    """只重跑版式：保留结论、图表与步骤；再失败就恢复原片段并说明。"""
    sys_conn = connect_sys()
    old_fragment = ""
    base_warnings: list[dict] = []
    try:
        ask = _load_ask_for_worker(sys_conn, ask_id)
        if not ask:
            return
        charts = _json_load(ask.get("charts_json"), [])
        warnings = _json_load(ask.get("warnings_json"), [])
        old_fragment = ask.get("report_fragment") or ""
        base_warnings = [
            item for item in warnings
            if not (isinstance(item, dict) and item.get("code") == "LAYOUT_FALLBACK")
        ]
        llm = default_client(sys_conn)
        memory_block = ""
        try:
            thread = store.get_thread(
                sys_conn, thread_id=ask["thread_id"], user_id=ask["user_id"]
            )
            if thread:
                domain_ids = store.thread_domain_ids(thread)
                if len(domain_ids) == 1:
                    memory_block = safe_load_memory_context(
                        sys_conn, user_id=ask["user_id"], domain_id=domain_ids[0]
                    ).layout_block
                else:
                    names = {
                        int(item["id"]): item.get("domain_name") or ""
                        for item in load_user_domains(sys_conn, ask["user_id"])
                    }
                    memory_block = safe_load_memory_context_multi(
                        sys_conn, user_id=ask["user_id"],
                        domain_ids=domain_ids, domain_names=names,
                    ).layout_block
        except Exception:  # noqa: BLE001 —— 记忆读取失败不能阻断版式重跑
            logger.warning("版式重跑读取业务记忆失败，已跳过（ask=%s）", ask_id)
        fragment, layout_warnings = _generate_fragment(
            llm,
            question=ask.get("question") or "",
            answer_md=ask.get("answer_md") or "",
            charts=charts,
            warnings=base_warnings,
            memory_block=memory_block or None,
        )
        store.update_report(
            sys_conn,
            ask_id=ask_id,
            fragment=fragment,
            warnings=base_warnings + layout_warnings,
        )
        broker.publish(ask_id, {"type": "done", "report_ready": bool(fragment)})
    except Exception:  # noqa: BLE001 —— 重跑版式失败不能让已有报告消失
        logger.exception("版式重跑失败：ask=%s", ask_id)
        try:
            store.update_report(
                sys_conn,
                ask_id=ask_id,
                fragment=old_fragment,
                warnings=base_warnings + [{
                    "code": "LAYOUT_RETRY_FAILED",
                    "message": "重新生成版式失败，仍使用简化版式；请稍后再试",
                }],
            )
        except Exception:  # noqa: BLE001
            logger.warning("版式重跑失败后恢复原片段失败：ask=%s", ask_id, exc_info=True)
        broker.publish(ask_id, {"type": "done", "report_ready": bool(old_fragment)})
    finally:
        sys_conn.close()


def register_error_handlers(app) -> None:
    @app.exception_handler(LLMNotConfigured)
    async def _llm_not_configured(request: Request, exc: LLMNotConfigured):  # noqa: ANN001
        return error_response(request, 503, exc.detail)
