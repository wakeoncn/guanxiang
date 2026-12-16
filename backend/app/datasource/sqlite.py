"""SQLite 数据源适配（本地演示 / 只读分析）。

平台其余部分按 pymysql 的用法写（`with conn.cursor() as cur`、DictCursor、
`%s` 占位符、`description`），这里提供一个最小适配层：

1. **从连接层只读**：用 URI `mode=ro` 打开，写语句在 sqlite 侧就失败；
   这与「SQL 校验只允许 SELECT」是两道独立防线。
2. **字典行**：`row_factory` 直接产出 dict，调用方无需区分 pymysql。
3. **占位符**：带参数时把 `%s` 换成 `?`。分析路径会把权限参数内联后传
   `None`，因此 `strftime('%Y-%m', ...)` 这类字符串字面量不会被误改。
4. **超时**：用 `set_progress_handler` 按墙钟时间中断，等价于 MySQL 的
   `MAX_EXECUTION_TIME` 提示；SQLite 没有优化器提示可用。

SQLite 是本地演示/只读数据源：上传落库仍只支持 MySQL（`app/api/upload.py`
会在入口处明确拒绝，而不是让写入在半路报错）。
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

# 单条查询的默认墙钟上限（秒）
DEFAULT_QUERY_TIMEOUT = 30.0


class SqlitePathError(Exception):
    """数据库文件不可用（路径为空、文件不存在、无法以只读方式打开）。

    `detail` 是给管理员看的中文结论，不含堆栈。
    """


def _dict_row(cursor, row):
    return {column[0]: row[index] for index, column in enumerate(cursor.description)}


def _readonly_uri(path: str) -> str:
    """绝对路径 → SQLite 只读 URI（Windows/POSIX 都由 Path.as_uri 处理）。"""
    resolved = Path(path).expanduser().resolve()
    if not resolved.exists():
        raise SqlitePathError("SQLite 数据库文件不存在，请检查文件路径")
    if not resolved.is_file():
        raise SqlitePathError("SQLite 数据库路径不是文件，请检查文件路径")
    return resolved.as_uri() + "?mode=ro"


class SqliteCursor:
    """pymysql 游标的最小替身：上下文管理 + 字典行 + 参数占位符转换。"""

    def __init__(self, conn: sqlite3.Connection, *, timeout: float):
        self._conn = conn
        self._cur = conn.cursor()
        self._timeout = timeout

    def __enter__(self) -> "SqliteCursor":
        return self

    def __exit__(self, *exc_info) -> bool:
        self.close()
        return False

    def execute(self, sql: str, params=None):
        self._arm_timeout()
        if params:
            # 仅在带参数时转换；分析路径传 None，字符串里的 % 原样保留
            self._cur.execute(str(sql).replace("%s", "?"), tuple(params))
        else:
            self._cur.execute(str(sql))
        return self

    def executemany(self, sql: str, values):
        self._arm_timeout()
        rows = [tuple(v) for v in values]
        self._cur.executemany(str(sql).replace("%s", "?"), rows)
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


class SqliteConnection:
    """pymysql 连接的最小替身（只读）。"""

    driver = "sqlite"

    def __init__(self, path: str, *, timeout: float = DEFAULT_QUERY_TIMEOUT):
        self.path = str(path)
        self.query_timeout = float(timeout)
        uri = _readonly_uri(self.path)
        try:
            conn = sqlite3.connect(
                uri, uri=True, timeout=5.0, check_same_thread=False
            )
        except sqlite3.Error as e:
            raise SqlitePathError(
                "SQLite 数据库文件无法打开，请检查文件路径与文件权限"
            ) from e
        conn.row_factory = _dict_row
        self._conn = conn

    def cursor(self) -> SqliteCursor:
        if self._conn is None:
            raise sqlite3.ProgrammingError("数据库连接已关闭")
        return SqliteCursor(self._conn, timeout=self.query_timeout)

    # 只读连接上这些是空操作；保留是为了让上层代码无需区分驱动
    def commit(self) -> None:
        return None

    def rollback(self) -> None:
        return None

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> "SqliteConnection":
        return self

    def __exit__(self, *exc_info) -> bool:
        self.close()
        return False


def open_sqlite(ds: dict, *, timeout: float = DEFAULT_QUERY_TIMEOUT) -> SqliteConnection:
    """按数据源登记行的 `db_name`（文件路径）打开只读连接。"""
    path = str(ds.get("db_name") or "").strip()
    if not path:
        raise SqlitePathError("SQLite 数据源未填写数据库文件路径")
    return SqliteConnection(path, timeout=timeout)
