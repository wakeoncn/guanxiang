"""共享查询防线：权限注入 + 只读执行 + 语义层元数据读取。

G0 随聊天链路退役，这些函数从问数编排器（app.query.orchestrator，已删除）
原样抽出，供分析接口（app/analysis/service.py）与后续管理端查询共用。

安全原则：权限由后端强制并入——即使调用方（LLM 或技能）忽略权限约束，
enforce_permission 也会在最终 SQL 上追加权限 JOIN（只收紧不放大，
任何情况下都不会越权）。
"""

from __future__ import annotations

import logging
import secrets
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

import config
from app.datasource import dialect
from app.permission.injector import (
    PERM_ENTITY_COL,
    PERM_MEMBER_COL,
    PERM_MONTH_COL,
    PERM_YEAR_COL,
    build_permission_join,
    quote_identifier,
)
from app.permission.resolver import build_period_filter
from app.permission.rules import RESOLVE_MAPPED, RulePlan

logger = logging.getLogger(__name__)

# 权限解析表：由 enforce_permission 注入，不进白名单。
PERMISSION_TABLE = config.PERMISSION_SCOPE_TABLE

# 执行结果行数上限（防一次性拉爆内存 / 超时）。
MAX_RESULT_ROWS = 1000


class PermissionInjectionError(Exception):
    """无法定位事实表、权限注入失败（拒绝执行，最小权限兜底）。"""


def _mark_params(sql: str) -> tuple[str, int, str]:
    """把 %s 占位符替换为 sqlglot 可解析的随机标识符，返回 (marked, count, token)。

    token 每次调用随机生成，避免与调用方 SQL 文本（如字符串字面量 '__P0__'）冲突。
    """
    token = f"__P{secrets.token_hex(4)}_"
    parts = sql.split("%s")
    count = len(parts) - 1
    out = []
    for i in range(count):
        out.append(parts[i])
        out.append(f"{token}{i}__")
    out.append(parts[-1])
    return "".join(out), count, token


def _restore_params(sql: str, count: int, token: str) -> str:
    """把随机占位标识符还原为 %s。"""
    result = sql
    for i in range(count):
        result = result.replace(f"{token}{i}__", "%s")
    return result


def _pick_perm_alias(ast: exp.Expression) -> str:
    """选择一个与调用方已用别名不冲突的权限子查询别名。"""
    used = {t.alias_or_name.lower() for t in ast.find_all(exp.Table) if t.alias_or_name}
    used |= {c.alias.lower() for c in ast.find_all(exp.CTE) if c.alias}
    used |= {s.alias.lower() for s in ast.find_all(exp.Subquery) if s.alias}
    alias = "_perm"
    index = 1
    while alias.lower() in used:
        alias = f"_perm{index}"
        index += 1
    return alias


def _find_fact_table(ast: exp.Expression, tables: set[str]) -> tuple[str | None, exp.Select | None]:
    """在 AST 中找到首个引用的「业务对象维度表」，返回 (别名, 所属 SELECT)。

    tables 为「含业务对象+年月列」的事实表集合（权限 JOIN 可锚定的对象）。
    按 SQL 中的出现顺序返回第一个命中项；JOIN 里即使目标表在前，也会正确锚到业务对象表。
    """
    if not tables:
        return None, None
    for t in ast.find_all(exp.Table):
        if t.name in tables:
            owner = t.find_ancestor(exp.Select)
            if owner is not None:
                return t.alias_or_name, owner
    return None, None


def entity_bearing_tables(
    columns: list[dict],
    entity_col: str = config.PERMISSION_SCOPE_COLUMN,
    year_col: str = "year",
    month_col: str = "month",
) -> set[str]:
    """从列元数据推出「含业务对象+年月列」的表集合（行级权限 JOIN 的锚定对象）。

    只有同时具备业务对象列、年列、月列的事实表才能承载业务对象级权限 JOIN；
    纯目标表（无业务对象列）不在其列。
    列名匹配大小写不敏感（MySQL 列名不区分大小写）。
    """
    col_names = columns_by_table(columns)
    wanted = {entity_col.lower(), year_col.lower(), month_col.lower()}
    return {t for t, names in col_names.items() if wanted <= names}


def columns_by_table(columns: list[dict]) -> dict[str, set[str]]:
    """列元数据 → {表名: {小写列名}}。"""
    col_names: dict[str, set[str]] = {}
    for c in columns:
        col_names.setdefault(c["table_name"], set()).add(c["column_name"].lower())
    return col_names


def enforce_permission(
    sql: str,
    *,
    target_table: str | None = None,
    entity_tables: set[str] | None = None,
    roles: list,
    user_name: str,
    user_phone: str,
    year_months: list[tuple[int, int]] | None,
    entity_col: str = config.PERMISSION_SCOPE_COLUMN,
    year_col: str = "year",
    month_col: str = "month",
) -> tuple[str, list]:
    """把权限 JOIN 强制并入调用方 SQL。

    返回 (final_sql, params)：
      - 集团身份（无业务对象约束）→ 原样返回 (sql, [])
      - 无任何有效身份   → 权限子查询 `WHERE 1 = 0`，结果集为空（最小权限）
      - 否则             → 在业务对象事实表后追加权限子查询 JOIN

    entity_tables 为「含业务对象+年月列」的事实表集合（可由 entity_bearing_tables
    从列元数据推出）。SQL 未引用其中任何一张（纯目标/组织级查询，无业务对象维度可约束）
    则跳过注入；语法错误仍抛 PermissionInjectionError。
    未显式传 entity_tables 时退化为单表语义（target_table 即唯一事实表），兼容旧调用。
    """
    try:
        ast = dialect.parse_sql(sql)
    except ParseError as e:
        raise PermissionInjectionError(f"SQL 语法错误，拒绝注入权限：{e}") from e

    if entity_tables is None:
        entity_tables = {target_table} if target_table else set()
    fact_alias, owner = _find_fact_table(ast, entity_tables)
    if fact_alias is None or owner is None:
        # SQL 未引用任何业务对象维度表 → 无行级约束可加（纯目标/维度查询），跳过
        return sql, []

    join_sql, params = build_permission_join(
        roles,
        user_name,
        user_phone,
        year_months,
        entity_col=entity_col,
        year_col=year_col,
        month_col=month_col,
        fact_alias=fact_alias,
        perm_alias=_pick_perm_alias(ast),
    )
    if join_sql is None:
        return sql, []  # 集团全量，无需业务对象约束

    marked, count, token = _mark_params(join_sql)
    wrapper = dialect.parse_sql(f"SELECT * FROM __dummy__ __d__ {marked}")
    join_node = wrapper.args["joins"][0]

    joins = list(owner.args.get("joins") or [])
    joins.append(join_node)
    owner.args["joins"] = joins

    final_sql = dialect.render_sql(ast)
    return _restore_params(final_sql, count, token), params


# --------------------------------------------------------------------------- #
# G1：通用维度值规则注入
# --------------------------------------------------------------------------- #

@dataclass
class RuleInjection:
    """维度规则注入结果。

    denied=True 时调用方**不应执行 SQL**：用户在该域存在强管控维度但无可见范围
    （denied_dimensions），或有规则却无法在该查询上落地（unenforceable_dimensions，
    例如查询的表没有该维度列）——两种都必须返回空结果，绝不能放行未过滤数据。
    """

    sql: str
    params: list = field(default_factory=list)
    applied: tuple[str, ...] = ()
    denied_dimensions: tuple[str, ...] = ()
    unenforceable_dimensions: tuple[str, ...] = ()

    @property
    def denied(self) -> bool:
        return bool(self.denied_dimensions or self.unenforceable_dimensions)

    @property
    def injected(self) -> bool:
        return bool(self.applied)


def _qualify_table(table: str) -> str:
    """业务库表引用：按驱动加库名/模式限定，防调用方用同名 CTE/别名遮蔽。"""
    return dialect.table_ref(table)


def qualify_sales_table(table: str) -> str:
    """业务库表引用的公开入口（服务端自建 SQL 用，如权限预览计数）。"""
    return _qualify_table(table)


def _build_mapped_join(
    dimension_filter,
    year_months: list[tuple[int, int]] | None,
    *,
    fact_alias: str,
    perm_alias: str,
    entity_col: str,
    year_col: str,
    month_col: str,
) -> tuple[str, list]:
    """mapped 维度：维度值 → 成员行的权限子查询 JOIN（结构同旧注入器，锚定对象改为维度注册表）。"""
    if year_months is None:
        period_cond, period_params = "1 = 1", []
    else:
        period_cond, period_params = build_period_filter(year_months)

    placeholders = ", ".join(["%s"] * len(dimension_filter.values))
    where = f"{quote_identifier(dimension_filter.column)} IN ({placeholders})"
    if period_cond:
        where = f"{where} AND {period_cond}"

    fact = quote_identifier(fact_alias)
    perm = quote_identifier(perm_alias)
    member = quote_identifier(PERM_MEMBER_COL)
    join_sql = f"""
JOIN (
  SELECT DISTINCT
         {quote_identifier(dimension_filter.resolve_column)} AS {member},
         {quote_identifier(year_col)} AS {quote_identifier(PERM_YEAR_COL)},
         {quote_identifier(month_col)} AS {quote_identifier(PERM_MONTH_COL)}
    FROM {_qualify_table(dimension_filter.resolve_table)}
   WHERE {where}
) AS {perm}
  ON {fact}.{quote_identifier(entity_col)} = {perm}.{member}
 AND {fact}.{quote_identifier(year_col)} = {perm}.{quote_identifier(PERM_YEAR_COL)}
 AND {fact}.{quote_identifier(month_col)} = {perm}.{quote_identifier(PERM_MONTH_COL)}
"""
    return join_sql, list(dimension_filter.values) + period_params


def enforce_dimension_rules(
    sql: str,
    *,
    plan: RulePlan,
    columns: list[dict],
    year_months: list[tuple[int, int]] | None = None,
    entity_col: str = config.PERMISSION_SCOPE_COLUMN,
    year_col: str = "year",
    month_col: str = "month",
) -> RuleInjection:
    """把维度值权限规则强制并入调用方 SQL（只收紧不放大）。

    - direct 维度：约束列所在表若出现在 SQL 中 → 在该 SELECT 上追加 `列 IN (...)`；
    - mapped 维度：锚定业务对象事实表 → 追加权限子查询 JOIN（复用旧注入框架）；
    - 有规则但查询里找不到可约束的表/列 → unenforceable（调用方按拒绝处理，
      绝不静默放行）；
    - governed 维度无规则 → denied_dimensions（调用方返回空结果）。

    columns 为域内列元数据（sys_column_meta 行），用于判定表是否含某维度列、
    以及哪些表是业务对象事实表（可承载 mapped JOIN）。
    """
    try:
        ast = dialect.parse_sql(sql)
    except ParseError as e:
        raise PermissionInjectionError(f"SQL 语法错误，拒绝注入权限：{e}") from e

    if plan.denies_all:
        return RuleInjection(sql=sql, denied_dimensions=plan.denied_dimensions)

    by_table = columns_by_table(columns)
    bearing = entity_bearing_tables(columns, entity_col, year_col, month_col)
    sql_tables = list(ast.find_all(exp.Table))

    applied: list[str] = []
    unenforceable: list[str] = []
    pending: list[tuple[int, str, list]] = []  # (占位符数, token, params)
    params: list = []

    # ① mapped 维度：JOIN 必须排在 WHERE 之前，故先注入；参数顺序与 SQL 文本顺序一致
    for f in plan.filters:
        if not f.is_mapped:
            continue
        fact_alias, owner = _find_fact_table(ast, bearing)
        if fact_alias is None or owner is None:
            unenforceable.append(f.dimension_key)
            continue
        join_sql, join_params = _build_mapped_join(
            f, year_months,
            fact_alias=fact_alias,
            perm_alias=_pick_perm_alias(ast),
            entity_col=entity_col,
            year_col=year_col,
            month_col=month_col,
        )
        marked, count, token = _mark_params(join_sql)
        wrapper = dialect.parse_sql(f"SELECT * FROM __dummy__ __d__ {marked}")
        joins = list(owner.args.get("joins") or [])
        joins.append(wrapper.args["joins"][0])
        owner.args["joins"] = joins
        pending.append((count, token, join_params))
        applied.append(f.dimension_key)

    # ② direct 维度：在「含该维度列」的表所属 SELECT 上追加 WHERE 条件
    for f in plan.filters:
        if f.is_mapped:
            continue
        wanted = f.column.lower()
        candidates = [
            t for t in sql_tables
            if wanted in by_table.get(t.name, set())
        ]
        if not candidates:
            unenforceable.append(f.dimension_key)
            continue
        # 优先锚定业务对象事实表（同一张表既是事实表又含该维度列时语义最明确）
        chosen = next((t for t in candidates if t.name in bearing), candidates[0])
        owner = chosen.find_ancestor(exp.Select)
        if owner is None:
            unenforceable.append(f.dimension_key)
            continue
        placeholders = ", ".join(["%s"] * len(f.values))
        cond = (
            f"{quote_identifier(chosen.alias_or_name)}."
            f"{quote_identifier(f.column)} IN ({placeholders})"
        )
        marked, count, token = _mark_params(cond)
        cond_node = sqlglot.parse_one(
            marked, into=exp.Condition, read=dialect.sqlglot_dialect()
        )
        # copy=False 才能就地改写（默认 copy=True 只返回副本，AST 不变）
        owner.where(cond_node, copy=False)
        pending.append((count, token, list(f.values)))
        applied.append(f.dimension_key)

    if not applied:
        return RuleInjection(
            sql=sql,
            denied_dimensions=plan.denied_dimensions,
            unenforceable_dimensions=tuple(unenforceable),
        )

    # 只在最后序列化一次再还原占位符：中途还原会引入 %s，再次 parse 会被当成取模运算符
    final_sql = dialect.render_sql(ast)
    for count, token, part in pending:
        params.extend(part)
        final_sql = _restore_params(final_sql, count, token)

    return RuleInjection(
        sql=final_sql,
        params=params,
        applied=tuple(applied),
        denied_dimensions=plan.denied_dimensions,
        unenforceable_dimensions=tuple(unenforceable),
    )


# --------------------------------------------------------------------------- #
# 语义层元数据读取（IO）
# --------------------------------------------------------------------------- #

def load_table_meta(conn, domain_id: int | None = None) -> list[dict]:
    sql = "SELECT table_name, business_name FROM sys_table_meta WHERE enabled = 1"
    params: list = []
    if domain_id is not None:
        sql += " AND (domain_id = %s OR domain_id IS NULL)"
        params.append(domain_id)
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def load_columns_for_tables(conn, tables: list[str]) -> list[dict]:
    """加载表池内所有启用表的列元数据（跨表 JOIN 需要全池列字典）。"""
    if not tables:
        return []
    placeholders = ", ".join(["%s"] * len(tables))
    sql = (
        "SELECT table_name, column_name, column_comment, sample_values"
        f" FROM sys_column_meta WHERE table_name IN ({placeholders})"
    )
    with conn.cursor() as cur:
        cur.execute(sql, list(tables))
        return cur.fetchall()


def load_enabled_metrics(conn, domain_id: int | None = None) -> list[dict]:
    sql = (
        "SELECT metric_name, definition, prompt_template, table_refs"
        " FROM sys_metric_def WHERE status = 1"
    )
    params: list = []
    if domain_id is not None:
        sql += " AND (domain_id = %s OR domain_id IS NULL)"
        params.append(domain_id)
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def load_disabled_metric_names(conn) -> list[str]:
    """停用指标的指标名列表（用于兜底提示：问题命中未启用口径时明确告知）。"""
    sql = "SELECT metric_name FROM sys_metric_def WHERE status = 0"
    with conn.cursor() as cur:
        cur.execute(sql)
        return [r["metric_name"] for r in cur.fetchall() if r.get("metric_name")]


# --------------------------------------------------------------------------- #
# 只读执行
# --------------------------------------------------------------------------- #

def _json_safe(value):
    """把 MySQL 返回的非 JSON 类型转成可序列化值。"""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, timedelta):
        return str(value)  # MySQL TIME 列
    if isinstance(value, (bytes, bytearray)):
        return value.hex()  # BLOB/BIT/BINARY 列
    return value


def execute_readonly_ex(
    conn, sql: str, params: list, max_rows: int = MAX_RESULT_ROWS
) -> tuple[list[str], list[dict], bool]:
    """执行只读查询，返回 (列名列表, 行数据列表, 是否截断)。

    多取一行探测截断：超过 max_rows 时 truncated=True，数据截到 max_rows。
    """
    with conn.cursor() as cur:
        cur.execute(sql, params)
        fetched = cur.fetchmany(max_rows + 1)
        columns = [d[0] for d in cur.description] if cur.description else []
    truncated = len(fetched) > max_rows
    rows = [{k: _json_safe(v) for k, v in r.items()} for r in fetched[:max_rows]]
    return columns, rows, truncated
