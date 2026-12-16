"""上传落库的驱动差异（MySQL / PostgreSQL / Oracle / SQL Server）。

`pipeline.py` 只保留编排；本模块回答：
- 目标表有没有批次列（以及它实际叫什么）；
- 唯一键是哪几列；
- upsert 语句怎么拼（ON DUPLICATE / ON CONFLICT / MERGE）；
- 同一张表的导入锁怎么拿（GET_LOCK / advisory / applock / DBMS_LOCK）；
- 行数 IN 条件与分段上限。

所有标识符都按驱动引用；值一律参数化。
"""

from __future__ import annotations

import zlib
from contextlib import contextmanager
from typing import Any, Iterable, Mapping, Sequence

from app.datasource.drivers.base import quote_identifier

IMPORT_LOCK_PREFIX = "guanxiang:import:"
MAX_LOCK_NAME = 64


def kind(conn) -> str:
    return (getattr(conn, "driver", "mysql") or "mysql").lower()


def q(name: str, conn) -> str:
    return quote_identifier(name, kind(conn))


def import_lock_name(table: str) -> str:
    return f"{IMPORT_LOCK_PREFIX}{table}"[:MAX_LOCK_NAME]


def _norm(row) -> dict:
    # Oracle 未加引号的别名会返回大写键；统一小写，调用方只认一套键名。
    item = dict(row)
    return {str(key).lower(): value for key, value in item.items()}


def _fetchall(conn, sql: str, params=None) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return [_norm(row) for row in (cur.fetchall() or [])]


def _fetchone(conn, sql: str, params=None) -> dict | None:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
    return _norm(row) if row else None


def _row_column(row: Mapping[str, Any] | None, wanted: str) -> str | None:
    if not row:
        return None
    name = _row_get(row, "column_name")
    if name:
        return str(name)
    # 兼容旧测试/旧查询形状：COUNT(*) AS cnt > 0 表示列存在
    count = _row_get(row, "cnt")
    if count is not None and int(count or 0) > 0:
        return wanted.upper()
    return None


def batch_column(conn, table: str) -> str | None:
    """目标表的批次列实际名称（大小写不敏感）；没有返回 None。"""
    k = kind(conn)
    if k == "sqlite":
        rows = _fetchall(conn, "SELECT name AS column_name FROM pragma_table_info(%s)", (table,))
        return _pick_name(rows, "batch_id")
    if k == "postgresql":
        row = _fetchone(
            conn,
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_schema = current_schema() AND table_name = %s"
            "   AND lower(column_name) = 'batch_id' LIMIT 1",
            (table,),
        )
        return _row_column(row, "batch_id")
    if k == "oracle":
        row = _fetchone(
            conn,
            "SELECT column_name FROM all_tab_columns"
            " WHERE owner = SYS_CONTEXT('USERENV', 'CURRENT_SCHEMA')"
            "   AND table_name = %s AND UPPER(column_name) = 'BATCH_ID'"
            "   AND ROWNUM <= 1",
            (table,),
        )
        return _row_column(row, "BATCH_ID")
    if k == "sqlserver":
        row = _fetchone(
            conn,
            "SELECT COLUMN_NAME AS column_name FROM INFORMATION_SCHEMA.COLUMNS"
            " WHERE TABLE_CATALOG = DB_NAME() AND TABLE_NAME = %s"
            "   AND LOWER(COLUMN_NAME) = 'batch_id'",
            (table,),
        )
        return _row_column(row, "batch_id")
    rows = _fetchall(
        conn,
        "SELECT COLUMN_NAME AS column_name FROM information_schema.COLUMNS"
        " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s"
        "   AND LOWER(COLUMN_NAME) = 'batch_id' LIMIT 1",
        (table,),
    )
    return _pick_name(rows, "batch_id")


def row_get(row: Mapping[str, Any] | None, *names: str):
    """公开的大小写不敏感取值（业务库游标可能返回大写键）。"""
    return _row_get(row or {}, *names)


def _row_get(row: Mapping[str, Any], *names: str):
    """大小写不敏感取值（真实驱动与测试替身的列名大小写不统一）。"""
    for name in names:
        if name in row:
            return row[name]
    lowered = {str(key).lower(): value for key, value in row.items()}
    for name in names:
        value = lowered.get(name.lower())
        if value is not None:
            return value
    return None


def _pick_name(rows: list[dict], wanted: str) -> str | None:
    for row in rows:
        name = _row_get(row, "column_name")
        if str(name or "").lower() == wanted:
            return str(name)
        # 兼容旧测试/旧查询形状：COUNT(*) AS cnt > 0 表示列存在
        count = _row_get(row, "cnt")
        if count is not None and int(count or 0) > 0:
            return wanted.upper()
    return None


def _pick_key(by_index: dict[str, list[tuple[int, str]]], primary: set[str]) -> list[str]:
    if not by_index:
        return []
    if primary & set(by_index):
        name = next(iter(primary & set(by_index)))
    else:
        name = min(by_index, key=lambda key: (len(by_index[key]), key))
    return [column for _, column in sorted(set(by_index[name]))]


def unique_key_columns(conn, table: str) -> list[str]:
    """目标表的唯一键列（优先主键）；没有唯一键返回空。"""
    k = kind(conn)
    if k == "sqlite":
        return []
    if k == "postgresql":
        rows = _fetchall(
            conn,
            "SELECT tc.constraint_type AS constraint_type,"
            " tc.constraint_name AS index_name, kcu.column_name AS column_name,"
            " kcu.ordinal_position AS seq"
            " FROM information_schema.table_constraints tc"
            " JOIN information_schema.key_column_usage kcu"
            "   ON kcu.constraint_name = tc.constraint_name"
            "  AND kcu.table_schema = tc.table_schema"
            "  AND kcu.table_name = tc.table_name"
            " WHERE tc.table_schema = current_schema() AND tc.table_name = %s"
            "   AND tc.constraint_type IN ('PRIMARY KEY', 'UNIQUE')",
            (table,),
        )
    elif k == "sqlserver":
        rows = _fetchall(
            conn,
            "SELECT tc.CONSTRAINT_TYPE AS constraint_type,"
            " tc.CONSTRAINT_NAME AS index_name, kcu.COLUMN_NAME AS column_name,"
            " kcu.ORDINAL_POSITION AS seq"
            " FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS tc"
            " JOIN INFORMATION_SCHEMA.KEY_COLUMN_USAGE kcu"
            "   ON kcu.CONSTRAINT_NAME = tc.CONSTRAINT_NAME"
            "  AND kcu.TABLE_SCHEMA = tc.TABLE_SCHEMA"
            "  AND kcu.TABLE_NAME = tc.TABLE_NAME"
            "  AND kcu.TABLE_CATALOG = tc.TABLE_CATALOG"
            " WHERE tc.TABLE_CATALOG = DB_NAME() AND tc.TABLE_NAME = %s"
            "   AND tc.CONSTRAINT_TYPE IN ('PRIMARY KEY', 'UNIQUE')",
            (table,),
        )
    elif k == "oracle":
        rows = _fetchall(
            conn,
            "SELECT cons.constraint_type AS constraint_type,"
            " cons.constraint_name AS index_name, cols.column_name AS column_name,"
            " cols.position AS seq"
            " FROM all_constraints cons"
            " JOIN all_cons_columns cols"
            "   ON cols.owner = cons.owner"
            "  AND cols.constraint_name = cons.constraint_name"
            " WHERE cons.owner = SYS_CONTEXT('USERENV', 'CURRENT_SCHEMA')"
            "   AND cons.table_name = %s AND cons.constraint_type IN ('P', 'U')"
            "   AND cons.status = 'ENABLED'",
            (table,),
        )
    else:
        rows = _fetchall(
            conn,
            "SELECT INDEX_NAME AS index_name, COLUMN_NAME AS column_name,"
            " SEQ_IN_INDEX AS seq"
            " FROM information_schema.STATISTICS"
            " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s AND NON_UNIQUE = 0"
            "   AND INDEX_NAME <> 'PRIMARY'",
            (table,),
        )
        # MySQL 的主键也叫 PRIMARY，单独查一次更直观
        primary = _fetchall(
            conn,
            "SELECT 'PRIMARY' AS index_name, COLUMN_NAME AS column_name,"
            " SEQ_IN_INDEX AS seq FROM information_schema.STATISTICS"
            " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s"
            "   AND INDEX_NAME = 'PRIMARY'",
            (table,),
        )
        rows = primary + rows
        by_index: dict[str, list[tuple[int, str]]] = {}
        for row in rows:
            name = str(_row_get(row, "index_name", "INDEX_NAME") or "")
            column = str(_row_get(row, "column_name", "COLUMN_NAME") or "")
            if not name or not column:
                continue
            by_index.setdefault(name, []).append(
                (int(_row_get(row, "seq", "SEQ_IN_INDEX") or 0), column)
            )
        return _pick_key(by_index, {"PRIMARY"})

    by_index = {}
    primary_names: set[str] = set()
    for row in rows:
        name = str(_row_get(row, "index_name", "INDEX_NAME", "CONSTRAINT_NAME") or "")
        column = str(_row_get(row, "column_name", "COLUMN_NAME") or "")
        if not name or not column:
            continue
        by_index.setdefault(name, []).append(
            (int(_row_get(row, "seq", "SEQ_IN_INDEX", "ORDINAL_POSITION") or 0), column)
        )
        if str(
            _row_get(row, "constraint_type", "CONSTRAINT_TYPE") or ""
        ).upper() in {"PRIMARY KEY", "P"}:
            primary_names.add(name)
    return _pick_key(by_index, primary_names)


def build_upsert_sql(
    conn, table: str, db_columns: Sequence[str], key_columns: Sequence[str]
) -> str:
    """维度表 upsert：按驱动生成 ON DUPLICATE / ON CONFLICT / MERGE。"""
    k = kind(conn)
    columns = list(db_columns)
    keys = list(key_columns)
    if not keys:
        raise ValueError("upsert 必须给出唯一键")
    keyset = set(keys)
    updatable = [c for c in columns if c not in keyset] or keys[:1]
    col_sql = ", ".join(q(c, conn) for c in columns)
    placeholders = ", ".join(["%s"] * len(columns))

    if k == "mysql":
        update_sql = ", ".join(f"{q(c, conn)}=VALUES({q(c, conn)})" for c in updatable)
        return (
            f"INSERT INTO {q(table, conn)} ({col_sql}) VALUES ({placeholders})"
            f" ON DUPLICATE KEY UPDATE {update_sql}"
        )

    if k == "postgresql":
        keys_sql = ", ".join(q(c, conn) for c in keys)
        update_sql = ", ".join(
            f"{q(c, conn)} = EXCLUDED.{q(c, conn)}" for c in updatable
        )
        return (
            f"INSERT INTO {q(table, conn)} ({col_sql}) VALUES ({placeholders})"
            f" ON CONFLICT ({keys_sql}) DO UPDATE SET {update_sql}"
        )

    aliases = [f"c{i}" for i in range(len(columns))]
    index = {column: aliases[i] for i, column in enumerate(columns)}
    if k == "oracle":
        source = ", ".join(f"%s AS {q(alias, conn)}" for alias in aliases)
        on_sql = " AND ".join(
            f"d.{q(key, conn)} = s.{q(index[key], conn)}" for key in keys
        )
        update_sql = ", ".join(
            f"d.{q(c, conn)} = s.{q(index[c], conn)}" for c in updatable
        )
        insert_cols = ", ".join(q(c, conn) for c in columns)
        insert_vals = ", ".join(f"s.{q(index[c], conn)}" for c in columns)
        return (
            f"MERGE INTO {q(table, conn)} d"
            f" USING (SELECT {source} FROM dual) s"
            f" ON ({on_sql})"
            f" WHEN MATCHED THEN UPDATE SET {update_sql}"
            f" WHEN NOT MATCHED THEN INSERT ({insert_cols}) VALUES ({insert_vals})"
        )

    if k == "sqlserver":
        alias_cols = ", ".join(q(alias, conn) for alias in aliases)
        on_sql = " AND ".join(
            f"d.{q(key, conn)} = s.{q(index[key], conn)}" for key in keys
        )
        update_sql = ", ".join(
            f"d.{q(c, conn)} = s.{q(index[c], conn)}" for c in updatable
        )
        insert_cols = ", ".join(q(c, conn) for c in columns)
        insert_vals = ", ".join(f"s.{q(index[c], conn)}" for c in columns)
        return (
            f"MERGE INTO {q(table, conn)} AS d"
            f" USING (VALUES ({placeholders})) AS s ({alias_cols})"
            f" ON ({on_sql})"
            f" WHEN MATCHED THEN UPDATE SET {update_sql}"
            f" WHEN NOT MATCHED THEN INSERT ({insert_cols}) VALUES ({insert_vals});"
        )

    raise ValueError(f"上传不支持驱动：{k}")


def write_rows_sql(conn, table: str, db_columns: Sequence[str], batch_column: str) -> str:
    cols = list(db_columns) + [batch_column]
    col_sql = ", ".join(q(c, conn) for c in cols)
    placeholders = ", ".join(["%s"] * len(cols))
    return f"INSERT INTO {q(table, conn)} ({col_sql}) VALUES ({placeholders})"


def batch_where_sql(conn, batch_column: str) -> str:
    col = q(batch_column, conn)
    return f"{col} = %s AND {col} IS NOT NULL"


def key_in_condition(
    conn, key_columns: Sequence[str], groups: int
) -> tuple[str, int]:
    """`(k1,k2) IN ((...))`；SQL Server 用 OR 展开。返回 (condition, 参数个数)。"""
    keys = list(key_columns)
    arity = len(keys)
    if arity == 0 or groups <= 0:
        return "1 = 0", 0
    cols = ", ".join(q(c, conn) for c in keys)
    if kind(conn) == "sqlserver":
        one = "(" + " AND ".join(f"{q(c, conn)} = %s" for c in keys) + ")"
        return "(" + " OR ".join([one] * groups) + ")", arity * groups
    row = "(" + ", ".join(["%s"] * arity) + ")"
    return (
        f"({cols}) IN (" + ", ".join([row] * groups) + ")",
        arity * groups,
    )


def key_chunk(conn, arity: int) -> int:
    """单条 IN 里放多少个键组合（驱动参数/元组上限）。"""
    k = kind(conn)
    if k == "oracle":
        return max(1, 900 // max(1, arity))
    if k == "sqlserver":
        return max(1, 2000 // max(1, arity))
    if k == "postgresql":
        return max(1, 5000 // max(1, arity))
    return 500


@contextmanager
def table_import_lock(conn, table: str, timeout: int):
    """同一张表的写入串行化；拿不到锁抛 ValueError（调用方转中文错误）。"""
    k = kind(conn)
    name = import_lock_name(table)
    release_sql: str | None = None
    release_params: tuple = ()

    if k == "mysql":
        row = _fetchone(conn, "SELECT GET_LOCK(%s, %s) AS locked", (name, timeout))
        if not row or row.get("locked") not in (1, True):
            raise ValueError("lock_busy")
        release_sql, release_params = "SELECT RELEASE_LOCK(%s)", (name,)
    elif k == "postgresql":
        row = _fetchone(conn, "SELECT pg_try_advisory_lock(hashtext(%s)) AS locked", (name,))
        if not row or not row.get("locked"):
            raise ValueError("lock_busy")
        release_sql, release_params = "SELECT pg_advisory_unlock(hashtext(%s))", (name,)
    elif k == "sqlserver":
        row = _fetchone(
            conn,
            "DECLARE @r int;"
            " EXEC @r = sp_getapplock @Resource=%s, @LockMode='Exclusive',"
            " @LockOwner='Session', @LockTimeout=%s;"
            " SELECT @r AS result;",
            (name, int(timeout) * 1000),
        )
        result = row.get("result") if row else None
        if result is None or int(result) not in (0, 1):
            raise ValueError("lock_busy")
        release_sql = "EXEC sp_releaseapplock @Resource=%s, @LockOwner='Session'"
        release_params = (name,)
    elif k == "oracle":
        lock_id = zlib.crc32(name.encode("utf-8")) & 0x3FFFFFFF
        try:
            row = _fetchone(
                conn,
                "SELECT DBMS_LOCK.REQUEST(%s, 6, %s) AS result FROM dual",
                (lock_id, int(timeout)),
            )
        except Exception as exc:  # noqa: BLE001 —— 多半是没有 DBMS_LOCK 执行权限
            raise ValueError("lock_unavailable") from exc
        result = int((row or {}).get("result") or 0)
        if result not in (0, 4):  # 0=granted, 4=already owned
            raise ValueError("lock_busy")
        release_sql = "SELECT DBMS_LOCK.RELEASE(%s) AS result FROM dual"
        release_params = (lock_id,)
    else:
        raise ValueError(f"上传不支持驱动：{k}")

    try:
        yield
    finally:
        if release_sql:
            try:
                with conn.cursor() as cur:
                    cur.execute(release_sql, release_params)
            except Exception:  # noqa: BLE001 —— 释放失败不顶掉原始异常
                pass


__all__ = [
    "batch_column",
    "batch_where_sql",
    "build_upsert_sql",
    "import_lock_name",
    "key_chunk",
    "key_in_condition",
    "kind",
    "q",
    "row_get",
    "table_import_lock",
    "unique_key_columns",
    "write_rows_sql",
]
