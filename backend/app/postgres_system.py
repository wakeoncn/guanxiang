"""系统库 PostgreSQL 兼容层。

系统库业务代码以 MySQL 写法为主（`%s`、`NOW()`、`DATE_ADD/DATE_SUB`、
反引号）。切到 PostgreSQL 时，本模块在**可写游标**上补三件事：

1. **方言改写**：反引号 → 双引号、`CURDATE()` → `CURRENT_DATE`、
   日期加减 → PostgreSQL interval、`IFNULL` → `COALESCE`；
2. **异常翻译**：psycopg 异常 → `pymysql.err.*`（错误码与 MySQL 对齐）；
3. **lastrowid**：单行 INSERT 后取 `SELECT lastval()`。

`ON DUPLICATE KEY UPDATE` / `INSERT IGNORE` / `<=>` 不再由本层猜键翻译：
系统库调用点必须改用 `app.system_sql`，否则这里直接 fail-closed 报错。
"""

from __future__ import annotations

import re
from typing import Iterable, Mapping

import pymysql

from app.datasource.drivers.postgresql import translate_error

# MySQL 会话时区与 PostgreSQL 当前时间对齐：系统库统一用服务器本地时间
_NOW = "CURRENT_TIMESTAMP"
_TODAY = "CURRENT_DATE"

_UNIT_NAMES = {
    "SECOND": "SECOND",
    "MINUTE": "MINUTE",
    "HOUR": "HOUR",
    "DAY": "DAY",
    "MONTH": "MONTH",
    "YEAR": "YEAR",
}

_UNSUPPORTED = re.compile(
    r"ON\s+DUPLICATE\s+KEY\s+UPDATE|INSERT\s+IGNORE|<=>", re.IGNORECASE
)


class PostgresSystemSqlError(pymysql.err.ProgrammingError):
    """系统库 SQL 仍含 MySQL 专用写法（应改用 system_sql）。"""


def _convert_backticks(sql: str) -> str:
    """反引号标识符 → 双引号；单引号字符串内原样保留。"""
    out: list[str] = []
    in_single = False
    in_backtick = False
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""
        if in_single:
            out.append(ch)
            if ch == "\\" and nxt:
                out.append(nxt)
                i += 2
                continue
            if ch == "'":
                if nxt == "'":
                    out.append(nxt)
                    i += 2
                    continue
                in_single = False
            i += 1
            continue
        if in_backtick:
            if ch == "`":
                if nxt == "`":
                    out.append('""')
                    i += 2
                    continue
                out.append('"')
                in_backtick = False
                i += 1
                continue
            out.append(ch)
            i += 1
            continue
        if ch == "'":
            in_single = True
            out.append(ch)
            i += 1
            continue
        if ch == "`":
            in_backtick = True
            out.append('"')
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _map_unquoted(sql: str, fn) -> str:
    """只对字符串/标识符之外的片段应用 `fn`（与 sqlite_system 同思路）。"""
    out: list[str] = []
    chunk: list[str] = []
    i = 0
    n = len(sql)
    quote = ""
    while i < n:
        ch = sql[i]
        if quote:
            out.append(ch)
            if ch == "\\" and quote == "'" and i + 1 < n:
                out.append(sql[i + 1])
                i += 2
                continue
            if ch == quote:
                if i + 1 < n and sql[i + 1] == quote:
                    out.append(sql[i + 1])
                    i += 2
                    continue
                quote = ""
            i += 1
            continue
        if ch in ("'", '"'):
            if chunk:
                out.append(fn("".join(chunk)))
                chunk = []
            quote = ch
            out.append(ch)
            i += 1
            continue
        chunk.append(ch)
        i += 1
    if chunk:
        out.append(fn("".join(chunk)))
    return "".join(out)


def _date_math(chunk: str) -> str:
    def _span(sign: str, amount: str, unit: str) -> str:
        name = _UNIT_NAMES[unit.upper()]
        if amount == "%s":
            return f"{sign} (%s * INTERVAL '1 {name}')"
        return f"{sign} INTERVAL '{amount} {name}'"

    def _render(base: str, span: str) -> str:
        flat = base.replace(" ", "").lower()
        if flat in {"now()", "current_timestamp"}:
            base_sql = _NOW
        elif flat in {"curdate()", "current_date"}:
            base_sql = _TODAY
        else:
            base_sql = base
        return f"({base_sql} {span})"

    def _sub(match: re.Match) -> str:
        base, amount, unit = match.group(1), match.group(2), match.group(3)
        return _render(base, _span("-", amount, unit))

    def _add(match: re.Match) -> str:
        base, amount, unit = match.group(1), match.group(2), match.group(3)
        return _render(base, _span("+", amount, unit))

    operand = r"(NOW\s*\(\s*\)|CURDATE\s*\(\s*\)|%s|`?[A-Za-z_][\w.$]*`?|\d+)"
    units = r"(SECOND|MINUTE|HOUR|DAY|MONTH|YEAR)"
    chunk = re.sub(
        rf"\bDATE_SUB\s*\(\s*{operand}\s*,\s*INTERVAL\s+(%s|\d+)\s*{units}\s*\)",
        _sub,
        chunk,
        flags=re.IGNORECASE,
    )
    chunk = re.sub(
        rf"\bDATE_ADD\s*\(\s*{operand}\s*,\s*INTERVAL\s+(%s|\d+)\s*{units}\s*\)",
        _add,
        chunk,
        flags=re.IGNORECASE,
    )
    return chunk


def _functions(chunk: str) -> str:
    chunk = _date_math(chunk)
    chunk = re.sub(r"\bNOW\s*\(\s*\)", _NOW, chunk, flags=re.IGNORECASE)
    chunk = re.sub(r"\bCURDATE\s*\(\s*\)", _TODAY, chunk, flags=re.IGNORECASE)
    chunk = re.sub(r"\bIFNULL\s*\(", "COALESCE(", chunk, flags=re.IGNORECASE)
    return chunk


def translate_system_sql_for_pg(sql: str) -> str:
    """把一条 MySQL 系统库语句改写成 PostgreSQL 可执行形式（幂等）。"""
    text = str(sql)
    if _UNSUPPORTED.search(text):
        raise PostgresSystemSqlError(
            1105,
            "系统库 SQL 含 MySQL 专用写法（ON DUPLICATE KEY / INSERT IGNORE / <=>）："
            "请改用 app.system_sql 生成",
        )
    # MySQL 的 ESCAPE '\\' 表示单个反斜杠；PostgreSQL 标准字符串不处理反斜杠转义。
    text = text.replace("ESCAPE '\\\\'", "ESCAPE '\\'")
    text = _convert_backticks(text)
    return _map_unquoted(text, _functions)


def _dict_row(cursor, row):
    return {column.name: row[index] for index, column in enumerate(cursor.description)}


class PgSystemCursor:
    """psycopg 游标的最小 pymysql 替身：方言改写 + 异常翻译 + lastrowid。"""

    def __init__(self, conn: "PgSystemConnection", cur):
        self._conn = conn
        self._cur = cur
        self._lastrowid = None

    def __enter__(self) -> "PgSystemCursor":
        return self

    def __exit__(self, *exc_info) -> bool:
        self.close()
        return False

    def execute(self, sql: str, params=None):
        text = translate_system_sql_for_pg(str(sql))
        try:
            if params in (None, (), []):
                self._cur.execute(text)
            else:
                self._cur.execute(text, tuple(params))
        except Exception as exc:  # noqa: BLE001
            if isinstance(exc, PostgresSystemSqlError):
                raise
            raise translate_error(exc) from exc
        self._capture_lastrowid(text)
        return self

    def executemany(self, sql: str, values: Iterable):
        text = translate_system_sql_for_pg(str(sql))
        rows = [tuple(v) for v in values]
        try:
            self._cur.executemany(text, rows)
        except Exception as exc:  # noqa: BLE001
            raise translate_error(exc) from exc
        self._lastrowid = None
        return self

    def _capture_lastrowid(self, sql: str) -> None:
        self._lastrowid = None
        if not sql.lstrip().upper().startswith("INSERT"):
            return
        try:
            with self._conn.raw.cursor() as probe:
                probe.execute("SELECT lastval()")
                row = probe.fetchone()
        except Exception:  # noqa: BLE001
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


class PgSystemConnection:
    driver = "postgresql"

    def __init__(self, raw):
        self.raw = raw

    def cursor(self) -> PgSystemCursor:
        return PgSystemCursor(self, self.raw.cursor())

    def commit(self) -> None:
        self.raw.commit()

    def rollback(self) -> None:
        self.raw.rollback()

    def close(self) -> None:
        self.raw.close()

    def __enter__(self) -> "PgSystemConnection":
        return self

    def __exit__(self, *exc_info) -> bool:
        self.close()
        return False


def connect_postgres_system(cfg) -> PgSystemConnection:
    """按 config.DbConfig 打开系统库 PostgreSQL 连接。"""
    try:
        import psycopg
        from psycopg.rows import dict_row
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError(
            "未安装 PostgreSQL 驱动 psycopg：请执行 "
            "pip install -r backend/requirements.txt（或 psycopg[binary]）"
        ) from exc
    raw = psycopg.connect(
        host=cfg.host,
        port=int(cfg.port or 5432),
        user=cfg.user,
        password=cfg.password,
        dbname=cfg.database,
        sslmode=(getattr(cfg, "sslmode", "") or "prefer"),
        connect_timeout=10,
        options="-c statement_timeout=30000",
        row_factory=dict_row,
    )
    return PgSystemConnection(raw)


__all__ = [
    "PgSystemConnection",
    "PgSystemCursor",
    "PostgresSystemSqlError",
    "connect_postgres_system",
    "translate_system_sql_for_pg",
]
