"""业务查询的方言入口（唯一处）。

所有「按数据库类型不同」的 SQL 生成都从这里走：
- sqlglot 解析/渲染；
- 标识符引用与库名/模式限定；
- 字面量转义；
- 结果行数包装（LIMIT / FETCH FIRST / TOP）；
- 「包含」条件（LOCATE / POSITION / INSTR / CHARINDEX）；
- 期间过滤（SQL Server 不支持多列 IN 行构造器）。

当前驱动来自 `app.datasource.routing.business_dialect()`（contextvars）。
没有打开连接（测试/脚本）时默认 mysql，与改造前行为一致。
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import sqlglot
from sqlglot import exp

from app.datasource.drivers import base
from app.datasource.routing import (
    business_database,
    business_dialect,
    business_qualifiers,
    business_schema,
)


def current_driver() -> str:
    return business_dialect()


def sqlglot_dialect(driver: str | None = None) -> str:
    return base.get_spec(driver or current_driver()).sqlglot_dialect


def parse_sql(sql: str, driver: str | None = None) -> exp.Expression:
    """按当前驱动解析 SQL（解析失败由调用方决定拒绝）。"""
    return sqlglot.parse_one(sql, read=sqlglot_dialect(driver))


def render_sql(
    ast: exp.Expression, driver: str | None = None, *, identify: bool = False
) -> str:
    return ast.sql(dialect=sqlglot_dialect(driver), identify=identify)


_DIALECT_HINTS = {
    "mysql": (
        "[SQL 方言] MySQL / MariaDB\n"
        "- 日期用 DATE_FORMAT / STR_TO_DATE；不要用 to_char / date_trunc\n"
        "- 字符串拼接用 CONCAT；空值用 IFNULL；分页用 LIMIT\n"
        "- 标识符可用反引号；表/列名以 schema 输出为准"
    ),
    "postgresql": (
        "[SQL 方言] PostgreSQL\n"
        "- 标识符用双引号（不要反引号）；字符串拼接用 ||\n"
        "- 日期用 date_trunc / to_char；空值用 COALESCE；分页用 LIMIT\n"
        "- 类型转换可用 CAST 或 ::type；不要用 IFNULL / DATE_FORMAT"
    ),
    "oracle": (
        "[SQL 方言] Oracle\n"
        "- 没有 LIMIT：分页用 FETCH FIRST n ROWS ONLY 或 ROWNUM\n"
        "- 日期用 TO_CHAR / TRUNC；空值用 NVL；字符串拼接用 ||\n"
        "- 表/列名按 schema 输出原样使用；schema 里的小写名需要用双引号包裹"
    ),
    "sqlserver": (
        "[SQL 方言] SQL Server\n"
        "- 分页用 TOP (n) 或 OFFSET ... FETCH NEXT；字符串拼接用 CONCAT 或 +\n"
        "- 空值用 ISNULL；日期用 DATEPART / FORMAT；标识符用方括号\n"
        "- 不要用反引号 / LIMIT / IFNULL"
    ),
    "sqlite": (
        "[SQL 方言] SQLite 只读库\n"
        "- 日期用 strftime('%Y-%m', 列) / strftime('%Y', 列)；"
        "不要用 DATE_FORMAT、CURDATE、NOW\n"
        "- 字符串拼接用 ||，没有 CONCAT；空值用 IFNULL(列, 0)\n"
        "- 类型转换用 CAST(列 AS INTEGER / REAL)；取整用 ROUND\n"
        "- 其余使用标准 SQL：SELECT / JOIN / WHERE / GROUP BY / HAVING / "
        "ORDER BY / LIMIT"
    ),
}


def dialect_hint(driver: str | None = None) -> str:
    kind = driver or current_driver()
    return _DIALECT_HINTS.get(kind, _DIALECT_HINTS["mysql"])


def driver_for_domain(sys_conn, domain_id: int | None) -> str:
    """某数据域实际会用的驱动（用于 schema 接口的方言提示）。"""
    try:
        from app.datasource import registry

        row = registry.source_for_domain(sys_conn, domain_id)
        if row:
            return registry.driver_of(row)
    except Exception:  # noqa: BLE001 —— 没配查询源时按默认方言展示
        pass
    return current_driver()


def quote_identifier(name, driver: str | None = None) -> str:
    return base.quote_identifier(name, driver or current_driver())


def table_ref(
    table: str,
    *,
    driver: str | None = None,
    database: str | None = None,
    schema: str | None = None,
) -> str:
    """表引用：按驱动决定是否加库名/模式前缀。"""
    kind = driver or current_driver()
    if database is None:
        database = business_database()
    if schema is None:
        schema = business_schema()
    parts: list[str] = []
    if kind == "mysql":
        if database:
            parts.append(database)
    elif kind == "postgresql":
        if schema:
            parts.append(schema)
    elif kind == "sqlserver":
        if database:
            parts.append(database)
        if schema:
            parts.append(schema)
    # Oracle / SQLite：不加前缀（Oracle 当前用户即 schema）
    parts.append(table)
    return ".".join(quote_identifier(part, kind) for part in parts)


def allowed_qualifiers(driver: str | None = None) -> set[str]:
    """允许出现在表限定前缀里的库名/模式名（小写）。"""
    kind = driver or current_driver()
    names = set(business_qualifiers())
    if kind == "oracle":
        names.add(business_schema().lower())
    return {name for name in names if name}


def table_prefixes(table: exp.Table) -> set[str]:
    """sqlglot Table 节点的限定前缀（catalog/db，小写去空）。"""
    return {
        str(value or "").strip().lower()
        for value in (table.catalog, table.db)
        if str(value or "").strip()
    }


def _kind(driver: str | None) -> str:
    return base.get_spec(driver or current_driver()).key


def literal(value, driver: str | None = None) -> str:
    """值 → 当前方言的 SQL 字面量（权限参数内联用，不依赖驱动转义函数）。"""
    kind = _kind(driver)
    dialect = sqlglot_dialect(kind)
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        if kind == "postgresql":
            return "TRUE" if value else "FALSE"
        return "1" if value else "0"
    if isinstance(value, (int, float, Decimal)):
        return exp.Literal.number(str(value)).sql(dialect=dialect)
    if isinstance(value, datetime):
        return exp.Literal.string(value.isoformat(sep=" ")).sql(dialect=dialect)
    if isinstance(value, date):
        return exp.Literal.string(value.isoformat()).sql(dialect=dialect)
    return exp.Literal.string(str(value)).sql(dialect=dialect)


def contains_expression(column: str, value: str, driver: str | None = None) -> exp.Expression:
    """「列包含文本」：由 sqlglot 渲染成各驱动的等价函数。"""
    return exp.GT(
        this=exp.StrPosition(
            this=exp.column(column),
            substr=exp.Literal.string(str(value)),
        ),
        expression=exp.Literal.number(0),
    )


def period_filter(
    year_months: list[tuple[int, int]] | None, driver: str | None = None
) -> tuple[str, list]:
    """[(year, month), ...] → 期间条件（SQL Server 不支持多列 IN 行构造器）。"""
    if not year_months:
        return "1 = 0", []
    if len(year_months) == 1:
        y, m = year_months[0]
        return "(year = %s AND month = %s)", [y, m]
    if _kind(driver) == "sqlserver":
        parts = ["(year = %s AND month = %s)"] * len(year_months)
        params = [value for ym in year_months for value in ym]
        return "(" + " OR ".join(parts) + ")", params
    placeholders = ", ".join(["(%s, %s)"] * len(year_months))
    params = [value for ym in year_months for value in ym]
    return f"(year, month) IN ({placeholders})", params


def wrap_select(
    sql: str,
    *,
    limit: int,
    timeout_ms: int = 30_000,
    driver: str | None = None,
) -> str:
    """结果行数硬上限（服务端，不只靠 fetchmany）。"""
    kind = driver or current_driver()
    body = sql.strip().rstrip(";").strip()
    if kind == "mysql":
        return (
            f"SELECT /*+ MAX_EXECUTION_TIME({timeout_ms}) */ *"
            f" FROM ({body}) __analysis__ LIMIT {limit}"
        )
    if kind in {"postgresql", "sqlite"}:
        return f"SELECT * FROM ({body}) __analysis__ LIMIT {limit}"
    if kind == "oracle":
        return f"SELECT * FROM ({body}) __analysis__ FETCH FIRST {limit} ROWS ONLY"
    if kind == "sqlserver":
        return f"SELECT TOP ({limit}) * FROM ({body}) AS __analysis__"
    raise base.UnsupportedDriverError("数据源类型不受支持")


__all__ = [
    "allowed_qualifiers",
    "contains_expression",
    "current_driver",
    "dialect_hint",
    "driver_for_domain",
    "literal",
    "parse_sql",
    "period_filter",
    "quote_identifier",
    "render_sql",
    "sqlglot_dialect",
    "table_prefixes",
    "table_ref",
    "wrap_select",
]
