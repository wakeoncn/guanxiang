"""SQL 校验（P2）：只读 + 表/列白名单。

权限约束由注入器（P1）强制并入，此处校验 LLM 生成的 SQL 是否
语法正确、只读、且只访问授权表/列。
"""

from __future__ import annotations

from sqlglot import exp
from sqlglot.errors import ParseError

from app.datasource.dialect import parse_sql


def parse(sql: str) -> exp.Expression:
    """解析为 AST（按当前查询源的方言）。"""
    return parse_sql(sql)


def extract_tables(ast: exp.Expression) -> set[str]:
    """提取 SQL 引用的表名（去库名前缀、排除 CTE 别名）。"""
    cte_names = {c.alias for c in ast.find_all(exp.CTE) if c.alias}
    return {
        t.name for t in ast.find_all(exp.Table)
        if t.name and t.name not in cte_names
    }


def extract_columns(ast: exp.Expression) -> set[str]:
    """提取 SQL 引用的真实列名（排除 SELECT 别名，避免 ORDER BY 别名被误判）。"""
    aliases = {a.alias for a in ast.find_all(exp.Alias) if a.alias}
    return {
        c.name for c in ast.find_all(exp.Column)
        if c.name and c.name not in aliases
    }


def validate(
    sql: str,
    allowed_tables: set[str],
    allowed_columns: set[str] | None = None,
) -> tuple[bool, list[str]]:
    """校验 SQL：语法 + 只读 + 表白名单 + 列白名单（可选）。

    返回 (ok, errors)；errors 为空即通过。
    """
    if not sql or not sql.strip():
        return False, ["SQL 为空：模型未生成可执行的查询语句"]
    try:
        ast = parse(sql)
    except ParseError as e:
        return False, [f"SQL 语法错误：{e}"]

    errors: list[str] = []

    # 只读：顶层必须是 SELECT（含 WITH 的 CTE）
    if not isinstance(ast, exp.Select):
        errors.append(f"禁止非 SELECT 语句：{type(ast).__name__}")

    for t in sorted(extract_tables(ast)):
        if t not in allowed_tables:
            errors.append(f"表不在白名单：{t}")

    if allowed_columns is not None:
        for c in sorted(extract_columns(ast)):
            if c not in allowed_columns:
                errors.append(f"列不在白名单：{c}")

    return (not errors), errors
