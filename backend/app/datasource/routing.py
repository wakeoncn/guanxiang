"""平台查询源的解析：业务库不再有「内置」一说。

原先问数/上传/权限预览直接连 `config.SALES`——连接信息藏在 `.env` 里，
管理端「数据接入」看不到它、改不了它，于是平台明明有数据，那一页却是空的。
现在改成：**运行时认 `sys_datasource` 登记行**，主机/库/账号由界面管理；
密码可以是界面保存的 AES-GCM 密文，或环境变量（`secret_ref` 指向的变量名）；
明文不进库、不进接口、不进日志。

四个决定：

1. **没有查询源就明确拒绝**，不回退到 `.env`：回退会让「界面上没配」和
   「界面上配错了」表现成同一种现象，排查方向直接跑偏。
2. **数据域可以各自绑定查询源**：`sys_datasource.domain_id` 指向某个域时，
   该域的取数走这一行；没绑定的域回落到平台查询源（`is_default = 1`）。
   这样 MySQL 业务域与本地 SQLite 演示域能在同一进程里同时可用。
   绑定行停用/缺密码时明确报错，**不会**悄悄换成平台查询源——那会把另一个
   业务系统的数字当成这个域的答案。
3. **每次请求现查一次系统库**，不做进程内缓存：换了查询源要立刻生效。
4. `business_database()` / `business_dialect()` 提供当前请求所用查询源的库名与
   驱动。它们存在 `contextvars` 里而不是模块变量：同一进程里两个域并发查询时，
   模块变量会被后一个请求覆盖，前者就会用错方言或拼错库名。
   没有打开过连接（测试/脚本只有 FakeConn）时退回 `config.SALES.database`。
"""

from __future__ import annotations

import contextlib
import contextvars

import config

from app.datasource import registry
from app.datasource.connect import open_datasource
from app.datasource.drivers import base as driver_base

# 当前上下文的查询源库名 / 驱动（供 SQL 限定与方言选择使用）。
# 用 ContextVar 而不是模块全局：每个请求/线程有自己的副本。
_database_var: contextvars.ContextVar[str] = contextvars.ContextVar(
    "guanxiang_business_database", default=""
)
_driver_var: contextvars.ContextVar[str] = contextvars.ContextVar(
    "guanxiang_business_driver", default="mysql"
)
_schema_var: contextvars.ContextVar[str] = contextvars.ContextVar(
    "guanxiang_business_schema", default=""
)


class QuerySourceNotConfigured(Exception):
    """没有可用的平台查询源。`detail` 是给管理员看的中文结论。"""

    def __init__(self, detail: str):
        super().__init__(detail)
        self.detail = detail


def business_database() -> str:
    """SQL 限定用的库名/模式（不带引号）。

    - MySQL：数据库名；
    - PostgreSQL：模式名（schema，默认 public）；
    - Oracle：空串（当前用户即 schema）；
    - SQL Server：数据库名（允许 db.schema.table）；
    - SQLite：空串。
    """
    driver = _driver_var.get()
    if driver in {"sqlite", "oracle"}:
        return ""
    if driver == "postgresql":
        return _schema_var.get() or "public"
    return _database_var.get() or (config.SALES.database or "")


def business_schema() -> str:
    """当前查询源的模式名（PostgreSQL/SQL Server；其余为空）。"""
    return _schema_var.get()


def business_dialect() -> str:
    """当前上下文所用查询源的驱动，执行层据此选方言。"""
    return _driver_var.get()


def business_qualifiers() -> set[str]:
    """允许出现在 SQL 限定前缀里的名字（库名/模式名）。"""
    names = {business_database().lower(), business_schema().lower()}
    return {name for name in names if name}


def _driver_context(row: dict) -> tuple[str, str, str]:
    """登记行 → (database, driver, schema)。"""
    kind = registry.driver_of(row)
    # `source_row`（连接上缓存的来源信息）已经算好这三项，直接复用：
    # 它没有 params 列，重新解析会把 PostgreSQL 的自定义 schema 丢掉。
    if "database" in row and "schema" in row:
        return str(row.get("database") or ""), kind, str(row.get("schema") or "")
    params = registry.driver_params(row)
    if kind == "sqlite":
        return "", "sqlite", ""
    if kind == "postgresql":
        return row.get("db_name") or "", "postgresql", params.get("schema") or "public"
    if kind == "oracle":
        return "", "oracle", str(row.get("db_user") or "").upper()
    if kind == "sqlserver":
        return row.get("db_name") or "", "sqlserver", "dbo"
    return row.get("db_name") or "", "mysql", ""


def _remember(row: dict) -> None:
    """把查询源的库名/驱动/模式记到当前上下文（供同请求后续拼 SQL 使用）。"""
    database, driver, schema = _driver_context(row)
    _database_var.set(database)
    _driver_var.set(driver)
    _schema_var.set(schema)


def _mark(conn, row: dict) -> None:
    """在连接上记下来源行，后续据此判断「能否复用这个连接」。

    `source_row` 只留库名/驱动这些非敏感信息：多域 worker 里，未绑定域的
    连接会被反复复用，需要据此重设当前上下文的方言与库名。
    """
    conn.source_id = int(row["id"]) if row.get("id") is not None else None
    database, driver, schema = _driver_context(row)
    conn.source_row = {
        "id": conn.source_id,
        "driver": driver,
        "db_name": row.get("db_name") or "",
        "schema": schema,
        "database": database,
        "read_only": int(row.get("read_only") or 0),
        "supports_upload": bool(driver_base.get_spec(driver).supports_upload),
    }


def _enter_source(row: dict) -> tuple:
    """把来源行写进当前上下文，返回用于恢复的 token。"""
    database, driver, schema = _driver_context(row)
    return (
        _database_var.set(database),
        _driver_var.set(driver),
        _schema_var.set(schema),
    )


def _require_usable(row: dict) -> dict:
    """登记行可用性检查：停用与缺密码分别给出可照着处理的中文结论。"""
    if int(row.get("status") or 0) != 1:
        code = row.get("code") or "(未命名)"
        raise QuerySourceNotConfigured(
            f"数据源 {code} 已停用：请到「数据接入 → 数据源」启用后再查询"
        )
    if not registry.secret_configured(row):
        raise QuerySourceNotConfigured(
            f"数据源 {row.get('code')} 的密码未配置：请在「数据接入」保存密码，"
            f"或在服务端环境变量 {row.get('secret_ref')} 中配置后重试"
        )
    try:
        registry.resolve_password(row)
    except registry.DatasourceSecretKeyError as exc:
        raise QuerySourceNotConfigured(str(exc)) from exc
    except registry.DatasourceSecretMissingError as exc:
        raise QuerySourceNotConfigured(str(exc)) from exc
    return row


def require_query_source(sys_conn, domain_id: int | None = None) -> dict:
    """取某个数据域的查询源登记行；不可用时抛 QuerySourceNotConfigured。

    `domain_id` 为空时只看平台查询源（上传、未限定域的调用）。
    域绑定了数据源就只认那一行：停用/缺密码直接报错，不回落。
    """
    bound = None if domain_id is None else registry.bound_source(sys_conn, domain_id)
    if bound is not None:
        return _require_usable(bound)
    row = registry.default_source(sys_conn)
    if row is None:
        raise QuerySourceNotConfigured(
            "平台还没有设置查询数据源：请到「数据接入 → 数据源」登记业务库，并设为查询源"
        )
    return _require_usable(row)


def open_business_conn(sys_conn, domain_id: int | None = None):
    """打开某个数据域的查询源连接（调用方负责关闭）。

    `domain_id` 为空时打开平台查询源。
    """
    row = require_query_source(sys_conn, domain_id)
    conn = open_datasource(row)
    _mark(conn, row)
    _remember(row)
    return conn


@contextlib.contextmanager
def business_conn_for_domain(sys_conn, domain_id: int | None, fallback):
    """在「该域绑定的查询源」上下文中执行，产出可用的连接。

    - 域没绑定数据源：直接用 `fallback`（调用方已按平台查询源打开的连接）；
    - 绑定了且 `fallback` 正是它：复用，不重复建连；
    - 绑定了但 `fallback` 是别的源：另开绑定源，退出时关闭（不动 `fallback`）。

    退出时恢复上下文里的库名/驱动，避免一次域查询把同进程其它请求带偏。
    """
    bound = None if domain_id is None else registry.bound_source(sys_conn, domain_id)
    if bound is None:
        # 多域 worker 会在同一上下文里顺序打开多个域：上下文此刻可能停在
        # 另一个域上。未绑定域按自己 fallback 的来源行重设方言/库名，退出恢复。
        source_row = getattr(fallback, "source_row", None)
        if isinstance(source_row, dict):
            db_token, driver_token, schema_token = _enter_source(source_row)
            try:
                yield fallback
            finally:
                _schema_var.reset(schema_token)
                _driver_var.reset(driver_token)
                _database_var.reset(db_token)
            return
        yield fallback
        return

    _require_usable(bound)
    if getattr(fallback, "source_id", None) == bound.get("id"):
        db_token, driver_token, schema_token = _enter_source(bound)
        try:
            yield fallback
        finally:
            _schema_var.reset(schema_token)
            _driver_var.reset(driver_token)
            _database_var.reset(db_token)
        return

    conn = open_datasource(bound)
    _mark(conn, bound)
    db_token, driver_token, schema_token = _enter_source(bound)
    try:
        yield conn
    finally:
        _schema_var.reset(schema_token)
        _driver_var.reset(driver_token)
        _database_var.reset(db_token)
        with contextlib.suppress(Exception):
            conn.close()
