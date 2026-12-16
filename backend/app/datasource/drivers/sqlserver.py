"""SQL Server 建连与 DB-API 适配（pymssql）。

pymssql 原生使用 `%s` 占位符，并支持 `as_dict=True` 返回字典行；
这里只补异常翻译、`lastrowid`（不适用）与实例名/端口处理。
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

import pymysql

CONNECT_TIMEOUT = 5
READ_TIMEOUT = 30

_MSSQL_HINTS = {
    2627: (pymysql.err.IntegrityError, 1062),   # primary key / unique violation
    2601: (pymysql.err.IntegrityError, 1062),   # duplicate key
    515: (pymysql.err.IntegrityError, 1048),    # cannot insert NULL
    208: (pymysql.err.ProgrammingError, 1146),  # invalid object name
    207: (pymysql.err.ProgrammingError, 1054),  # invalid column name
    18456: (pymysql.err.OperationalError, 1045),# login failed
    4060: (pymysql.err.OperationalError, 1049), # cannot open database
    20009: (pymysql.err.OperationalError, 2003),
    1205: (pymysql.err.OperationalError, 1205), # deadlock
    1222: (pymysql.err.OperationalError, 1205), # lock request timeout
}


def _pymssql():
    try:
        import pymssql
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError(
            "未安装 SQL Server 驱动 pymssql：请执行 "
            "pip install -r backend/requirements.txt（或 pymssql）"
        ) from exc
    return pymssql


def _error_code(exc: Exception):
    args = getattr(exc, "args", None) or ()
    if args and isinstance(args[0], int):
        return args[0]
    return None


def translate_error(exc: Exception) -> pymysql.err.MySQLError:
    code = _error_code(exc)
    message = str(exc) or type(exc).__name__
    hint = _MSSQL_HINTS.get(code) if isinstance(code, int) else None
    if hint is not None:
        cls, mapped = hint
        return cls(mapped, message)
    if type(exc).__name__ in {"OperationalError", "InterfaceError"}:
        return pymysql.err.OperationalError(2003, message)
    return pymysql.err.InternalError(1105, message)


def build_connect_kwargs(
    ds: Mapping[str, Any], *, password: str, params: Mapping[str, str] | None = None
) -> dict[str, Any]:
    from app.datasource.drivers.base import normalize_params

    values = normalize_params("sqlserver", params)
    host = str(ds.get("host") or "")
    instance = values.get("instance") or ""
    kwargs: dict[str, Any] = {
        "user": ds.get("db_user"),
        "password": password,
        "database": ds.get("db_name"),
        "login_timeout": CONNECT_TIMEOUT,
        "timeout": READ_TIMEOUT,
        "as_dict": True,
        "charset": "UTF-8",
    }
    if instance:
        kwargs["server"] = f"{host}\\{instance}"
    else:
        kwargs["server"] = host
        kwargs["port"] = int(ds.get("port") or 1433)
    return kwargs


class MssqlCursor:
    def __init__(self, conn: "MssqlConnection", cur):
        self._conn = conn
        self._cur = cur

    def __enter__(self) -> "MssqlCursor":
        return self

    def __exit__(self, *exc_info) -> bool:
        self.close()
        return False

    def execute(self, sql: str, params=None):
        try:
            if params in (None, (), []):
                self._cur.execute(str(sql))
            else:
                self._cur.execute(str(sql), tuple(params))
        except Exception as exc:  # noqa: BLE001
            raise translate_error(exc) from exc
        return self

    def executemany(self, sql: str, values: Iterable):
        rows = [tuple(v) for v in values]
        try:
            self._cur.executemany(str(sql), rows)
        except Exception as exc:  # noqa: BLE001
            raise translate_error(exc) from exc
        return self

    @property
    def description(self):
        return self._cur.description

    @property
    def rowcount(self) -> int:
        return int(self._cur.rowcount)

    @property
    def lastrowid(self):
        return None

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


class MssqlConnection:
    driver = "sqlserver"

    def __init__(self, raw, *, schema: str = "dbo"):
        self.raw = raw
        self.schema = schema or "dbo"

    def cursor(self) -> MssqlCursor:
        return MssqlCursor(self, self.raw.cursor())

    def commit(self) -> None:
        self.raw.commit()

    def rollback(self) -> None:
        self.raw.rollback()

    def close(self) -> None:
        self.raw.close()

    def __enter__(self) -> "MssqlConnection":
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
) -> MssqlConnection:
    pymssql = _pymssql()
    raw = pymssql.connect(**build_connect_kwargs(ds, password=password, params=params))
    return MssqlConnection(raw)


__all__ = [
    "CONNECT_TIMEOUT",
    "READ_TIMEOUT",
    "MssqlConnection",
    "MssqlCursor",
    "build_connect_kwargs",
    "connect",
    "translate_error",
]
