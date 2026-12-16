"""PostgreSQL 建连与 DB-API 适配（psycopg 3）。

业务代码按 pymysql 的用法写（`with conn.cursor() as cur`、字典行、`%s`、
`description[0]`、`lastrowid`），这里做最小适配：

- psycopg 原生就是 `%s`，不需要换占位符；
- 行用 `dict_row`；
- `lastrowid` 用 `SELECT lastval()`（现有调用点都是单行 INSERT）；
- 驱动异常翻译成 `pymysql.err.*`，让现有错误码与中文提示继续生效。
"""

from __future__ import annotations

import logging
import re
from typing import Any, Iterable, Mapping

import pymysql

logger = logging.getLogger(__name__)

CONNECT_TIMEOUT = 5
READ_TIMEOUT = 30


def _psycopg():
    try:
        import psycopg
        from psycopg.rows import dict_row
    except ImportError as exc:  # pragma: no cover - 未安装驱动时的明确提示
        raise RuntimeError(
            "未安装 PostgreSQL 驱动 psycopg：请执行 "
            "pip install -r backend/requirements.txt（或 psycopg[binary]）"
        ) from exc
    return psycopg, dict_row


_SQLSTATE_HINTS = {
    "23505": (pymysql.err.IntegrityError, 1062),   # unique_violation
    "23502": (pymysql.err.IntegrityError, 1048),   # not_null_violation
    "23503": (pymysql.err.IntegrityError, 1452),   # foreign_key_violation
    "42P01": (pymysql.err.ProgrammingError, 1146), # undefined_table
    "42703": (pymysql.err.ProgrammingError, 1054), # undefined_column
    "28P01": (pymysql.err.OperationalError, 1045), # invalid_password
    "3D000": (pymysql.err.OperationalError, 1049), # invalid_catalog_name
    "55P03": (pymysql.err.OperationalError, 1205), # lock_not_available
    "57014": (pymysql.err.OperationalError, 1317), # query_canceled
}


def translate_error(exc: Exception) -> pymysql.err.MySQLError:
    """psycopg 异常 → pymysql 异常（错误码与 MySQL 对齐）。"""
    sqlstate = str(getattr(exc, "sqlstate", "") or "")
    if not sqlstate:
        diag = getattr(exc, "diag", None)
        sqlstate = str(getattr(diag, "sqlstate", "") or "")
    message = str(exc) or type(exc).__name__
    hint = _SQLSTATE_HINTS.get(sqlstate)
    if hint is not None:
        cls, code = hint
        return cls(code, message)
    if sqlstate.startswith("08"):
        return pymysql.err.OperationalError(2003, message)
    name = type(exc).__name__
    if name in {"OperationalError", "InterfaceError"}:
        return pymysql.err.OperationalError(2003, message)
    return pymysql.err.InternalError(1105, message)


def build_connect_kwargs(
    ds: Mapping[str, Any], *, password: str, params: Mapping[str, str] | None = None,
    read_only: bool = False,
) -> dict[str, Any]:
    from app.datasource.drivers.base import normalize_params

    values = normalize_params("postgresql", params)
    schema = values.get("schema") or "public"
    if not re.match(r"^[A-Za-z_][A-Za-z0-9_$]*$", schema):
        raise ValueError("PostgreSQL schema 名称不合法")
    options = f"-c statement_timeout={READ_TIMEOUT * 1000}"
    options += f" -c search_path={schema},public"
    if read_only:
        options += " -c default_transaction_read_only=on"
    kwargs: dict[str, Any] = {
        "host": ds.get("host"),
        "port": int(ds.get("port") or 5432),
        "user": ds.get("db_user"),
        "password": password,
        "dbname": ds.get("db_name"),
        "connect_timeout": CONNECT_TIMEOUT,
        "options": options,
        "application_name": "guanxiang",
    }
    if values.get("sslmode"):
        kwargs["sslmode"] = values["sslmode"]
    return kwargs


class PgCursor:
    """psycopg 游标的最小 pymysql 替身。"""

    def __init__(self, conn: "PgConnection", cur):
        self._conn = conn
        self._cur = cur
        self._lastrowid = None

    def __enter__(self) -> "PgCursor":
        return self

    def __exit__(self, *exc_info) -> bool:
        self.close()
        return False

    def _params(self, params):
        if params in (None, (), []):
            return None
        if isinstance(params, Mapping):
            return dict(params)
        return tuple(params)

    def execute(self, sql: str, params=None):
        try:
            values = self._params(params)
            if values is None:
                self._cur.execute(str(sql))
            else:
                self._cur.execute(str(sql), values)
        except Exception as exc:  # noqa: BLE001 —— 统一翻译后抛出
            raise translate_error(exc) from exc
        self._capture_lastrowid(str(sql))
        return self

    def executemany(self, sql: str, values: Iterable):
        rows = [tuple(v) for v in values]
        try:
            self._cur.executemany(str(sql), rows)
        except Exception as exc:  # noqa: BLE001
            raise translate_error(exc) from exc
        self._lastrowid = None
        return self

    def _capture_lastrowid(self, sql: str) -> None:
        self._lastrowid = None
        head = sql.lstrip().upper()
        if not head.startswith("INSERT") or "RETURNING" in head:
            return
        try:
            with self._conn.raw.cursor() as probe:
                probe.execute("SELECT lastval()")
                row = probe.fetchone()
        except Exception:  # noqa: BLE001 —— 没有序列/未走 nextval 时没有 lastrowid
            return
        if isinstance(row, Mapping):
            self._lastrowid = next(iter(row.values()), None)
        elif row:
            self._lastrowid = row[0]

    @property
    def description(self):
        desc = self._cur.description
        return [(column.name,) for column in desc] if desc else desc

    @property
    def rowcount(self) -> int:
        return int(self._cur.rowcount)

    @property
    def lastrowid(self):
        return self._lastrowid

    def fetchone(self):
        return self._cur.fetchone()

    def fetchmany(self, size: int):
        return self._cur.fetchmany(size)

    def fetchall(self):
        return self._cur.fetchall()

    def close(self) -> None:
        try:
            self._cur.close()
        except Exception:  # noqa: BLE001
            pass


class PgConnection:
    """psycopg 连接的最小 pymysql 替身。"""

    driver = "postgresql"

    def __init__(self, raw, *, schema: str = "public"):
        self.raw = raw
        self.schema = schema or "public"

    def cursor(self) -> PgCursor:
        return PgCursor(self, self.raw.cursor())

    def commit(self) -> None:
        self.raw.commit()

    def rollback(self) -> None:
        self.raw.rollback()

    def close(self) -> None:
        self.raw.close()

    def __enter__(self) -> "PgConnection":
        return self

    def __exit__(self, *exc_info) -> bool:
        self.close()
        return False


def connect(
    ds: Mapping[str, Any],
    *,
    password: str,
    params: Mapping[str, str] | None = None,
    read_only: bool = False,
) -> PgConnection:
    psycopg, dict_row = _psycopg()
    from app.datasource.drivers.base import normalize_params

    values = normalize_params("postgresql", params)
    raw = psycopg.connect(
        **build_connect_kwargs(ds, password=password, params=values, read_only=read_only),
        row_factory=dict_row,
    )
    return PgConnection(raw, schema=values.get("schema") or "public")


__all__ = [
    "CONNECT_TIMEOUT",
    "READ_TIMEOUT",
    "PgConnection",
    "PgCursor",
    "build_connect_kwargs",
    "connect",
    "translate_error",
]
