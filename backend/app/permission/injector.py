"""权限 SQL 注入器。

权限不依赖 LLM 自觉：后端生成权限 SQL 片段，校验后强制并入最终 SQL。
  A. 权限子查询 JOIN（默认）
  B. 临时表物化（下级对象很多时）
分类维度单独追加 category IN (...)。
"""

from __future__ import annotations

import config
from app.datasource import dialect
from app.permission.resolver import build_period_filter, build_scope_filter

# 临时表名（会话级，连接内唯一）
TEMP_SCOPE_TABLE = "user_visible_entities"

# 权限解析表（在业务库）
PERMISSION_TABLE = config.PERMISSION_SCOPE_TABLE
PERMISSION_SCOPE_COLUMN = config.PERMISSION_SCOPE_COLUMN


def _permission_table_ref() -> str:
    """权限表引用：按驱动加库名/模式限定，防止调用方用同名 CTE/别名遮蔽。"""
    return dialect.table_ref(PERMISSION_TABLE)


def quote_identifier(identifier) -> str:
    """按当前驱动安全引用标识符（反引号 / 双引号 / 方括号）。"""
    return dialect.quote_identifier(identifier)


# 兼容旧内部调用名
_quote = quote_identifier


# 权限子查询输出的唯一列名（避开事实表同名列，防止 1052 列名歧义）
PERM_ENTITY_COL = "__perm_entity"
PERM_YEAR_COL = "__perm_year"
PERM_MONTH_COL = "__perm_month"
# 通用维度解析子查询的成员键列名
PERM_MEMBER_COL = "__perm_member"


def build_permission_join(
    roles,
    user_name,
    user_phone,
    year_months,
    entity_col=PERMISSION_SCOPE_COLUMN,
    year_col="year",
    month_col="month",
    fact_alias="f",
    perm_alias="p",
):
    """方式 A：权限子查询 JOIN。

    返回 (join_sql, params)；全量身份（无对象约束）返回 (None, [])。
    """
    cond, params = build_scope_filter(roles, user_name, user_phone)
    if cond is None:
        return None, []
    if year_months is None:
        period_cond, period_params = "1 = 1", []
    else:
        period_cond, period_params = build_period_filter(year_months)

    fact = _quote(fact_alias)
    perm = _quote(perm_alias)
    scope_col = _quote(PERMISSION_SCOPE_COLUMN)
    join_sql = f"""
JOIN (
  SELECT DISTINCT
         {scope_col} AS {_quote(PERM_ENTITY_COL)},
         year        AS {_quote(PERM_YEAR_COL)},
         month       AS {_quote(PERM_MONTH_COL)}
    FROM {_permission_table_ref()}
   WHERE {cond} AND {period_cond}
) AS {perm}
  ON {fact}.{_quote(entity_col)} = {perm}.{_quote(PERM_ENTITY_COL)}
 AND {fact}.{_quote(year_col)} = {perm}.{_quote(PERM_YEAR_COL)}
 AND {fact}.{_quote(month_col)} = {perm}.{_quote(PERM_MONTH_COL)}
"""
    return join_sql, params + period_params


def build_category_filter(categories, category_col=config.PERMISSION_CATEGORY_COLUMN):
    """分类维度过滤。

    - 有分类 → category_col IN (%s,...)
    - 无分类权限 → "1 = 0"（最小权限）
    """
    if not categories:
        return "1 = 0", []
    placeholders = ", ".join(["%s"] * len(categories))
    return f"{category_col} IN ({placeholders})", list(categories)


def load_category_perms(conn, user_id: int) -> list[str]:
    """sys_user_category_perm 取有效分类列表。"""
    sql = (
        "SELECT category FROM sys_user_category_perm"
        " WHERE user_id = %s AND status = 1"
    )
    with conn.cursor() as cur:
        cur.execute(sql, (user_id,))
        return [r["category"] for r in cur.fetchall()]


def materialize_entities(
    conn,
    roles,
    user_name,
    user_phone,
    year_months,
    tmp_table=TEMP_SCOPE_TABLE,
) -> str:
    """方式 B：在 conn 上建 TEMPORARY TABLE 物化可见业务对象，返回表名。"""
    cond, params = build_scope_filter(roles, user_name, user_phone)
    period_cond, period_params = build_period_filter(year_months)
    where = " AND ".join(c for c in (cond, period_cond) if c)

    create_sql = f"""
    CREATE TEMPORARY TABLE {tmp_table} (
      year SMALLINT NOT NULL,
      month TINYINT NOT NULL,
      entity_name VARCHAR(200) NOT NULL,
      KEY idx_ymt (year, month, entity_name)
    )
    """
    insert_sql = f"""
    INSERT INTO {tmp_table} (year, month, entity_name)
    SELECT DISTINCT year, month, {_quote(PERMISSION_SCOPE_COLUMN)}
      FROM {_permission_table_ref()}
     WHERE {where}
    """
    with conn.cursor() as cur:
        cur.execute(create_sql)
        cur.execute(insert_sql, params + period_params)
    return tmp_table
