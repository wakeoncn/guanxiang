"""分析查询接口（「数据库分析」技能的中间层）。

  GET  /api/analysis/domains  —— 当前用户有权限的数据域
  GET  /api/analysis/schema   —— 域内表/列/指标口径（写 SQL 前的权威元数据）
  POST /api/analysis/query    —— 执行只读分析 SQL（四层校验后执行）

鉴权：X-Api-Key（AI 工具）优先，缺失时回退 JWT/开发头
（见 app.deps.get_analysis_identity）。端点保持薄：业务在 app.analysis.service。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app import apikey
from app.analysis.filter import FilterQueryError, run_filter_query
from app.analysis.service import (
    AnalysisIdentityError,
    AnalysisPermissionError,
    AnalysisSqlError,
    load_domain_schema,
    run_analysis_query,
)
from app.deps import get_analysis_identity, get_sales_conn, get_sys_conn
from app.domain.service import DomainNotFoundError, load_user_domains
from app.errors import error_response
from app.ratelimit import RateLimiter, rate_limit
from app.schemas import AnalysisQueryRequest, FilterQueryRequest

router = APIRouter(prefix="/api/analysis", tags=["analysis"])

# IP 限流兜底（AI 网关后多用户可能共享同一出口 IP，故放宽）；用户级限流另算
_query_rate_limit = rate_limit(120, 60)
_schema_rate_limit = rate_limit(120, 60)
# 按绑定用户（API Key 身份）限制查询频率
_user_query_limiter = RateLimiter(30, 60)


def _user_id_of(identity: dict) -> int:
    """业务用户 id；纯管理员 JWT 缺少该身份时明确 401。"""
    uid = identity.get("user_id")
    if uid is None:
        raise HTTPException(status_code=401, detail="缺少业务用户身份")
    return uid


def _require_key_domain(identity: dict, domain_id: int) -> None:
    """API Key 级域收窄校验：Key 未被授权该域 → 403（只减不增）。"""
    if not apikey.domain_allowed(identity, domain_id):
        raise HTTPException(status_code=403, detail="该 API 密钥未授权访问此数据域")


@router.get("/domains")
def list_analysis_domains(
    identity: dict = Depends(get_analysis_identity),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    """当前用户有权限的数据域（第一级权限过滤；API Key 再按 domain_ids 收窄）。"""
    items = load_user_domains(sys_conn, _user_id_of(identity))
    allowed = identity.get("domain_ids")
    if allowed:
        allowed_set = set(allowed)
        items = [d for d in items if d.get("id") in allowed_set]
    return {"items": items}


@router.get("/schema", dependencies=[Depends(_schema_rate_limit)])
def analysis_schema(
    domain_id: int,
    table: str | None = None,
    identity: dict = Depends(get_analysis_identity),
    sys_conn=Depends(get_sys_conn),
) -> dict:
    """域内结构 + 指标口径；table 可选，用于单表查询。"""
    _require_key_domain(identity, domain_id)
    return load_domain_schema(
        sys_conn,
        user_id=_user_id_of(identity),
        domain_id=domain_id,
        table=table,
        is_admin=identity.get("admin_id") is not None,
    )


@router.post("/query", dependencies=[Depends(_query_rate_limit)])
def analysis_query(
    req: AnalysisQueryRequest,
    identity: dict = Depends(get_analysis_identity),
    sys_conn=Depends(get_sys_conn),
    sales_conn=Depends(get_sales_conn),
) -> dict:
    """执行只读分析 SQL：域权限 → 白名单 → 权限注入 → 只读执行。"""
    user_id = _user_id_of(identity)
    _require_key_domain(identity, req.domain_id)
    if not _user_query_limiter.allow(f"user:{user_id}"):
        raise HTTPException(status_code=429, detail="请求过于频繁，请稍后再试")
    result = run_analysis_query(
        sys_conn,
        sales_conn,
        user_id=user_id,
        domain_id=req.domain_id,
        sql=req.sql,
        year_months=req.year_months,
        purpose=req.purpose,
        is_admin=identity.get("admin_id") is not None,
        api_key_id=identity.get("api_key_id"),
    )
    key_id = identity.get("api_key_id")
    if key_id is not None:
        apikey.record_query_call(sys_conn, key_id)
    return result


@router.post("/filter-query", dependencies=[Depends(_query_rate_limit)])
def analysis_filter_query(
    req: FilterQueryRequest,
    identity: dict = Depends(get_analysis_identity),
    sys_conn=Depends(get_sys_conn),
    sales_conn=Depends(get_sales_conn),
) -> dict:
    """维度筛选式数据查询：调用方给表/列/筛选值，SQL 由服务端生成后走同一条防线。

    与 /query 的区别只在「谁写 SQL」；域权限、白名单、权限注入、审计一条不少，
    所以技能契约不受影响（这是新增端点，四个冻结端点未动）。
    """
    user_id = _user_id_of(identity)
    _require_key_domain(identity, req.domain_id)
    if not _user_query_limiter.allow(f"user:{user_id}"):
        raise HTTPException(status_code=429, detail="请求过于频繁，请稍后再试")
    result = run_filter_query(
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
        purpose=req.purpose,
        is_admin=identity.get("admin_id") is not None,
        api_key_id=identity.get("api_key_id"),
    )
    key_id = identity.get("api_key_id")
    if key_id is not None:
        apikey.record_query_call(sys_conn, key_id)
    return result


def register_error_handlers(app) -> None:
    mapping = {
        AnalysisPermissionError: 403,
        AnalysisIdentityError: 403,
        DomainNotFoundError: 404,
        # 筛选条件本身不成立（列未登记/值缺失/操作符未知）：是请求问题，不是系统错
        FilterQueryError: 422,
    }
    for exc_type, status in mapping.items():

        @app.exception_handler(exc_type)
        async def _handler(request, exc, status=status):  # noqa: ANN001, B023
            return error_response(request, status, str(exc))

    @app.exception_handler(AnalysisSqlError)
    async def _sql_error(request, exc):  # noqa: ANN001
        return error_response(request, 422, "；".join(exc.errors))
