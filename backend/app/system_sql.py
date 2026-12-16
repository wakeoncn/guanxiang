"""系统库 SQL 的方言无关片段。

系统库业务代码原先直接写 MySQL 的 `ON DUPLICATE KEY UPDATE` /
`INSERT IGNORE` / `<=>`。SQLite 兼容层能翻译其中一部分，但 PostgreSQL
需要显式的冲突目标；与其在运行时猜唯一键，不如在调用点把键列写清楚。

支持的系统库后端：mysql / sqlite / postgresql。Oracle/SQL Server 不作系统库。
"""

from __future__ import annotations

import re
from typing import Iterable, Mapping, Sequence

from app.datasource.drivers.base import get_spec, quote_identifier

_SIMPLE = re.compile(r"^[a-z_][a-z0-9_]*$")
# 这些词在 PostgreSQL/MySQL 里裸写会有歧义；系统库的表/列名目前都不命中，
# 但保留兜底，避免以后加列时踩坑。
_RESERVED = frozenset({
    "all", "and", "as", "by", "case", "check", "column", "constraint", "create",
    "delete", "distinct", "drop", "else", "end", "exists", "false", "from",
    "group", "having", "in", "index", "insert", "into", "is", "join", "key",
    "limit", "not", "null", "offset", "on", "or", "order", "primary", "select",
    "table", "then", "true", "union", "unique", "update", "user", "values",
    "when", "where",
})


def _driver(driver: str | None) -> str:
    key = get_spec(driver).key
    if key not in {"mysql", "sqlite", "postgresql"}:
        raise ValueError(f"系统库不支持驱动：{key}")
    return key


def quote_if_needed(name: str, driver: str | None = None) -> str:
    """简单小写标识符裸写（保持旧 SQL 文本），其余按驱动引用。"""
    text = str(name)
    if _SIMPLE.match(text) and text not in _RESERVED:
        return text
    return quote_identifier(text, driver)


def _q(name: str, driver: str) -> str:
    return quote_if_needed(name, driver)


def _list(items: Iterable[str]) -> str:
    return ", ".join(items)


def excluded_ref(driver: str | None, column: str) -> str:
    """冲突行中「待插入值」的引用：MySQL `VALUES(col)`，PG `EXCLUDED.col`，SQLite `excluded.col`。"""
    kind = _driver(driver)
    if kind == "mysql":
        return f"VALUES({_q(column, kind)})"
    word = "EXCLUDED" if kind == "postgresql" else "excluded"
    return f"{word}.{_q(column, kind)}"


def upsert_sql(
    driver: str | None,
    table: str,
    columns: Sequence[str],
    values_sql: Sequence[str],
    key_columns: Sequence[str],
    updates: Mapping[str, str] | None = None,
    update_columns: Sequence[str] | None = None,
) -> str:
    """生成幂等 upsert。

    - `values_sql` 是原始占位/常量表达式（如 `%s`、`NULL`、`'apply'`、`1`）；
    - `update_columns` 列用「待插入值」覆盖；`updates` 可追加常量赋值；
    - 两者都不给时，更新除键列外的全部列；
    - `update_columns=[]` 且 `updates={}` 表示冲突时不做任何更新（DO NOTHING）。
    """
    kind = _driver(driver)
    if not columns or len(columns) != len(values_sql):
        raise ValueError("upsert 列与值数量不一致")
    keys = list(key_columns)
    if not keys:
        raise ValueError("upsert 必须显式给出键列")
    col_sql = _list(_q(c, kind) for c in columns)
    val_sql = _list(values_sql)

    assignments: dict[str, str] = {}
    if updates is not None:
        assignments.update(updates)
    if update_columns is not None:
        for column in update_columns:
            assignments[column] = excluded_ref(kind, column)
    if updates is None and update_columns is None:
        for column in columns:
            if column not in set(keys):
                assignments[column] = excluded_ref(kind, column)

    head = f"INSERT INTO {_q(table, kind)} ({col_sql}) VALUES ({val_sql})"
    if kind == "mysql":
        assigns = _list(f"{_q(c, kind)} = {expr}" for c, expr in assignments.items())
        if not assigns:
            first = _q(keys[0], kind)
            assigns = f"{first} = {first}"
        return f"{head} ON DUPLICATE KEY UPDATE {assigns}"

    conflict = _list(_q(c, kind) for c in keys)
    if not assignments:
        return f"{head} ON CONFLICT ({conflict}) DO NOTHING"
    assigns = _list(f"{_q(c, kind)} = {expr}" for c, expr in assignments.items())
    return f"{head} ON CONFLICT ({conflict}) DO UPDATE SET {assigns}"


def insert_ignore_sql(
    driver: str | None,
    table: str,
    columns: Sequence[str],
    values_sql: Sequence[str],
) -> str:
    kind = _driver(driver)
    if not columns or len(columns) != len(values_sql):
        raise ValueError("insert ignore 列与值数量不一致")
    col_sql = _list(_q(c, kind) for c in columns)
    val_sql = _list(values_sql)
    if kind == "mysql":
        return f"INSERT IGNORE INTO {_q(table, kind)} ({col_sql}) VALUES ({val_sql})"
    if kind == "sqlite":
        return f"INSERT OR IGNORE INTO {_q(table, kind)} ({col_sql}) VALUES ({val_sql})"
    return (
        f"INSERT INTO {_q(table, kind)} ({col_sql}) VALUES ({val_sql})"
        " ON CONFLICT DO NOTHING"
    )


def null_safe_eq(driver: str | None, left: str, right: str) -> str:
    """NULL 安全等值：MySQL `<=>`；PostgreSQL `IS NOT DISTINCT FROM`；SQLite `IS`。"""
    kind = _driver(driver)
    if kind == "mysql":
        return f"{left} <=> {right}"
    if kind == "sqlite":
        return f"{left} IS {right}"
    return f"{left} IS NOT DISTINCT FROM {right}"


__all__ = [
    "excluded_ref",
    "insert_ignore_sql",
    "null_safe_eq",
    "quote_if_needed",
    "upsert_sql",
]
