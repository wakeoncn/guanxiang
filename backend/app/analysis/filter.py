"""维度筛选式数据查询（G4-3）：调用方给「表 + 列 + 筛选值」，SQL 由服务端生成。

为什么单独一个模块而不是复用 `/api/analysis/query`：那条路径接受**调用方给的
SQL**，靠十重校验兜底；这一条根本不让调用方碰 SQL——表、列、操作符都在服务端
白名单里，值只作为字面量交给 sqlglot 转义。生成出来的 SQL 仍然走
`run_analysis_query`，四层防线一条不少（白名单 / 权限注入 / 只读执行 / 审计）。

三条硬规则：
  1. **表与列必须是本域登记过的**（按登记时的写法比对）：未登记的表/列不是
     「隐藏字段」，而是「不该被这条路径访问」；
  2. **「包含」用 LOCATE 不用 LIKE**：用户输入的 % 和 _ 是普通字符，
     不需要教他怎么转义，也没法靠通配符把整张表扫出来；
  3. **行数有上限**：列表页是给人看的，不是导出通道。
"""

from __future__ import annotations

import re

from sqlglot import exp

from app.analysis.service import AnalysisPermissionError, run_analysis_query
from app.datasource import dialect as sql_dialect
from app.domain.service import has_domain_perm
from app.query.guard import load_columns_for_tables, load_table_meta

# 列表页行数：默认每页 20（界面可翻页），硬上限 500（再多就不是「看一眼」了）
DEFAULT_ROWS = 20
MAX_ROWS = 500

# 翻页偏移上限：MySQL 的 OFFSET 是「先扫后丢」，越翻越慢；
# 这一页本来就是「看一眼」，不是导出通道，深翻页直接截到上限。
MAX_OFFSET = 50_000

# 每列最多比较多少个值（IN 列表），以及最多几个筛选条件
MAX_VALUES_PER_FILTER = 200
MAX_FILTERS = 20

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

_OPERATORS = frozenset({"eq", "in", "like", "gte", "lte"})


class FilterQueryError(Exception):
    """筛选条件无法变成合法查询（422）：表/列未登记、操作符未知、缺少值等。"""


def _check_ident(name: str, kind: str) -> str:
    """标识符白名单：只允许常规列名/表名写法。

    即便调用方传了能骗过正则的字符串，后面还有「必须命中登记表/列」这一关，
    以及 `run_analysis_query` 的白名单与 AST 校验——这里是第一道，不是唯一一道。
    """
    text = (name or "").strip()
    if not _IDENT_RE.match(text):
        raise FilterQueryError(f"{kind}名称不合法：{name!r}")
    return text


def _condition(column: str, op: str, values: list[str]) -> exp.Expression:
    target = exp.column(column)
    if op not in _OPERATORS:
        raise FilterQueryError(f"不支持的筛选方式：{op}")
    if not values:
        raise FilterQueryError(f"筛选条件「{column}」没有值")
    if len(values) > MAX_VALUES_PER_FILTER:
        raise FilterQueryError(f"筛选条件「{column}」一次最多 {MAX_VALUES_PER_FILTER} 个值")
    if op == "in":
        return exp.In(
            this=target,
            expressions=[exp.Literal.string(str(v)) for v in values],
        )
    first = str(values[0])
    if op == "like":
        # 「包含」：由方言层渲染成 LOCATE/STRPOS/INSTR/CHARINDEX，
        # 搜索串是纯文本，% 和 _ 不会被当成通配符
        return sql_dialect.contains_expression(column, first)
    literal = exp.Literal.string(first)
    if op == "eq":
        return exp.EQ(this=target, expression=literal)
    if op == "gte":
        return exp.GTE(this=target, expression=literal)
    return exp.LTE(this=target, expression=literal)


def clamp_rows(limit: int | None) -> int:
    try:
        value = int(limit if limit is not None else DEFAULT_ROWS)
    except (TypeError, ValueError):
        value = DEFAULT_ROWS
    return max(1, min(value, MAX_ROWS))


def clamp_offset(offset: int | None) -> int:
    try:
        value = int(offset if offset is not None else 0)
    except (TypeError, ValueError):
        value = 0
    return max(0, min(value, MAX_OFFSET))


def build_filter_sql(
    table: str,
    columns: list[str],
    filters: list[dict],
    limit: int | None = None,
    offset: int | None = None,
) -> str:
    """把「表 + 列 + 筛选值」渲染成一条 SELECT（SQL 由 sqlglot 生成，值已转义）。"""
    table = _check_ident(table, "表")
    if not columns:
        raise FilterQueryError("请至少选择一列")
    if len(filters) > MAX_FILTERS:
        raise FilterQueryError(f"筛选条件最多 {MAX_FILTERS} 个")

    select = (
        exp.select(*[exp.column(_check_ident(c, "列")) for c in columns])
        .from_(exp.Table(this=exp.Identifier(this=table)))
    )
    for item in filters:
        column = _check_ident(item.get("column", ""), "列")
        select = select.where(
            _condition(column, str(item.get("op") or "eq"), list(item.get("values") or []))
        )
    # 翻页必须有确定的顺序：没有 ORDER BY 时 MySQL 不保证两次查询的行序一致，
    # 翻页就可能重复或漏掉行。按「用户选中的列」排序——这些正是结果里唯一可见的
    # 信息，键值相同的行在界面上本来就无法区分；代价是可能多一次排序。
    select = select.order_by(*[exp.column(_check_ident(c, "列")) for c in columns])
    select = select.limit(clamp_rows(limit))
    skip = clamp_offset(offset)
    if skip:
        select = select.offset(skip)
    return sql_dialect.render_sql(select, identify=True)


def _canonical(names: list[str], registered: dict[str, str], kind: str) -> list[str]:
    """按登记名精确落地：MySQL 列名大小写不敏感，白名单比对却区分大小写。"""
    result: list[str] = []
    for name in names:
        key = (name or "").strip().lower()
        canonical = registered.get(key)
        if canonical is None:
            raise FilterQueryError(f"{kind}未登记，无法查询：{name}")
        result.append(canonical)
    return result


def run_filter_query(
    sys_conn,
    sales_conn,
    *,
    user_id: int,
    domain_id: int,
    table: str,
    columns: list[str],
    filters: list[dict],
    limit: int | None = None,
    offset: int | None = None,
    year_months: list[tuple[int, int]] | None = None,
    purpose: str | None = None,
    is_admin: bool = False,
    api_key_id: int | None = None,
) -> dict:
    """校验表/列归属 → 生成 SQL → 复用分析查询的四层防线执行。

    分页：`limit` 是每页行数，`offset` 是跳过的行数。为了不额外发一条 COUNT(*)
    （全表扫描一次只为算个总数，代价太冤），实际 SQL 多取一行（`LIMIT n+1`）：
    真取到 n+1 行就说明还有下一页，返回时把多的一行切掉。
    响应里带上 `limit` / `offset` / `has_more`，`sql` 是实际执行的那条（含 n+1），
    与审计里记的 SQL 完全一致——界面上要能对得上，不然「生成的 SQL」就只是装饰。
    """
    # 域权限先判：没有该域权限的人，不该从「表未登记」这种报错里反推出表名单
    if not is_admin and not has_domain_perm(sys_conn, user_id, domain_id):
        raise AnalysisPermissionError("你无此数据域权限")

    tables = load_table_meta(sys_conn, domain_id)
    allowed = {str(t["table_name"]).lower(): str(t["table_name"]) for t in tables}
    target = allowed.get((table or "").strip().lower())
    if target is None:
        raise FilterQueryError(f"表不在本数据域内，无法查询：{table}")

    columns_meta = load_columns_for_tables(sys_conn, [target])
    registered = {
        str(c["column_name"]).lower(): str(c["column_name"]) for c in columns_meta
    }
    if not registered:
        raise FilterQueryError(
            f"表 {target} 尚未登记列元数据，无法查询；请联系管理员补录后重试"
        )

    canonical_columns = _canonical(columns, registered, "列")
    canonical_filters = [
        {**item, "column": _canonical([item.get("column", "")], registered, "列")[0]}
        for item in filters
    ]

    page_size = clamp_rows(limit)
    page_offset = clamp_offset(offset)
    sql = build_filter_sql(
        target, canonical_columns, canonical_filters, page_size + 1, page_offset
    )
    result = run_analysis_query(
        sys_conn,
        sales_conn,
        user_id=user_id,
        domain_id=domain_id,
        sql=sql,
        year_months=year_months,
        purpose=purpose or f"【数据查询】{target}",
        is_admin=is_admin,
        api_key_id=api_key_id,
    )
    rows = list(result.get("rows") or [])
    has_more = len(rows) > page_size
    result["rows"] = rows[:page_size]
    result["row_count"] = len(result["rows"])
    result["limit"] = page_size
    result["offset"] = page_offset
    # 分页之后「截断」由 has_more 表达：一页就是这么多行，不存在「只返回了前 N 行」
    result["has_more"] = has_more
    result["truncated"] = False
    return result
