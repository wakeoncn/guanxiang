"""分析查询服务（「数据库分析」技能的中间层）。

与问数引擎共用同一套防线：域权限 → 表/列白名单 → 权限注入 → 只读执行。
区别在于 SQL 来源：问数由 LLM 生成，这里由调用方（AI 工具/技能）直接提供，
因此四层校验全部强制执行，绝不信任调用方的 SQL。

安全要点：
  - 只读：validate 顶层必须 SELECT（含 WITH/CTE），表白名单 = 域内启用表池；
  - 结构约束：拒绝 UNION / SELECT * / 系统变量 / 危险函数 / 锁 / 跨库 / 保留名；
  - 权限锚定：业务对象事实表只允许单次引用；权限 JOIN 由服务器强制注入，
    以字面量内联参数，绕过调用方 SQL 的命名空间与 % 格式化；
  - 资源保护：MAX_EXECUTION_TIME 超时 + LIMIT 行数硬上限 + fetchmany 截断探测；
  - 审计：record_query 按绑定用户归因（fail-safe，不影响主流程）。
"""

from __future__ import annotations

import re
import time

import config
from sqlglot import exp

from app.audit import record_query
from app.datasource import dialect as sql_dialect
from app.datasource.routing import business_conn_for_domain
from app.domain.service import DomainNotFoundError, get_domain, has_domain_perm
from app.permission.resolver import require_active_user
from app.permission.rules import build_rule_plan, load_dimensions, resolve_rules
from app.query.guard import (
    PermissionInjectionError,
    enforce_dimension_rules,
    execute_readonly_ex,
    load_columns_for_tables,
    load_disabled_metric_names,
    load_enabled_metrics,
    load_table_meta,
    entity_bearing_tables,
)
from app.query.validator import extract_tables, parse, validate

# 结果行数上限（与问数引擎一致）
MAX_ANALYSIS_ROWS = 1000
# 单次查询执行超时（毫秒，MySQL 优化器提示）
QUERY_TIMEOUT_MS = 30_000

# 保留标识符：调用方不得用同名 CTE/派生表/别名遮蔽权限表（MySQL CTE 优先于基表）
RESERVED_IDENTIFIERS = frozenset({config.PERMISSION_SCOPE_TABLE})

# 危险函数 / 系统信息函数：分析查询不需要，统一拒绝
BLOCKED_FUNCTIONS = frozenset({
    "SLEEP", "BENCHMARK", "LOAD_FILE", "GET_LOCK", "RELEASE_LOCK",
    "RELEASE_ALL_LOCKS", "IS_FREE_LOCK", "IS_USED_LOCK", "MASTER_POS_WAIT",
    "USER", "CURRENT_USER", "SESSION_USER", "SYSTEM_USER", "DATABASE",
    "SCHEMA", "VERSION", "CONNECTION_ID",
})
# 各驱动额外的危险函数（只读分析不需要；会阻塞连接/读文件/发网络请求）
_DRIVER_BLOCKED_FUNCTIONS = {
    "postgresql": frozenset({
        "PG_SLEEP", "CURRENT_SETTING", "SET_CONFIG", "PG_READ_FILE",
        "PG_READ_BINARY_FILE", "LO_IMPORT", "LO_EXPORT", "DBLINK",
        "PG_ADVISORY_LOCK", "PG_ADVISORY_UNLOCK", "PG_TERMINATE_BACKEND",
    }),
    "oracle": frozenset({
        "DBMS_LOCK", "UTL_HTTP", "UTL_FILE", "UTL_TCP", "UTL_INADDR",
        "DBMS_PIPE", "DBMS_SCHEDULER",
    }),
    "sqlserver": frozenset({
        "WAITFOR", "XP_CMDSHELL", "OPENROWSET", "OPENQUERY", "OPENDATASOURCE",
    }),
}
# 系统变量（@@x）/ 当前库等节点
BLOCKED_NODE_NAMES = frozenset({"SessionParameter", "CurrentUser", "CurrentSchema"})

# sqlglot 解析错误里的 ANSI 下划线转义（前端/AI 展示前剥离）
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


class AnalysisPermissionError(Exception):
    """无数据域权限（403）。"""


class AnalysisSqlError(Exception):
    """SQL 未通过校验（422），errors 为逐条中文原因。"""

    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        super().__init__("; ".join(errors))


class AnalysisIdentityError(Exception):
    """账号不可用或手机号缺失，无法执行行级权限校验（403）。"""


def _escape_percent_in_strings(sql: str) -> str:
    """把 SQL 字符串字面量里的 % 转义为 %%。

    目的：区分「用户文本里的 %s」与「enforce_permission 注入的 %s 占位符」，
    使 _inline_params 可以安全地按序替换；替换完成后再由
    _unescape_percent_in_strings 还原。不动机符（exp.Mod）与注释，避免误伤 `a % b`。
    """
    ast = sql_dialect.parse_sql(sql)
    for literal in list(ast.find_all(exp.Literal)):
        if literal.is_string and "%" in literal.this:
            literal.set("this", literal.this.replace("%", "%%"))
    return sql_dialect.render_sql(ast)


def _reject_multiple_fact_tables(ast: exp.Expression, entity_tables: set[str]) -> None:
    """业务对象事实表在一条 SQL 中只能引用一次（含同一张表多次、或多张不同事实表）。

    enforce_permission 只给「首个」事实表引用注入权限 JOIN；自连接、多 CTE、
    UNION、JOIN 两张事实表等写法会让其余引用绕过行级权限，因此直接拒绝。
    多期对比请用条件聚合（CASE WHEN / 单次扫描）表达。
    """
    if not entity_tables:
        return
    refs = [t.name for t in ast.find_all(exp.Table) if t.name in entity_tables]
    if len(refs) > 1:
        names = "、".join(sorted(set(refs)))
        raise AnalysisSqlError(
            [
                f"业务对象事实表只能引用一次（涉及：{names}）；"
                "请拆分查询或改用条件聚合（CASE WHEN）"
            ]
        )


def _reject_reserved_identifiers(ast: exp.Expression) -> None:
    """拒绝用保留名作 CTE/派生表/表别名（防止遮蔽权限表，见 RESERVED_IDENTIFIERS）。"""
    for node in ast.find_all(exp.CTE):
        if (node.alias or "").lower() in RESERVED_IDENTIFIERS:
            raise AnalysisSqlError(["不允许使用保留名称作为 CTE 名"])
    for node in ast.find_all(exp.Subquery):
        if (node.alias or "").lower() in RESERVED_IDENTIFIERS:
            raise AnalysisSqlError(["不允许使用保留名称作为派生表名"])
    for table in ast.find_all(exp.Table):
        if (table.alias or "").lower() in RESERVED_IDENTIFIERS:
            raise AnalysisSqlError(["不允许使用保留名称作为表别名"])


def _reject_db_qualified_tables(ast: exp.Expression) -> None:
    """只允许访问平台查询源所在库/模式内的表，禁止跨库/跨模式引用。"""
    allowed = sql_dialect.allowed_qualifiers()
    for table in ast.find_all(exp.Table):
        used = sql_dialect.table_prefixes(table)
        if used - allowed:
            raise AnalysisSqlError([f"不允许访问其他数据库的表：{table.name}"])


def _reject_unsafe_constructs(sql: str, ast: exp.Expression) -> None:
    """拒绝可执行注释、系统变量/信息函数、危险函数、锁、SELECT *。

    这些构造虽不越权，但会泄露数据库信息、阻塞连接或绕过列白名单。
    """
    if "/*!" in sql:
        raise AnalysisSqlError(["不支持可执行注释 /*! */"])

    for node in ast.walk():
        type_name = type(node).__name__
        if type_name in BLOCKED_NODE_NAMES:
            raise AnalysisSqlError(["不支持系统变量/当前库等系统信息（如 @@version）"])

    blocked = BLOCKED_FUNCTIONS | _DRIVER_BLOCKED_FUNCTIONS.get(
        sql_dialect.current_driver(), frozenset()
    )
    for node in ast.find_all(exp.Anonymous):
        name = str(node.this or "").upper()
        if name in blocked:
            raise AnalysisSqlError([f"不允许调用函数：{name}"])

    if ast.find(exp.Lock) is not None:
        raise AnalysisSqlError(["不支持 FOR UPDATE / LOCK IN SHARE MODE"])

    for star in ast.find_all(exp.Star):
        if not isinstance(star.parent, exp.Count):
            raise AnalysisSqlError(
                ["不支持 SELECT *，请显式列出需要的列名（COUNT(*) 除外）"]
            )


def _derived_scope_aliases(ast: exp.Expression) -> set[str]:
    """CTE / FROM 派生表中定义的投影别名（这些别名是合法列来源）。"""
    names: set[str] = set()
    for cte in ast.find_all(exp.CTE):
        body = cte.this
        if isinstance(body, exp.Expression):
            names |= {a.alias for a in body.find_all(exp.Alias) if a.alias}
    for subquery in ast.find_all(exp.Subquery):
        # 只认 FROM / JOIN 中的派生表；WHERE 里的标量子查询别名不算列来源
        if isinstance(subquery.parent, (exp.From, exp.Join)):
            names |= {a.alias for a in subquery.find_all(exp.Alias) if a.alias}
    return names


def _strict_column_check(ast: exp.Expression, allowed_columns: set[str]) -> None:
    """严格列白名单（close validator 的「全局别名排除」绕过）。

    允许跳过的情况：
      - ORDER BY / GROUP BY / HAVING 中引用投影别名（如 ORDER BY amount）；
      - CTE / 派生表定义的投影别名（如 WITH t AS (SELECT SUM(x) AS amount ...)）。
    其余列必须命中白名单，防止 `SELECT id_card FROM t WHERE 1=(SELECT 1 AS id_card)`。
    """
    aliases = {a.alias for a in ast.find_all(exp.Alias) if a.alias}
    derived_aliases = _derived_scope_aliases(ast)
    bad: set[str] = set()
    for column in ast.find_all(exp.Column):
        if isinstance(column.this, exp.Star):
            continue  # SELECT * 由 _reject_unsafe_constructs 拒绝
        name = column.name
        if not name or name in allowed_columns:
            continue
        if name in derived_aliases:
            continue
        if name in aliases and not column.table and _is_orderish(column):
            continue
        bad.add(name)
    if bad:
        raise AnalysisSqlError(
            ["列不在白名单：" + "、".join(sorted(bad))]
        )


def _is_orderish(column: exp.Expression) -> bool:
    """列引用是否位于 ORDER BY / GROUP BY / HAVING（允许引用投影别名）。"""
    node = column.parent
    while node is not None:
        if isinstance(node, (exp.Order, exp.Group, exp.Having)):
            return True
        if isinstance(node, exp.Select):
            return False
        node = node.parent
    return False


def _unescape_percent_in_strings(sql: str) -> str:
    """把字符串字面量里的 %% 还原为 %（与 _escape_percent_in_strings 配对）。"""
    ast = sql_dialect.parse_sql(sql)
    for literal in list(ast.find_all(exp.Literal)):
        if literal.is_string and "%%" in literal.this:
            literal.set("this", literal.this.replace("%%", "%"))
    return sql_dialect.render_sql(ast)


def _inline_params(sql: str, params: list) -> str:
    """把权限参数以内联字面量写回 SQL。

    不依赖 pymysql 的 % 格式化（字面 % / 取模 / 注释会让格式化抛异常）。
    进入本函数前已把用户字符串里的 % 转义为 %%，因此剩余的每个 %s 都是
    enforce_permission 注入的占位符，可安全按序替换。
    """
    if not params:
        return sql
    values = [sql_dialect.literal(value) for value in params]
    parts = sql.split("%s")
    if len(parts) - 1 != len(values):
        raise AnalysisSqlError(["权限参数注入异常，已拒绝执行"])
    out = parts[0]
    for value, part in zip(values, parts[1:]):
        out += value + part
    return out


def _wrap_for_execution(
    sql: str,
    timeout_ms: int = QUERY_TIMEOUT_MS,
    limit: int = MAX_ANALYSIS_ROWS,
    *,
    dialect: str = "mysql",
) -> str:
    """外层包装：行数硬上限（服务端，不只靠 fetchmany）。

    MySQL 额外带 `MAX_EXECUTION_TIME` 优化器提示；SQLite 没有这类提示，
    超时由连接适配层（`set_progress_handler`）按墙钟中断。
    fetchmany 只截客户端已拉取的行；外层 LIMIT 让数据库侧也只产出 limit+1 行。
    已实测 MySQL 8.0 与 SQLite 都支持派生表内使用 WITH/CTE。
    """
    return sql_dialect.wrap_select(
        sql, limit=limit + 1, timeout_ms=timeout_ms, driver=dialect
    )


def _load_table_pool(conn, domain_id: int) -> list[dict]:
    """域内启用的表白名单（含全局表），附带渠道/时间范围供 AI 理解数据边界。

    WHERE 与 orchestrator.load_table_meta 的池语义保持一致。
    """
    sql = (
        "SELECT table_name, business_name, channel, date_range"
        " FROM sys_table_meta"
        " WHERE enabled = 1 AND (domain_id = %s OR domain_id IS NULL)"
        " ORDER BY id"
    )
    with conn.cursor() as cur:
        cur.execute(sql, (domain_id,))
        return cur.fetchall()


def _denied_result(
    sql: str, year_months: list[tuple[int, int]] | None, denied_dimensions: tuple[str, ...]
) -> dict:
    """强管控维度无可见范围：不执行查询，返回空结果集（与「无数据」区分靠 notice）。

    不抛 4xx：调用方（AI 工具）拿到的是「该范围无数据」这一事实，
    而非需要改 SQL 的错误；行级权限不泄露任何未授权数据。
    """
    return {
        "columns": [],
        "rows": [],
        "row_count": 0,
        "truncated": False,
        "cost_ms": 0,
        "sql": sql,
        "permission_injected": True,
        "permission_scope": "denied",
        "permission_dimensions": list(denied_dimensions),
        "notice": "当前账号在该数据域没有可见范围，已返回空结果",
        "effective_year_months": year_months,
    }


def run_analysis_query(
    sys_conn,
    sales_conn,
    *,
    user_id: int,
    domain_id: int,
    sql: str,
    year_months: list[tuple[int, int]] | None = None,
    purpose: str | None = None,
    is_admin: bool = False,
    api_key_id: int | None = None,
) -> dict:
    """执行一条调用方提供的只读分析 SQL（四层校验后执行）。

    返回 {columns, rows, row_count, truncated, cost_ms, sql, permission_injected}。
    校验失败抛 AnalysisSqlError；无域权限抛 AnalysisPermissionError。

    取数连接按**数据域**解析：域绑定了数据源就用它，否则用传进来的平台查询源。
    解析放在权限校验之后——没权限的调用方不该触发一次建连（更不该先看到
    连接错误而不是 403）。方言与库名在同一上下文里生效，校验、注入、执行
    看到的都是这个域的查询源。
    """
    # ① 域权限（第一级权限，与 stream_ask 规则一致：管理员放行）
    if not is_admin and not has_domain_perm(sys_conn, user_id, domain_id):
        raise AnalysisPermissionError("你无此数据域权限")

    with business_conn_for_domain(sys_conn, domain_id, sales_conn) as conn:
        return _run_analysis_query(
            sys_conn,
            conn,
            user_id=user_id,
            domain_id=domain_id,
            sql=sql,
            year_months=year_months,
            purpose=purpose,
            is_admin=is_admin,
            api_key_id=api_key_id,
        )


def _run_analysis_query(
    sys_conn,
    sales_conn,
    *,
    user_id: int,
    domain_id: int,
    sql: str,
    year_months: list[tuple[int, int]] | None = None,
    purpose: str | None = None,
    is_admin: bool = False,
    api_key_id: int | None = None,
) -> dict:
    """`run_analysis_query` 的主体：连接与上下文已按域解析完毕。"""
    # ② 域内语义层 = 白名单边界（表池 + 列元数据）
    tables = load_table_meta(sys_conn, domain_id)
    table_names = [t["table_name"] for t in tables]
    columns_meta = load_columns_for_tables(sys_conn, table_names)
    allowed_tables = {t["table_name"] for t in tables}
    allowed_columns = {c["column_name"] for c in columns_meta} or None

    # ③ SQL 校验：SELECT-only（含 WITH/CTE）+ 表/列白名单
    try:
        top_ast = parse(sql)
    except Exception:  # noqa: BLE001 —— 语法错误交给 validate 给出中文提示
        top_ast = None
    if isinstance(top_ast, exp.Union):
        raise AnalysisSqlError(["暂不支持 UNION，请改用条件聚合（CASE WHEN）或拆分为多次查询"])
    ok, errors = validate(sql, allowed_tables, allowed_columns)
    if not ok:
        raise AnalysisSqlError([_ANSI_RE.sub("", e) for e in errors])

    ast = top_ast if top_ast is not None else parse(sql)

    # ③.1 防权限绕过：引用未登记列元数据的表 → 无法判定业务对象维度，拒绝（fail-closed）
    registered = {c["table_name"] for c in columns_meta}
    unregistered = sorted(
        t for t in extract_tables(ast)
        if t in allowed_tables and t not in registered
    )
    if unregistered:
        raise AnalysisSqlError(
            [
                "以下表未登记列元数据，无法校验列白名单与行级权限，"
                "请联系管理员补录后再查询：" + "、".join(unregistered)
            ]
        )

    # ③.2 结构安全：可执行注释 / 系统变量 / 危险函数 / 锁 / SELECT * / 跨库
    _reject_unsafe_constructs(sql, ast)
    _reject_db_qualified_tables(ast)
    _reject_reserved_identifiers(ast)

    # ③.3 严格列白名单（防空别名排除绕过）
    if allowed_columns is not None:
        _strict_column_check(ast, allowed_columns)

    # ③.4 防权限绕过：业务对象事实表只允许单次引用（同表多次或多张不同事实表）
    bearing = entity_bearing_tables(columns_meta)
    _reject_multiple_fact_tables(ast, bearing)
    uses_bearing = any(t.name in bearing for t in ast.find_all(exp.Table))

    # ④ 行级权限身份：账号必须存在且启用（停用账号即便持有有效 Key/JWT 也不得查询）
    try:
        require_active_user(sys_conn, user_id)
    except ValueError as e:
        raise AnalysisIdentityError(
            "账号不可用或已停用，无法执行行级权限校验"
        ) from e

    # ⑤ 通用维度值规则 → 注入计划（维度注册表 × 用户规则；无角色硬编码）
    dimensions = load_dimensions(sys_conn, domain_id)
    plan = build_rule_plan(
        dimensions,
        resolve_rules(sys_conn, user_id, domain_id, dimensions),
        domain_id=domain_id,
    )

    # ⑤.1 强管控维度无可见范围 → 不执行查询，直接空结果（最小权限，fail-closed）
    if plan.denies_all:
        record_query(
            sys_conn,
            user_id=user_id,
            question="【权限拒绝】" + (purpose or sql[:180]),
            sql_text=sql,
            result_rows=0,
            api_key_id=api_key_id,
        )
        return _denied_result(sql, year_months, plan.denied_dimensions)

    # ⑤.2 服务器强制注入维度约束（不信任调用方 SQL，只收紧不放大）
    escaped_sql = _escape_percent_in_strings(sql)
    try:
        injection = enforce_dimension_rules(
            escaped_sql,
            plan=plan,
            columns=columns_meta,
            # None = 不限期间（只按维度规则约束）；期间由调用方 SQL 的 WHERE 自行限定
            year_months=year_months,
        )
    except PermissionInjectionError as e:
        raise AnalysisSqlError([f"SQL 无法注入权限约束：{e}"]) from e

    # ⑤.3 规则无法在该查询上落地（表缺维度列）→ 拒绝执行，绝不静默放行未过滤数据
    if injection.unenforceable_dimensions:
        names = "、".join(injection.unenforceable_dimensions)
        raise AnalysisSqlError(
            [
                f"该查询未包含受管控维度，无法施加行级权限（涉及维度：{names}）；"
                "请改用包含这些维度的表，或联系管理员调整规则"
            ]
        )

    injected = injection.injected
    # 参数内联为字面量：彻底避开 pymysql 的 % 格式化（字面 % / 取模 / 注释均可安全执行）
    final_sql = _inline_params(injection.sql, injection.params)
    final_sql = _unescape_percent_in_strings(final_sql)

    # ⑥ 只读执行（超时 + 行数上限双保险）
    wrapped = _wrap_for_execution(
        final_sql, dialect=getattr(sales_conn, "driver", "mysql")
    )
    started = time.monotonic()
    result_columns, rows, truncated = execute_readonly_ex(sales_conn, wrapped, None)
    cost_ms = int((time.monotonic() - started) * 1000)

    # ⑦ 查询审计（按绑定用户归因；fail-safe）
    record_query(
        sys_conn,
        user_id=user_id,
        question=(purpose or "【数据库分析】" + sql[:180]),
        sql_text=sql,
        result_rows=len(rows),
        cost_ms=cost_ms,
        api_key_id=api_key_id,
    )

    # 重复列名会让 DictCursor 的键变成「表名.列名」，与 columns 不一致
    if len(result_columns) != len(set(result_columns)):
        raise AnalysisSqlError(["结果存在重复列名，请为同名列加别名后重试"])

    return {
        "columns": result_columns,
        "rows": rows,
        "row_count": len(rows),
        "truncated": truncated,
        "cost_ms": cost_ms,
        "sql": sql,
        "permission_injected": injected,
        # 实际生效的权限维度（不含值，便于调用方与审计核对）
        "permission_dimensions": list(injection.applied),
        # entity：结果按组织节点/本人范围过滤；domain：组织级表，无对象级过滤
        "permission_scope": "entity" if uses_bearing else "domain",
        # None 表示权限期间不限（只按身份约束）
        "effective_year_months": year_months,
    }


def load_domain_schema(
    sys_conn,
    *,
    user_id: int,
    domain_id: int,
    table: str | None = None,
    is_admin: bool = False,
) -> dict:
    """域内结构 + 口径（写 SQL 前的权威元数据）。

    返回 {domain, tables: [{table_name, business_name, channel, date_range,
    columns, entity_bearing}], metrics, disabled_metrics}。
    entity_bearing=True 表示该表受行级权限锚定（查询结果会自动按身份过滤）。
    """
    if not is_admin and not has_domain_perm(sys_conn, user_id, domain_id):
        raise AnalysisPermissionError("你无此数据域权限")

    try:
        domain = get_domain(sys_conn, domain_id)
    except DomainNotFoundError:
        # 统一中文 404 文案（默认 str(exc) 只有 id，不适合直接回前端）
        raise DomainNotFoundError("数据域不存在") from None
    pool = _load_table_pool(sys_conn, domain_id)
    if table:
        pool = [t for t in pool if t["table_name"] == table]

    names = [t["table_name"] for t in pool]
    columns_meta = load_columns_for_tables(sys_conn, names)
    by_table: dict[str, list[dict]] = {}
    for c in columns_meta:
        by_table.setdefault(c["table_name"], []).append(
            {
                "column_name": c["column_name"],
                "column_comment": c["column_comment"],
                "sample_values": c["sample_values"],
            }
        )
    bearing = entity_bearing_tables(columns_meta)
    driver = sql_dialect.driver_for_domain(sys_conn, domain_id)

    return {
        "domain": domain,
        "dialect": driver,
        "dialect_hint": sql_dialect.dialect_hint(driver),
        "tables": [
            {
                "table_name": t["table_name"],
                "business_name": t["business_name"],
                "channel": t.get("channel"),
                "date_range": t.get("date_range"),
                "columns": by_table.get(t["table_name"], []),
                "entity_bearing": t["table_name"] in bearing,
            }
            for t in pool
        ],
        "metrics": load_enabled_metrics(sys_conn, domain_id),
        "disabled_metrics": load_disabled_metric_names(sys_conn),
    }
