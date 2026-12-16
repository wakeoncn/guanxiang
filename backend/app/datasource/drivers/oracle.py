"""Oracle 建连与 DB-API 适配（oracledb thin 模式，无需 Instant Client）。

业务代码用 `%s` 占位符；这里在字符串/注释之外把它换成 Oracle 的位置绑定
`:1, :2 ...`。行统一转成 dict，异常翻译成 `pymysql.err.*`。
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Mapping

import pymysql

CONNECT_TIMEOUT = 5
READ_TIMEOUT = 30

_ORA_HINTS = {
    1: (pymysql.err.IntegrityError, 1062),      # ORA-00001 unique constraint
    1400: (pymysql.err.IntegrityError, 1048),   # ORA-01400 cannot insert NULL
    2291: (pymysql.err.IntegrityError, 1452),   # ORA-02291 parent key not found
    942: (pymysql.err.ProgrammingError, 1146),  # ORA-00942 table or view does not exist
    904: (pymysql.err.ProgrammingError, 1054),  # ORA-00904 invalid identifier
    1017: (pymysql.err.OperationalError, 1045), # ORA-01017 invalid username/password
    12541: (pymysql.err.OperationalError, 2003),
    12514: (pymysql.err.OperationalError, 2003),
    12545: (pymysql.err.OperationalError, 2003),
    12170: (pymysql.err.OperationalError, 2003),
    54: (pymysql.err.OperationalError, 1205),   # ORA-00054 resource busy
}


def _oracledb():
    try:
        import oracledb
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError(
            "未安装 Oracle 驱动 oracledb：请执行 "
            "pip install -r backend/requirements.txt（或 oracledb）"
        ) from exc
    return oracledb


def translate_error(exc: Exception) -> pymysql.err.MySQLError:
    code = None
    if getattr(exc, "args", None):
        first = exc.args[0]
        code = getattr(first, "code", first if isinstance(first, int) else None)
    message = str(exc) or type(exc).__name__
    hint = _ORA_HINTS.get(code) if isinstance(code, int) else None
    if hint is not None:
        cls, mapped = hint
        return cls(mapped, message)
    if isinstance(code, int) and 12000 <= code <= 12999:
        return pymysql.err.OperationalError(2003, message)
    return pymysql.err.InternalError(1105, message)


def _convert_placeholders(sql: str) -> str:
    """`%s` → `:1, :2 ...`，跳过字符串、双引号标识符、注释。"""
    out: list[str] = []
    index = 0
    i = 0
    n = len(sql)
    quote = ""
    in_line_comment = False
    in_block_comment = False
    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""
        if in_line_comment:
            out.append(ch)
            if ch == "\n":
                in_line_comment = False
            i += 1
            continue
        if in_block_comment:
            out.append(ch)
            if ch == "*" and nxt == "/":
                out.append(nxt)
                in_block_comment = False
                i += 2
                continue
            i += 1
            continue
        if quote:
            out.append(ch)
            if ch == quote:
                if nxt == quote:  # '' / "" 转义
                    out.append(nxt)
                    i += 2
                    continue
                quote = ""
            i += 1
            continue
        if ch == "-" and nxt == "-":
            in_line_comment = True
            out.extend((ch, nxt))
            i += 2
            continue
        if ch == "/" and nxt == "*":
            in_block_comment = True
            out.extend((ch, nxt))
            i += 2
            continue
        if ch in ("'", '"'):
            quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == "%" and nxt == "s":
            index += 1
            out.append(f":{index}")
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _dict_row(cursor, row):
    return {column[0]: row[index] for index, column in enumerate(cursor.description)}


def build_dsn(ds: Mapping[str, Any], params: Mapping[str, str] | None = None) -> str:
    oracledb = _oracledb()
    from app.datasource.drivers.base import normalize_params

    values = normalize_params("oracle", params)
    host = str(ds.get("host") or "")
    port = int(ds.get("port") or 1521)
    service = str(ds.get("db_name") or "")
    if values.get("mode") == "sid":
        return oracledb.makedsn(host, port, sid=service)
    return f"{host}:{port}/{service}"


class OracleCursor:
    """oracledb 游标的最小 pymysql 替身。"""

    def __init__(self, conn: "OracleConnection", cur):
        self._conn = conn
        self._cur = cur
        self._cur.rowfactory = _dict_row

    def __enter__(self) -> "OracleCursor":
        return self

    def __exit__(self, *exc_info) -> bool:
        self.close()
        return False

    def execute(self, sql: str, params=None):
        text = _convert_placeholders(str(sql))
        try:
            if params in (None, (), []):
                self._cur.execute(text)
            else:
                self._cur.execute(text, tuple(params))
        except Exception as exc:  # noqa: BLE001
            raise translate_error(exc) from exc
        return self

    def executemany(self, sql: str, values: Iterable):
        text = _convert_placeholders(str(sql))
        rows = [tuple(v) for v in values]
        try:
            self._cur.executemany(text, rows)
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


class OracleConnection:
    driver = "oracle"

    def __init__(self, raw, *, schema: str = ""):
        self.raw = raw
        self.schema = (schema or "").upper()

    def cursor(self) -> OracleCursor:
        return OracleCursor(self, self.raw.cursor())

    def commit(self) -> None:
        self.raw.commit()

    def rollback(self) -> None:
        self.raw.rollback()

    def close(self) -> None:
        self.raw.close()

    def __enter__(self) -> "OracleConnection":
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
) -> OracleConnection:
    oracledb = _oracledb()
    dsn = build_dsn(ds, params)
    raw = oracledb.connect(
        user=str(ds.get("db_user") or ""),
        password=password,
        dsn=dsn,
    )
    try:
        raw.call_timeout = READ_TIMEOUT * 1000
        raw.tcp_connect_timeout = CONNECT_TIMEOUT
    except Exception:  # noqa: BLE001 —— 老版本驱动没有这些属性
        pass
    return OracleConnection(raw, schema=str(ds.get("db_user") or ""))


__all__ = [
    "CONNECT_TIMEOUT",
    "READ_TIMEOUT",
    "OracleConnection",
    "OracleCursor",
    "_convert_placeholders",
    "build_dsn",
    "connect",
    "translate_error",
]
