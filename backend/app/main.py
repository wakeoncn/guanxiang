"""FastAPI 应用工厂（P3）。"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from starlette.exceptions import HTTPException as StarletteHTTPException

import pymysql

import config
from app.admin.perm_admin import PermAdminError
from app.api import (
    admin_accounts,
    admin_audit,
    admin_dashboard,
    admin_datasource,
    admin_llm,
    admin_memory,
    admin_meta,
    admin_perm,
    admin_users,
    analysis,
    apikey,
    approval,
    auth,
    domain,
    health,
    sponsor,
    upload,
    web,
    web_auth,
    web_memory,
)
from app.i18n import LanguageMiddleware
from app.errors import (
    RequestIdMiddleware,
    error_response,
    generate_error_code,
    is_mysql_connect_error,
    mysql_error_hint,
    public_error,
    sanitize,
    translate_validation_errors,
)
from app.llm import LLMError
from app.memory import scheduler as memory_scheduler
from app.memory.errors import MemoryError
from app.logging_conf import configure_logging

logger = logging.getLogger(__name__)


def _recover_stale_web_asks() -> None:
    """启动时回收没有心跳的 Web 提问（进程崩溃/重启后不会永远停在 running）。"""
    try:
        from app.db import connect_sys
        from app.web_agent import store
    except Exception:  # noqa: BLE001 —— 启动路径不能因可选模块失败而中断
        return
    try:
        conn = connect_sys()
    except Exception:  # noqa: BLE001 —— 库没起来时照常启动，等下一次重启再回收
        logger.warning("Web 任务回收：系统库不可达，跳过")
        return
    try:
        recovered = store.fail_stale(conn)
        if recovered:
            logger.warning("Web 任务回收：%s 个无心跳任务已标记失败", recovered)
    except Exception:  # noqa: BLE001 —— 迁移还没跑时表不存在
        logger.info("Web 任务回收：sys_web_ask 不可用")
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


@asynccontextmanager
async def _lifespan(app):  # noqa: ANN001, ARG001
    _recover_stale_web_asks()
    scheduler_task = memory_scheduler.start()
    try:
        yield
    finally:
        await memory_scheduler.stop(scheduler_task)


def _cors_origins() -> list[str]:
    # 本地默认放行管理端（5174）与 Web 问数端（5175）；开发时前端走 Vite 代理，
    # 这里是直连 /api 时的兜底。生产必须由 CORS_ORIGINS 显式配置。
    raw = os.getenv(
        "CORS_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5174,http://127.0.0.1:5175",
    )
    return [o.strip() for o in raw.split(",") if o.strip()]


def create_app() -> FastAPI:
    configure_logging()
    if not config.SESSION_SECRET:
        logger.warning(
            "开发模式：未配置 SESSION_SECRET（请求头身份回退已启用，生产必须配置）"
        )
    app = FastAPI(title="观象问数", version="0.1.0", lifespan=_lifespan)

    # 与凭据同源，禁用通配符 + 凭据（见 web/security 规则）
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins(),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        # 导出截断信息走自定义响应头：不暴露的话跨源下前端读不到，
        # 「这份文件不全」的提示就永远显示不出来；X-Request-Id 同理，
        # 前端要能拿到它拼进错误提示，管理员才能按它去日志里定位
        expose_headers=[
            "X-Export-Rows",
            "X-Export-Limit",
            "X-Export-Truncated",
            "X-Request-Id",
        ],
    )
    # 每个请求都有可追溯的 request_id（错误响应头/正文共用同一个）
    app.add_middleware(RequestIdMiddleware)
    app.add_middleware(LanguageMiddleware)

    app.include_router(upload.router)
    app.include_router(approval.router)
    app.include_router(auth.router)
    app.include_router(web_auth.router)
    app.include_router(web.router)
    app.include_router(web_memory.router)
    app.include_router(domain.router)
    app.include_router(domain.admin)
    app.include_router(analysis.router)
    app.include_router(apikey.router)
    app.include_router(admin_perm.router)
    app.include_router(admin_users.router)
    app.include_router(admin_dashboard.router)
    app.include_router(admin_audit.router)
    app.include_router(admin_accounts.router)
    app.include_router(admin_datasource.router)
    app.include_router(admin_meta.router)
    app.include_router(admin_llm.router)
    app.include_router(admin_memory.router)
    app.include_router(health.router)
    app.include_router(sponsor.router)
    upload.register_error_handlers(app)
    approval.register_error_handlers(app)
    domain.register_error_handlers(app)
    analysis.register_error_handlers(app)
    apikey.register_error_handlers(app)
    admin_datasource.register_error_handlers(app)
    admin_meta.register_error_handlers(app)
    admin_llm.register_error_handlers(app)
    web.register_error_handlers(app)

    # 请求参数校验失败：默认的 Pydantic 数组前端读不懂，翻译成「字段 + 原因」。
    # 只记录字段名，不记录请求值（可能含口令/密钥，约束 2 / 14）。
    @app.exception_handler(RequestValidationError)
    async def _validation_error(request, exc):  # noqa: ANN001
        code = generate_error_code()
        detail, items = translate_validation_errors(exc.errors())
        logger.info(
            "错误码 %s：请求参数校验失败 %s %s：%s",
            code,
            request.method,
            request.url.path,
            "；".join(f"{item['field']} {item['message']}" for item in items),
        )
        return error_response(request, 422, detail, code=code, errors=items)

    # HTTPException 保留业务方写的中文原因，同时带上 request_id（头与正文一致）
    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request, exc):  # noqa: ANN001
        return error_response(
            request, exc.status_code, exc.detail, headers=exc.headers
        )

    # LLM 服务不可用（未配置 / 网络 / 超时 / 响应异常）→ 明确中文，不外泄接口细节
    @app.exception_handler(LLMError)
    async def _llm_error(request, exc):  # noqa: ANN001
        logger.warning("LLM 服务不可用：%s", sanitize(str(exc)))
        return error_response(request, 503, str(exc))

    # 权限配置类错误（维度/规则校验失败）→ 状态与中文提示由服务层给出
    @app.exception_handler(PermAdminError)
    async def _perm_admin_error(request, exc):  # noqa: ANN001
        return error_response(request, exc.status, exc.detail)

    # 业务记忆的业务异常 → 状态与中文提示由服务层给出
    @app.exception_handler(MemoryError)
    async def _memory_error(request, exc):  # noqa: ANN001
        return error_response(request, exc.status, exc.detail)

    # 数据库异常 → 明确中文：连接类故障 503 供重试，查询类错误 500 提示 + 错误码；
    # 主机 IP / 账号等细节只落日志，不回前端
    @app.exception_handler(pymysql.err.MySQLError)
    async def _mysql_error(request, exc):  # noqa: ANN001
        if is_mysql_connect_error(exc):
            logger.warning(
                "数据库连接失败 %s %s：%s",
                request.method, request.url.path, sanitize(str(exc)),
            )
            return error_response(
                request, 503, "数据库暂时无法连接，请稍后重试或联系管理员"
            )
        code = generate_error_code()
        logger.exception(
            "错误码 %s：数据库异常 %s %s：%s",
            code, request.method, request.url.path, sanitize(str(exc)),
        )
        hint = mysql_error_hint(exc) or "数据库访问出错"
        return error_response(request, 500, public_error(code, hint), code=code)

    # 兜底：任何未处理异常都不裸报 500 / Internal Server Error，也不泄漏内部细节
    @app.exception_handler(Exception)
    async def _unhandled(request, exc):  # noqa: ANN001
        code = generate_error_code()
        logger.exception(
            "错误码 %s：未处理异常 %s %s：%s",
            code, request.method, request.url.path, sanitize(str(exc)),
        )
        return error_response(request, 500, public_error(code, "服务内部错误"), code=code)

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok"}

    return app


app = create_app()
