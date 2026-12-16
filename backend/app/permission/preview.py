"""权限可见范围预览（G1）：把「用户 × 数据域」的规则落地成可核对的计数。

管理端保存规则前必须能回答一个问题：**这样配，这个人到底还能看到多少行？**
配错的代价是「业务看不到数据」或「看到了不该看的」，两种都很难在事后发现。
因此预览不是「估算」——它用与分析查询**完全相同**的注入路径
（同一份 load_dimensions/resolve_rules → build_rule_plan → enforce_dimension_rules），
把权限约束施加到 `SELECT COUNT(*) FROM 表` 上，返回每表的
{total_rows, visible_rows} 与可见维度值分布；管理员再用等价的手工 SQL 核对。

三条安全约定：
  1. 只读：仅 COUNT / GROUP BY，不返回任何明细行；
  2. 有界：表数、分布行数、总查询数都有上限，且每条 SQL 带
     MAX_EXECUTION_TIME —— 预览是给生产库做全表扫描，必须有刹车；
  3. 诚实：无法给出计数时返回 None + skipped_reason，**绝不**用总行数冒充可见行数。
"""

from __future__ import annotations

import logging

from app.datasource import dialect as sql_dialect
from app.permission.injector import quote_identifier
from app.permission.resolver import require_active_user
from app.permission.rules import build_rule_plan, load_dimensions, resolve_rules
from app.query.guard import (
    PermissionInjectionError,
    columns_by_table,
    enforce_dimension_rules,
    load_columns_for_tables,
    load_table_meta,
    qualify_sales_table,
)

logger = logging.getLogger(__name__)

# 单条计数 SQL 的执行上限（毫秒）——预览可能触发全表扫描
COUNT_TIMEOUT_MS = 5_000
# 单次预览最多核对的表数（其余表只列出、不计数）
MAX_PREVIEW_TABLES = 6
# 单次预览最多执行的 SQL 条数（保护生产库）
MAX_PREVIEW_QUERIES = 24
# 每表可见维度值分布的行数上限
MAX_DISTRIBUTION_ROWS = 10
# 响应里回显的规则值个数上限（值本身不是秘密，但避免超长响应）
MAX_SUMMARY_VALUES = 20

REASON_DENIES_ALL = "denies_all"
REASON_UNENFORCEABLE = "unenforceable"
REASON_INJECT_FAILED = "inject_failed"
REASON_COUNT_FAILED = "count_failed"
REASON_BUDGET = "budget"


class PreviewError(Exception):
    """预览无法进行（账号不可用等），端点转 404。"""


def _count_sql(table: str) -> str:
    return (
        f"SELECT COUNT(*) AS __c FROM {qualify_sales_table(table)}"
    )


def _distribution_sql(table: str, column: str) -> str:
    col = quote_identifier(column)
    return (
        f"SELECT {col} AS __dim_value, COUNT(*) AS __c"
        f" FROM {qualify_sales_table(table)}"
        f" GROUP BY {col} ORDER BY __c DESC"
    )


def _scalar(conn, sql: str, params=None):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
    if row is None:
        return None
    if isinstance(row, dict):
        return next(iter(row.values()), None)
    return row[0]


def _count(conn, sql: str, params, budget: dict) -> tuple[int | None, str | None]:
    """执行一次计数，返回 (值, 失败原因)；预算耗尽时不执行。"""
    if budget["left"] <= 0:
        return None, REASON_BUDGET
    budget["left"] -= 1
    wrapped = sql_dialect.wrap_select(
        sql, limit=1, timeout_ms=COUNT_TIMEOUT_MS
    )
    try:
        return _scalar(conn, wrapped, params), None
    except Exception:  # noqa: BLE001 —— 预览失败不影响其他表
        logger.exception("权限预览计数失败：%s", sql[:120])
        return None, REASON_COUNT_FAILED


def _distribution(
    conn, table: str, column: str, *, plan, columns, year_months, budget: dict
) -> list[dict]:
    """可见维度值分布（同一套约束下的 GROUP BY；仅 direct 维度可得）。"""
    sql = _distribution_sql(table, column)
    try:
        injection = enforce_dimension_rules(
            sql, plan=plan, columns=columns, year_months=year_months
        )
    except PermissionInjectionError:
        return []
    if injection.denied:
        return []
    if budget["left"] <= 0:
        return []
    budget["left"] -= 1
    wrapped = sql_dialect.wrap_select(
        injection.sql, limit=MAX_DISTRIBUTION_ROWS, timeout_ms=COUNT_TIMEOUT_MS
    )
    try:
        with conn.cursor() as cur:
            cur.execute(wrapped, injection.params)
            rows = cur.fetchall()
    except Exception:  # noqa: BLE001
        logger.exception("权限预览分布失败：%s", table)
        return []
    out: list[dict] = []
    for row in rows[:MAX_DISTRIBUTION_ROWS]:
        value = row.get("__dim_value")
        out.append(
            {
                "value": value if isinstance(value, (str, int, float)) or value is None
                else str(value),
                "rows": row.get("__c"),
            }
        )
    return out


def _preview_table(
    sales_conn, table: dict, *, plan, columns, by_table, year_months, budget
) -> dict:
    name = table["table_name"]
    row = {
        "table_name": name,
        "business_name": table.get("business_name") or name,
        "total_rows": None,
        "visible_rows": None,
        "enforced": False,
        "skipped_reason": None,
        "unenforceable_dimensions": [],
        "distribution": [],
    }

    # 强管控维度无规则 → 任何查询都是空结果；不必去碰业务库
    if plan.denies_all:
        row["visible_rows"] = 0
        row["skipped_reason"] = REASON_DENIES_ALL
        return row

    base = _count_sql(name)
    try:
        injection = enforce_dimension_rules(
            base, plan=plan, columns=columns, year_months=year_months
        )
    except PermissionInjectionError:
        logger.exception("权限预览注入失败：%s", name)
        row["skipped_reason"] = REASON_INJECT_FAILED
        return row

    # 规则无法在该表落地：给出总行数，可见行数留空（绝不冒充）
    if injection.unenforceable_dimensions:
        row["unenforceable_dimensions"] = list(injection.unenforceable_dimensions)
        row["skipped_reason"] = REASON_UNENFORCEABLE
        row["total_rows"], _ = _count(sales_conn, base, None, budget)
        return row

    # 无约束落地（全量/未管控）→ 只查一次，可见 = 全量
    if not injection.applied:
        total, reason = _count(sales_conn, base, None, budget)
        row["total_rows"] = total
        row["visible_rows"] = total
        row["skipped_reason"] = reason
        return row

    total, _ = _count(sales_conn, base, None, budget)
    visible, reason = _count(
        sales_conn, injection.sql, injection.params, budget
    )
    row["total_rows"] = total
    row["visible_rows"] = visible
    row["enforced"] = visible is not None
    row["skipped_reason"] = reason

    # 分布只对「列就在这张表上」的 direct 维度有意义（mapped 维度取值在解析表）
    direct = [
        f for f in plan.filters
        if not f.is_mapped and f.column in by_table.get(name, set())
    ]
    if direct and visible is not None:
        row["distribution"] = _distribution(
            sales_conn, name, direct[0].column,
            plan=plan, columns=columns, year_months=year_months, budget=budget,
        )
    return row


def preview_user_scope(
    sys_conn,
    sales_conn,
    *,
    user_id: int,
    domain_id: int,
    year_months: list[tuple[int, int]] | None = None,
    max_tables: int = MAX_PREVIEW_TABLES,
) -> dict:
    """预览某用户在某数据域的可见范围（只读计数，不返回明细）。

    返回 {user_id, domain_id, denies_all, denied_dimensions, unrestricted_dimensions,
    filters, tables, tables_truncated, notice}；tables 每项含 total_rows/visible_rows/
    enforced/skipped_reason/unenforceable_dimensions/distribution。
    """
    try:
        require_active_user(sys_conn, user_id)
    except ValueError as e:
        raise PreviewError("用户不存在或已停用，无法预览可见范围") from e

    dimensions = load_dimensions(sys_conn, domain_id)
    rules = resolve_rules(sys_conn, user_id, domain_id)
    plan = build_rule_plan(dimensions, rules, domain_id=domain_id)

    tables = load_table_meta(sys_conn, domain_id)
    columns = load_columns_for_tables(
        sys_conn, [t["table_name"] for t in tables]
    )
    by_table = columns_by_table(columns)

    budget = {"left": MAX_PREVIEW_QUERIES}
    shown = tables[: max(1, int(max_tables))]
    previews = [
        _preview_table(
            sales_conn, t,
            plan=plan, columns=columns, by_table=by_table,
            year_months=year_months, budget=budget,
        )
        for t in shown
    ]

    skipped = {p["skipped_reason"] for p in previews} - {None, REASON_DENIES_ALL}
    if plan.denies_all:
        notice = "该账号在此数据域存在强管控维度但无可见范围，查询将返回空结果"
    elif skipped:
        notice = "部分表无法给出可见行数（见 skipped_reason），请人工核对规则后再保存"
    else:
        notice = "计数已按当前规则施加权限约束；可用等价手工 SQL 核对"

    return {
        "user_id": user_id,
        "domain_id": domain_id,
        "denies_all": plan.denies_all,
        "denied_dimensions": list(plan.denied_dimensions),
        "unrestricted_dimensions": list(plan.unrestricted_dimensions),
        "filters": [
            {
                "dimension_key": f.dimension_key,
                "dimension_name": f.dimension_name,
                "kind": f.kind,
                "values": list(f.values[:MAX_SUMMARY_VALUES]),
                "values_truncated": len(f.values) > MAX_SUMMARY_VALUES,
            }
            for f in plan.filters
        ],
        "tables": previews,
        "tables_truncated": len(tables) > len(shown),
        "queries_left": budget["left"],
        "notice": notice,
    }
