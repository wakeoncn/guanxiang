"""系统库 SQLite 兼容层（仅开发/测试；生产禁止）。

系统库的业务代码全部按 MySQL 写（`%s`、`NOW()`、`INSERT ... ON DUPLICATE KEY
UPDATE`、`pymysql` 异常类型）。开发期把 `GUANXIANG_SYS_DRIVER` 切成 `sqlite`
时，业务代码一行不改，由本模块在**可写游标**上补三件事：

1. **方言改写**：MySQL 函数/语法 → SQLite 等价写法（见 `translate_system_sql`）；
2. **异常翻译**：`sqlite3.Error` → `pymysql.err.*`，让上层的 503/500 与
   “唯一键冲突”分支继续生效（错误码与 MySQL 对齐）；
3. **时间类型**：`DATETIME`/`DATE` 保持声明类型并注册转换器，读回 `datetime`/
   `date` 对象，与 pymysql 行为一致。

只读业务库适配器（`app.datasource.sqlite.SqliteConnection`）不经过这里：
它仍然 `mode=ro`、不改写 SQL、commit/rollback 为空操作。
"""

from __future__ import annotations

import re
import sqlite3
import time
from datetime import date, datetime
from pathlib import Path

import pymysql

from app.datasource.sqlite import (
    DEFAULT_QUERY_TIMEOUT,
    SqlitePathError,
    _dict_row,
)

DATETIME_FORMAT = "%Y-%m-%d %H:%M:%S"

# MySQL 会话时区与 SQLite `localtime` 对齐：所有“当前时间”都走本地时间，
# 不依赖 SQLite 的 UTC 默认值。生成的 DDL 默认值也用同一种表达式。
_NOW = "datetime('now','localtime')"
_TODAY = "date('now','localtime')"


# --------------------------------------------------------------------------
# 时间类型（只影响带 PARSE_DECLTYPES 的连接，即系统库可写连接）
# --------------------------------------------------------------------------

def _adapt_datetime(value: datetime) -> str:
    return value.strftime(DATETIME_FORMAT)


def _adapt_date(value: date) -> str:
    return value.isoformat()


def _decode_text(raw) -> str:
    return raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else str(raw)


def _convert_datetime(raw):
    text = _decode_text(raw)
    for fmt in (DATETIME_FORMAT, "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    # 不认识的格式原样返回：让调用方看到数据，而不是整行变异常
    return text


def _convert_date(raw):
    try:
        return datetime.strptime(_decode_text(raw), "%Y-%m-%d").date()
    except ValueError:
        return _decode_text(raw)


sqlite3.register_adapter(datetime, _adapt_datetime)
sqlite3.register_adapter(date, _adapt_date)
sqlite3.register_converter("DATETIME", _convert_datetime)
sqlite3.register_converter("DATE", _convert_date)


# --------------------------------------------------------------------------
# 方言改写
# --------------------------------------------------------------------------

def _map_unquoted(sql: str, fn) -> str:
    """只对字符串/反引号标识符之外的片段应用 `fn`。

    MySQL 字符串支持反斜杠转义与 '' 双写；这里逐字符复制，保证
    `'...NOW()...'` 之类的字面量不被误改。
    """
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
        if ch in ("'", '"', "`"):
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


def _find_keyword(sql: str, keyword: str) -> int:
    """在字符串之外查找关键字（大小写不敏感），返回起始下标或 -1。"""
    target = keyword.lower()
    low = sql.lower()
    i = 0
    n = len(sql)
    quote = ""
    while i < n:
        ch = sql[i]
        if quote:
            if ch == "\\" and quote == "'" and i + 1 < n:
                i += 2
                continue
            if ch == quote:
                if i + 1 < n and sql[i + 1] == quote:
                    i += 2
                    continue
                quote = ""
            i += 1
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            i += 1
            continue
        if low.startswith(target, i):
            return i
        i += 1
    return -1


_UNIT_NAMES = {
    "SECOND": "seconds",
    "MINUTE": "minutes",
    "HOUR": "hours",
    "DAY": "days",
    "MONTH": "months",
    "YEAR": "years",
}


def _date_math(chunk: str) -> str:
    """DATE_SUB / DATE_ADD → datetime()/date() 修饰器。

    `NOW()` 直接变成 `datetime('now','localtime', ...)`（不再嵌套一层）；
    `CURDATE()` 用 `date(...)`，与 MySQL 的 DATE 语义一致。
    """

    def _span(sign: str, amount: str, unit: str) -> str:
        name = _UNIT_NAMES[unit.upper()]
        if amount == "%s":
            return f"'{sign}' || %s || ' {name}'"
        return f"'{sign}{amount} {name}'"

    def _render(base: str, span: str) -> tuple[str, str]:
        flat = base.replace(" ", "").lower()
        if flat in {"now()", "current_timestamp"}:
            return "datetime", f"'now','localtime',{span}"
        if flat in {"curdate()", "current_date"}:
            return "date", f"'now','localtime',{span}"
        return "datetime", f"{base}, {span}"

    def _sub(match: re.Match) -> str:
        base, amount, unit = match.group(1), match.group(2), match.group(3)
        func, args = _render(base, _span("-", amount, unit))
        return f"{func}({args})"

    def _add(match: re.Match) -> str:
        base, amount, unit = match.group(1), match.group(2), match.group(3)
        func, args = _render(base, _span("+", amount, unit))
        return f"{func}({args})"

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
    chunk = re.sub(r"\bDATE\s*\(", "date(", chunk, flags=re.IGNORECASE)
    chunk = re.sub(
        r"\bINSERT\s+IGNORE\s+INTO\b",
        "INSERT OR IGNORE INTO",
        chunk,
        flags=re.IGNORECASE,
    )
    return chunk


_VALUES_REF = re.compile(r"\bVALUES\s*\(\s*(`?[A-Za-z_][\w$]*`?)\s*\)", re.IGNORECASE)


def _update_tail(chunk: str) -> str:
    """更新尾部：`VALUES(col)` → `excluded."col"`。"""
    return _VALUES_REF.sub(
        lambda m: 'excluded."' + m.group(1).strip("`") + '"', chunk
    )


def _needs_where(head: str) -> bool:
    """`INSERT ... SELECT ... ON CONFLICT` 在 SQLite 里要求 SELECT 带 WHERE。

    MySQL 没这个限制；插一个恒真条件，语义不变。
    """
    match = re.search(
        r"\bINSERT\s+(?:OR\s+IGNORE\s+)?INTO\b", head, flags=re.IGNORECASE
    )
    if not match:
        return False
    rest = head[match.end():]
    if not re.search(r"\bSELECT\b", rest, flags=re.IGNORECASE):
        return False
    return _find_keyword(rest, "WHERE") < 0


def translate_system_sql(sql: str) -> str:
    """把一条 MySQL 系统库语句改写成 SQLite 可执行的形式（幂等）。"""
    text = str(sql)
    # MySQL 的 ESCAPE '\\' 表示单个反斜杠；SQLite 字符串不处理反斜杠转义。
    text = text.replace("ESCAPE '\\\\'", "ESCAPE '\\'")
    text = _map_unquoted(text, _functions)

    pos = _find_keyword(text, "ON DUPLICATE KEY UPDATE")
    if pos >= 0:
        keyword_len = len("ON DUPLICATE KEY UPDATE")
        head = text[:pos]
        tail = text[pos + keyword_len:]
        tail = _map_unquoted(tail, _update_tail)
        if _needs_where(head):
            head = head.rstrip() + " WHERE 1=1 "
        text = head + "ON CONFLICT DO UPDATE SET" + tail
    return text


# --------------------------------------------------------------------------
# 异常翻译
# --------------------------------------------------------------------------

_UNIQUE_FAILED = re.compile(r"UNIQUE constraint failed:\s*(.+)", re.IGNORECASE)
_NOT_NULL_FAILED = re.compile(
    r"NOT NULL constraint failed:\s*([\w$]+)\.([\w$]+)", re.IGNORECASE
)


def _quote(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _original_key_name(conn, table: str, columns: list[str]) -> str | None:
    """用 PRAGMA 反查唯一索引，还原建库前的键名（如 uk_username）。"""
    if conn is None or not table:
        return None
    try:
        indexes = conn.execute(f"PRAGMA index_list({_quote(table)})").fetchall()
    except sqlite3.Error:
        return None
    for row in indexes:
        name, unique = row.get("name"), row.get("unique")
        if not unique:
            continue
        try:
            cols = [
                r.get("name")
                for r in conn.execute(
                    f"PRAGMA index_info({_quote(name)})"
                ).fetchall()
            ]
        except sqlite3.Error:
            continue
        if cols == columns:
            prefix = f"ix_{table}_"
            return name[len(prefix):] if name.startswith(prefix) else name
    return None


def translate_sqlite_error(
    exc: sqlite3.Error, sql: str = "", conn=None
) -> pymysql.err.MySQLError:
    """sqlite3 异常 → pymysql 异常（错误码与 MySQL 对齐）。"""
    message = str(exc)

    if isinstance(exc, sqlite3.IntegrityError):
        failed = _UNIQUE_FAILED.search(message)
        if failed:
            pairs = []
            for part in failed.group(1).split(","):
                bits = part.strip().split(".")
                if len(bits) == 2:
                    pairs.append((bits[0], bits[1]))
            table = pairs[0][0] if pairs else ""
            columns = [col for _, col in pairs]
            key = _original_key_name(conn, table, columns) or failed.group(1).strip()
            return pymysql.err.IntegrityError(
                1062, f"Duplicate entry for key '{key}'"
            )
        not_null = _NOT_NULL_FAILED.search(message)
        if not_null:
            return pymysql.err.IntegrityError(
                1048, f"Column '{not_null.group(2)}' cannot be null"
            )
        return pymysql.err.IntegrityError(1062, message)

    if isinstance(exc, sqlite3.OperationalError):
        low = message.lower()
        if "unable to open database file" in low or "readonly database" in low:
            return pymysql.err.OperationalError(2003, "系统库 SQLite 文件不可用")
        if "database is locked" in low or "database table is locked" in low:
            return pymysql.err.OperationalError(1205, message)
        if re.search(r"no such table:\s*\S+", low):
            return pymysql.err.ProgrammingError(1146, message)
        if re.search(r"no such column:\s*\S+", low):
            return pymysql.err.ProgrammingError(1054, message)
        return pymysql.err.InternalError(1105, message)

    return pymysql.err.InternalError(1105, message)


# --------------------------------------------------------------------------
# 可写连接（只用于系统库）
# --------------------------------------------------------------------------

def _resolve_file(path: str) -> Path:
    if not str(path or "").strip():
        raise SqlitePathError("系统库 SQLite 未配置文件路径")
    resolved = Path(str(path)).expanduser().resolve()
    if not resolved.exists():
        raise SqlitePathError(
            f"系统库 SQLite 文件不存在：{resolved}"
        )
    if not resolved.is_file():
        raise SqlitePathError(f"系统库 SQLite 路径不是文件：{resolved}")
    return resolved


class SqliteRwCursor:
    """pymysql 游标替身：方言改写 + 异常翻译 + `%s` 占位符。"""

    def __init__(self, conn: sqlite3.Connection, *, timeout: float):
        self._conn = conn
        self._cur = conn.cursor()
        self._timeout = timeout

    def __enter__(self) -> "SqliteRwCursor":
        return self

    def __exit__(self, *exc_info) -> bool:
        self.close()
        return False

    def execute(self, sql: str, params=None):
        self._arm_timeout()
        text = translate_system_sql(str(sql))
        if params:
            text = text.replace("%s", "?")
        try:
            self._cur.execute(text, tuple(params) if params else ())
        except sqlite3.Error as exc:
            raise translate_sqlite_error(exc, text, self._conn) from exc
        return self

    def executemany(self, sql: str, values):
        self._arm_timeout()
        text = translate_system_sql(str(sql))
        if values:
            text = text.replace("%s", "?")
        rows = [tuple(v) for v in values]
        try:
            self._cur.executemany(text, rows)
        except sqlite3.Error as exc:
            raise translate_sqlite_error(exc, text, self._conn) from exc
        return self

    def _arm_timeout(self) -> None:
        deadline = time.monotonic() + self._timeout

        def _expired() -> int:
            return 1 if time.monotonic() > deadline else 0

        self._conn.set_progress_handler(_expired, 5000)

    @property
    def description(self):
        return self._cur.description

    @property
    def rowcount(self) -> int:
        return self._cur.rowcount

    @property
    def lastrowid(self):
        return self._cur.lastrowid

    def fetchone(self):
        return self._cur.fetchone()

    def fetchmany(self, size: int):
        return self._cur.fetchmany(size)

    def fetchall(self):
        return self._cur.fetchall()

    def close(self) -> None:
        try:
            self._conn.set_progress_handler(None, 0)
        finally:
            self._cur.close()


class SqliteRwConnection:
    """pymysql 连接替身（可写）：WAL、真事务、字典行。"""

    driver = "sqlite"

    def __init__(self, path: str, *, timeout: float = DEFAULT_QUERY_TIMEOUT):
        self.path = str(path)
        self.query_timeout = float(timeout)
        resolved = _resolve_file(self.path)
        try:
            conn = sqlite3.connect(
                str(resolved),
                timeout=5.0,
                check_same_thread=False,
                detect_types=sqlite3.PARSE_DECLTYPES,
            )
        except sqlite3.Error as exc:
            raise SqlitePathError(
                "系统库 SQLite 文件无法打开，请检查文件路径与权限"
            ) from exc
        conn.row_factory = _dict_row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute("PRAGMA synchronous=NORMAL")
        except sqlite3.Error:
            conn.close()
            raise
        self._conn = conn

    def cursor(self) -> SqliteRwCursor:
        if self._conn is None:
            raise sqlite3.ProgrammingError("数据库连接已关闭")
        return SqliteRwCursor(self._conn, timeout=self.query_timeout)

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> "SqliteRwConnection":
        return self

    def __exit__(self, *exc_info) -> bool:
        self.close()
        return False


def open_system_sqlite(
    path: str, *, timeout: float = DEFAULT_QUERY_TIMEOUT
) -> SqliteRwConnection:
    """打开系统库 SQLite 文件（不存在时抛 `SqlitePathError`）。"""
    return SqliteRwConnection(path, timeout=timeout)
