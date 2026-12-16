"""元数据内省（G3）：扫系统目录 + 每表采样若干行，喂给 AI 提语义。

两条安全约束：

1. **表名/列名一律走严格引用**：内省拿到的表名来自数据库，不是用户输入，
   但「来自数据库」不等于可信——一个名叫 ``t_a` WHERE 1=1 -- `` 的表就能把
   采样语句改写掉。按驱动引用并拒绝引号字符，两道一起上。

2. **采样强制行数上限**：内省要的是「这列长什么样」，不是全表。
   给一张千万行的表做全扫，接入动作本身就成了生产事故。

驱动差异只在「查哪张系统表」与「怎么限行」；采样统一走
`app.datasource.dialect.wrap_select`（LIMIT / FETCH FIRST / TOP）。
"""

from __future__ import annotations

from app.datasource import dialect
from app.datasource.drivers import base
from app.datasource.registry import InvalidDatasourceError

# 采样行数：够看出列语义（日期格式、枚举值、金额量级）就够了
DEFAULT_SAMPLE_ROWS = 5
MAX_SAMPLE_ROWS = 50
# 单次内省最多看多少张表：一次接入几千张表的库，AI 也提不出有用的东西
MAX_TABLES = 500

# MySQL 标识符上限 64 字符；这里收得更紧，超长名一律当异常输入处理
_MAX_IDENT_LEN = 64


def _driver(conn) -> str:
    return getattr(conn, "driver", "mysql") or "mysql"


def quote_ident(name: str, driver: str | None = None) -> str:
    """标识符 → 当前驱动的安全引用；非法名直接拒绝（不尝试转义）。"""
    try:
        return base.quote_identifier_strict(
            name, driver or dialect.current_driver(), max_len=_MAX_IDENT_LEN
        )
    except base.UnsupportedDriverError as exc:
        raise InvalidDatasourceError(
            f"非法的表名或列名：{str(name)[:32]!r}（含引号、控制字符或长度超限）"
        ) from exc


def _rows(cur) -> list[dict]:
    # Oracle 未加引号的列别名会返回大写键；统一小写，调用方只认一套键名。
    rows = []
    for row in cur.fetchall() or []:
        item = dict(row)
        rows.append({str(key).lower(): value for key, value in item.items()})
    return rows


def _database_for_mysql() -> str:
    from app.datasource.routing import business_database

    return business_database()


def list_tables(conn, db_name: str) -> list[dict]:
    """库里的基表清单（表名 + 表注释 + 估算行数）。"""
    kind = _driver(conn)
    if kind == "sqlite":
        sql = (
            "SELECT name AS table_name, '' AS table_comment, 0 AS table_rows"
            " FROM sqlite_master"
            " WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            " ORDER BY name LIMIT %s"
        )
        with conn.cursor() as cur:
            cur.execute(sql, (MAX_TABLES,))
            return _rows(cur)

    if kind == "postgresql":
        schema = getattr(conn, "schema", "") or db_name or "public"
        sql = (
            "SELECT c.relname AS table_name,"
            " COALESCE(obj_description(c.oid, 'pg_class'), '') AS table_comment,"
            " GREATEST(c.reltuples::bigint, 0) AS table_rows"
            " FROM pg_class c"
            " JOIN pg_namespace n ON n.oid = c.relnamespace"
            " WHERE n.nspname = %s AND c.relkind IN ('r', 'p')"
            " ORDER BY c.relname LIMIT %s"
        )
        with conn.cursor() as cur:
            cur.execute(sql, (schema, MAX_TABLES))
            return _rows(cur)

    if kind == "oracle":
        owner = getattr(conn, "schema", "") or str(db_name or "").upper()
        sql = (
            "SELECT t.table_name AS table_name,"
            " NVL(c.comments, '') AS table_comment,"
            " NVL(t.num_rows, 0) AS table_rows"
            " FROM all_tables t"
            " LEFT JOIN all_tab_comments c"
            "   ON c.owner = t.owner AND c.table_name = t.table_name"
            " WHERE t.owner = %s"
            f" ORDER BY t.table_name FETCH FIRST {MAX_TABLES} ROWS ONLY"
        )
        with conn.cursor() as cur:
            cur.execute(sql, (owner,))
            return _rows(cur)

    if kind == "sqlserver":
        sql = (
            "SELECT TABLE_NAME AS table_name, '' AS table_comment, 0 AS table_rows"
            " FROM INFORMATION_SCHEMA.TABLES"
            " WHERE TABLE_CATALOG = DB_NAME() AND TABLE_TYPE = 'BASE TABLE'"
            f" ORDER BY TABLE_NAME OFFSET 0 ROWS FETCH NEXT {MAX_TABLES} ROWS ONLY"
        )
        with conn.cursor() as cur:
            cur.execute(sql)
            return _rows(cur)

    sql = (
        "SELECT TABLE_NAME AS table_name, TABLE_COMMENT AS table_comment,"
        " TABLE_ROWS AS table_rows"
        " FROM information_schema.TABLES"
        " WHERE TABLE_SCHEMA = %s AND TABLE_TYPE = 'BASE TABLE'"
        " ORDER BY TABLE_NAME LIMIT %s"
    )
    with conn.cursor() as cur:
        cur.execute(sql, (str(db_name), MAX_TABLES))
        return _rows(cur)


def describe_table(conn, db_name: str, table: str) -> list[dict]:
    """一张表的列定义（按列序）。"""
    kind = _driver(conn)
    if kind == "sqlite":
        sql = (
            "SELECT name AS column_name, type AS data_type,"
            " '' AS column_comment,"
            " CASE WHEN \"notnull\" = 0 THEN 'YES' ELSE 'NO' END AS is_nullable,"
            " CASE WHEN pk = 1 THEN 'PRI' ELSE '' END AS column_key"
            " FROM pragma_table_info(%s) ORDER BY cid"
        )
        with conn.cursor() as cur:
            cur.execute(sql, (str(table),))
            return _rows(cur)

    if kind == "postgresql":
        schema = getattr(conn, "schema", "") or db_name or "public"
        sql = (
            "SELECT a.attname AS column_name,"
            " format_type(a.atttypid, a.atttypmod) AS data_type,"
            " COALESCE(col_description(a.attrelid, a.attnum), '') AS column_comment,"
            " CASE WHEN a.attnotnull THEN 'NO' ELSE 'YES' END AS is_nullable,"
            " CASE WHEN EXISTS ("
            "   SELECT 1 FROM pg_index i"
            "    WHERE i.indrelid = a.attrelid AND i.indisprimary"
            "      AND a.attnum = ANY(i.indkey)"
            " ) THEN 'PRI' ELSE '' END AS column_key"
            " FROM pg_attribute a"
            " JOIN pg_class c ON c.oid = a.attrelid"
            " JOIN pg_namespace n ON n.oid = c.relnamespace"
            " WHERE n.nspname = %s AND c.relname = %s"
            "   AND a.attnum > 0 AND NOT a.attisdropped"
            " ORDER BY a.attnum"
        )
        with conn.cursor() as cur:
            cur.execute(sql, (schema, str(table)))
            return _rows(cur)

    if kind == "oracle":
        owner = getattr(conn, "schema", "") or str(db_name or "").upper()
        sql = (
            "SELECT c.column_name AS column_name,"
            " c.data_type AS data_type,"
            " NVL(cc.comments, '') AS column_comment,"
            " c.nullable AS is_nullable,"
            " CASE WHEN pk.column_name IS NOT NULL THEN 'PRI' ELSE '' END AS column_key"
            " FROM all_tab_columns c"
            " LEFT JOIN all_col_comments cc"
            "   ON cc.owner = c.owner AND cc.table_name = c.table_name"
            "  AND cc.column_name = c.column_name"
            " LEFT JOIN ("
            "   SELECT cols.owner, cols.table_name, cols.column_name"
            "     FROM all_constraints cons"
            "     JOIN all_cons_columns cols"
            "       ON cols.owner = cons.owner AND cols.constraint_name = cons.constraint_name"
            "    WHERE cons.constraint_type = 'P' AND cons.status = 'ENABLED'"
            " ) pk ON pk.owner = c.owner AND pk.table_name = c.table_name"
            "      AND pk.column_name = c.column_name"
            " WHERE c.owner = %s AND c.table_name = %s"
            " ORDER BY c.column_id"
        )
        with conn.cursor() as cur:
            cur.execute(sql, (owner, str(table)))
            return _rows(cur)

    if kind == "sqlserver":
        sql = (
            "SELECT c.COLUMN_NAME AS column_name, c.DATA_TYPE AS data_type,"
            " '' AS column_comment, c.IS_NULLABLE AS is_nullable,"
            " CASE WHEN pk.COLUMN_NAME IS NOT NULL THEN 'PRI' ELSE '' END AS column_key"
            " FROM INFORMATION_SCHEMA.COLUMNS c"
            " LEFT JOIN ("
            "   SELECT k.COLUMN_NAME"
            "     FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS t"
            "     JOIN INFORMATION_SCHEMA.KEY_COLUMN_USAGE k"
            "       ON k.CONSTRAINT_NAME = t.CONSTRAINT_NAME"
            "      AND k.TABLE_SCHEMA = t.TABLE_SCHEMA"
            "    WHERE t.CONSTRAINT_TYPE = 'PRIMARY KEY'"
            "      AND k.TABLE_NAME = %s"
            "      AND k.TABLE_CATALOG = DB_NAME()"
            "      AND k.TABLE_SCHEMA = SCHEMA_NAME()"
            " ) pk ON pk.COLUMN_NAME = c.COLUMN_NAME"
            " WHERE c.TABLE_CATALOG = DB_NAME() AND c.TABLE_NAME = %s"
            " ORDER BY c.ORDINAL_POSITION"
        )
        with conn.cursor() as cur:
            cur.execute(sql, (str(table), str(table)))
            return _rows(cur)

    sql = (
        "SELECT COLUMN_NAME AS column_name, DATA_TYPE AS data_type,"
        " COLUMN_COMMENT AS column_comment, IS_NULLABLE AS is_nullable,"
        " COLUMN_KEY AS column_key"
        " FROM information_schema.COLUMNS"
        " WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s"
        " ORDER BY ORDINAL_POSITION"
    )
    with conn.cursor() as cur:
        cur.execute(sql, (str(db_name), str(table)))
        return _rows(cur)


def sample_rows(conn, table: str, *, limit: int = DEFAULT_SAMPLE_ROWS) -> list[dict]:
    """采样若干行（只读 SELECT，行数钳制在 1~MAX_SAMPLE_ROWS）。"""
    try:
        size = int(limit)
    except (TypeError, ValueError):
        size = DEFAULT_SAMPLE_ROWS
    size = max(1, min(size, MAX_SAMPLE_ROWS))
    kind = _driver(conn)
    sql = f"SELECT * FROM {quote_ident(table, kind)}"
    wrapped = dialect.wrap_select(sql, limit=size, driver=kind)
    with conn.cursor() as cur:
        cur.execute(wrapped)
        return _rows(cur)


def table_has_column(
    conn, table: str, column: str, *, db_name: str | None = None
) -> bool:
    """目标表是否有该列（大小写不敏感；注册权限维度前核对）。"""
    if db_name is None:
        db_name = _database_for_mysql() if _driver(conn) == "mysql" else ""
    rows = describe_table(conn, db_name, table)
    wanted = str(column or "").strip().lower()
    for row in rows:
        if str(row.get("column_name") or "").lower() == wanted:
            return True
        # 兼容旧查询形状：COUNT(*) AS c > 0 表示列存在
        count = row.get("c")
        if count is not None and int(count or 0) > 0:
            return True
    return False


def describe_with_samples(
    conn, db_name: str, table: str, *, sample: int = DEFAULT_SAMPLE_ROWS
) -> dict:
    """一表的内省包（列 + 采样）。采样失败不算整表失败：拿不到数据也要能提列语义。"""
    columns = describe_table(conn, db_name, table)
    try:
        rows = sample_rows(conn, table, limit=sample)
        sample_error = None
    except Exception as e:  # noqa: BLE001 —— 无权限/表被锁都属常见，不该毁掉整张表
        rows = []
        sample_error = type(e).__name__
    return {"table_name": table, "columns": columns, "sample_rows": rows,
            "sample_error": sample_error}
