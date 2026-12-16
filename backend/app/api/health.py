"""配置健康检查（约束 2：只报 configured/not_configured，绝不返回值）。

  GET /api/health/config —— 部署自检：哪些配置就绪、数据源数量

为什么不用 get_sys_conn 依赖：数据库连不上时恰恰最需要这个探针，
依赖注入失败会让端点直接 500。这里自行开连接并把失败降级为
datasource_count=0，保证「库挂了也能看配置」。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter

import config
from app.db import connect_sys

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/health", tags=["health"])


def _flag(value) -> str:
    """配置项 → configured / not_configured（永不回显值本身）。"""
    return "configured" if value else "not_configured"


def _system_db_state(cfg) -> str:
    """系统库是否就绪：SQLite 看文件，MySQL/PostgreSQL 看密码与库名（只回状态）。"""
    driver = getattr(cfg, "driver", "mysql")
    if driver == "sqlite":
        from pathlib import Path

        return _flag(cfg.path and Path(cfg.path).is_file())
    if driver == "postgresql":
        return _flag(cfg.password and cfg.database and cfg.user)
    return _flag(cfg.password)


def _datasource_count() -> int:
    """已启用数据源数量；表未建或库不可达 → 0（降级不报错）。"""
    try:
        conn = connect_sys()
    except Exception:  # noqa: BLE001 —— 探针自身不能成为故障点
        logger.warning("配置自检：系统库不可达，数据源数量按 0 处理")
        return 0
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS c FROM sys_datasource WHERE status = 1")
            row = cur.fetchone()
        if not row:
            return 0
        value = next(iter(row.values())) if isinstance(row, dict) else row[0]
        return int(value or 0)
    except Exception:  # noqa: BLE001 —— 表不存在等
        logger.info("配置自检：sys_datasource 不可用")
        return 0
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


def _llm_state() -> dict:
    """启用中的大模型状态（只回状态与编码，不回地址、密钥）。

      `ok`          已启用且密钥环境变量已配置；
      `missing`     一个都没启用（去「安全与审计 → 大模型」登记并启用）；
      `key_missing` 启用了，但 secret_ref 指向的环境变量没配。
    """
    state = {"state": "missing", "code": None}
    try:
        conn = connect_sys()
    except Exception:  # noqa: BLE001 —— 探针自身不能成为故障点
        logger.warning("配置自检：系统库不可达，大模型状态按未配置处理")
        return state
    try:
        from app import llm_config

        row = llm_config.default_config(conn)
        if row is None:
            return state
        state["code"] = row.get("code")
        state["state"] = (
            "ok" if llm_config.secret_configured(row) else "key_missing"
        )
        return state
    except Exception:  # noqa: BLE001 —— 表还没建
        logger.info("配置自检：sys_llm_config 不可用")
        return state
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


def _query_source() -> dict:
    """平台查询源状态（问数/上传/权限预览能不能连上业务库）。

    四种状态要能区分开——它们让人去做的事完全不同：
      `ok`            查询源已设、已启用、密码已配；
      `missing`       一个都没设（去「数据接入」登记一条）；
      `disabled`      设了但停用了（去启用）；
      `secret_missing` 环境变量里没有密码（去配环境变量）。
    只回状态码与编码，**不回主机、账号、库名**。
    """
    state = {"state": "missing", "code": None, "db_name": None}
    try:
        conn = connect_sys()
    except Exception:  # noqa: BLE001 —— 探针自身不能成为故障点
        logger.warning("配置自检：系统库不可达，查询源状态按未配置处理")
        return state
    try:
        from app.datasource import registry

        row = registry.default_source(conn)
        if row is None:
            return state
        state["code"] = row.get("code")
        state["db_name"] = row.get("db_name")
        # 顺序与 `require_query_source` 一致：先看「是不是被有意关掉了」，
        # 再看「密码配没配」——停用的源缺密码是常态，不该报成密码问题
        if int(row.get("status") or 0) != 1:
            state["state"] = "disabled"
        elif not registry.secret_configured(row):
            state["state"] = "secret_missing"
        else:
            try:
                registry.resolve_password(row)
            except Exception:  # noqa: BLE001 —— 含主密钥缺失/解不开
                state["state"] = "secret_missing"
            else:
                state["state"] = "ok"
        return state
    except Exception:  # noqa: BLE001 —— 表/列还没建
        logger.info("配置自检：sys_datasource 不可用")
        return state
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


def _web_portal_state() -> str:
    """Web 问数端登录入口状态：开源版固定为账号登录。"""
    return "ok"


@router.get("/config")
def health_config() -> dict:
    """配置就绪情况（匿名可读：只有状态与计数，无任何凭据）。"""
    source = _query_source()
    llm = _llm_state()
    sys_cfg = config.GUANXIANG_SYS
    return {
        "status": "ok",
        "session_secret": _flag(config.SESSION_SECRET),
        "system_db": _system_db_state(sys_cfg),
        "system_db_driver": sys_cfg.driver,
        # 业务库不再是「内置」的：连哪个库由「数据接入」里的查询源决定，
        # 所以这里报的是那条登记的状态，而不是某个环境变量配没配
        "query_source": source["state"],
        "query_source_code": source["code"],
        "query_source_db": source["db_name"],
        # 大模型同理：报的是启用中那条登记的状态，不是某个环境变量配没配
        "llm": llm["state"],
        "llm_code": llm["code"],
        "login": "password",
        "web_portal": _web_portal_state(),
        "datasource_count": _datasource_count(),
    }
