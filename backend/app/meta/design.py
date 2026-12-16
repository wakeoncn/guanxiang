"""首传表设计的生效（G3-2d）：在业务库里建一张新表，并注册上传路由。

这是全平台**唯一**执行 DDL 的地方，所以规矩写得最死：

1. **不执行 LLM 写出的 SQL**。提案里的 `ddl` 字段只是给人看的草案，
   真正执行的语句由 `build_create_table` 按**校验过的列清单**重建
   （约束 5）。LLM 的文本里出现 `; DROP TABLE` 也进不了执行路径。

2. **表名与列名走白名单正则**，类型走类型白名单。不满足就拒绝生效，
   不做「尽力清洗」——清洗规则本身就是绕过面。

3. **表已存在就拒绝**。`CREATE TABLE IF NOT EXISTS` 会把「采纳提案」变成
   「悄悄接管一张同名表」，那是完全不同的一件事。

4. **只允许在非只读数据源上建表**：`read_only=1` 是注册时声明的意图，
   在这里兑现成拒绝。

事务边界要说清：建表发生在**数据源连接**上，注册元数据发生在**系统库连接**上，
两者不可能同一个事务。所以顺序是「先建表、后注册」；若注册失败，表已经在库里了
而系统库里什么都没登记。这种半成品**不能悄悄回滚了事**（回滚的是系统库，
表还在），所以报错信息里必须写清「表已建出、请人工确认」，让管理员知道
要去库里看一眼——报个「注册失败」让他以为什么都没发生，是更坏的结果。
"""

from __future__ import annotations

import logging
import re

from app.datasource.drivers.base import quote_identifier
from app.meta import MetaApplyError

logger = logging.getLogger(__name__)

# 标识符：小写字母开头，字母/数字/下划线，最长 64（MySQL 上限）。
# 收紧到小写是刻意的：MySQL 在 Linux 上大小写敏感，`T_Foo` 与 `t_foo`
# 会是两张表，混用迟早出事故。
_IDENT_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")

# 允许的列类型（正则 + 语义校验）。不用「黑名单排除危险类型」——
# 白名单是唯一站得住的写法。
_TYPE_PATTERNS: tuple[tuple[re.Pattern, callable], ...] = (
    (re.compile(r"^VARCHAR\((\d{1,4})\)$"), lambda m: 1 <= int(m.group(1)) <= 8000),
    (re.compile(r"^CHAR\((\d{1,3})\)$"), lambda m: 1 <= int(m.group(1)) <= 255),
    (re.compile(r"^DECIMAL\((\d{1,2}),\s*(\d{1,2})\)$"),
     lambda m: int(m.group(1)) <= 65 and int(m.group(2)) <= 30
     and int(m.group(2)) <= int(m.group(1))),
    (re.compile(r"^(TINYINT|SMALLINT|MEDIUMINT|INT|BIGINT)$"), None),
    (re.compile(r"^(DATE|DATETIME|TIMESTAMP|TIME)$"), None),
    (re.compile(r"^(FLOAT|DOUBLE)$"), None),
    (re.compile(r"^(TEXT|MEDIUMTEXT|LONGTEXT|JSON)$"), None),
)

MAX_COLUMNS = 200
MAX_COMMENT_LEN = 500

# 类型名白名单（参数另由 _TYPE_PATTERNS 的语义校验把关）。存在的意义是让
# 「类型名对但参数错」与「类型名根本不在白名单里」报出两句不同的话。
# 与 _TYPE_PATTERNS 必须手工保持一致——有测试逐项对照两者。
_ALLOWED_BASES = frozenset({
    "VARCHAR", "CHAR", "DECIMAL",
    "TINYINT", "SMALLINT", "MEDIUMINT", "INT", "BIGINT",
    "DATE", "DATETIME", "TIMESTAMP", "TIME",
    "FLOAT", "DOUBLE",
    "TEXT", "MEDIUMTEXT", "LONGTEXT", "JSON",
})


def validate_identifier(name, *, what: str = "表名") -> str:
    text = str(name or "").strip()
    if not _IDENT_RE.match(text):
        raise MetaApplyError(
            f"{what}「{text[:32]}」不合法：只能用英文小写字母开头的字母、数字、下划线（最长 64 位）"
        )
    return text


def validate_data_type(raw) -> str:
    """列类型规范化 + 白名单校验；缺省或不可识别 → 拒绝（不猜一个类型）。"""
    text = re.sub(r"\s+", "", str(raw or "").strip().upper())
    if not text:
        raise MetaApplyError("列的 MySQL 类型不能为空")
    for pattern, check in _TYPE_PATTERNS:
        match = pattern.match(text)
        if match and (check is None or check(match)):
            return text
    # 类型名本身合法、只是参数越界（如 VARCHAR(0)、DECIMAL(3,5)）：单独说清，
    # 否则管理员看到「不支持 VARCHAR」会以为是类型选错了，改来改去改不对
    if text.split("(", 1)[0] in _ALLOWED_BASES:
        raise MetaApplyError(f"列类型「{text[:32]}」的长度/精度超出允许范围")
    raise MetaApplyError(
        f"不支持的列类型「{text[:32]}」：只允许 VARCHAR/CHAR/DECIMAL/整数/日期时间/浮点/TEXT/JSON"
    )


def normalize_columns(columns) -> list[dict]:
    """列清单 → 校验过的列定义；列名为空或重复一律拒绝。"""
    items = [c for c in (columns or []) if isinstance(c, dict)]
    if not items:
        raise MetaApplyError("建表提案没有任何列定义，无法生效")
    if len(items) > MAX_COLUMNS:
        raise MetaApplyError(f"列数超过上限（{MAX_COLUMNS} 列）")

    result: list[dict] = []
    seen: set[str] = set()
    for item in items:
        name = validate_identifier(item.get("column_name"), what="列名")
        if name in seen:
            raise MetaApplyError(f"列名重复：{name}")
        seen.add(name)
        comment = str(item.get("column_comment") or "").strip()[:MAX_COMMENT_LEN]
        result.append({
            "column_name": name,
            "data_type": validate_data_type(item.get("data_type")),
            "column_comment": comment,
            "nullable": bool(item.get("nullable", True)),
        })
    return result


_TYPE_RE = re.compile(r"^([A-Z]+)(?:\((\d+)(?:,\s*(\d+))?\))?$")


def _split_type(data_type: str) -> tuple[str, str | None, str | None]:
    match = _TYPE_RE.match(str(data_type or "").upper().replace(" ", ""))
    if not match:
        raise MetaApplyError(f"无法识别的列类型：{data_type}")
    return match.group(1), match.group(2), match.group(3)


def _pg_type(data_type: str) -> str:
    base, p1, p2 = _split_type(data_type)
    if base in {"VARCHAR", "CHAR", "TEXT", "MEDIUMTEXT", "LONGTEXT", "JSON"}:
        return "TEXT"
    if base == "DECIMAL":
        return f"NUMERIC({p1},{p2})" if p1 and p2 else (f"NUMERIC({p1})" if p1 else "NUMERIC")
    if base in {"TINYINT", "SMALLINT"}:
        return "SMALLINT"
    if base in {"MEDIUMINT", "INT"}:
        return "INTEGER"
    if base == "BIGINT":
        return "BIGINT"
    if base in {"DATE"}:
        return "DATE"
    if base in {"DATETIME", "TIMESTAMP"}:
        return "TIMESTAMP"
    if base == "TIME":
        return "TIME"
    if base in {"FLOAT", "DOUBLE"}:
        return "DOUBLE PRECISION"
    raise MetaApplyError(f"PostgreSQL 不支持的列类型：{data_type}")


def _oracle_type(data_type: str) -> str:
    base, p1, p2 = _split_type(data_type)
    if base == "VARCHAR":
        return f"VARCHAR2({p1})" if p1 and int(p1) <= 4000 else "CLOB"
    if base == "CHAR":
        return f"CHAR({p1})"
    if base == "DECIMAL":
        return f"NUMBER({p1},{p2})" if p1 and p2 else (f"NUMBER({p1})" if p1 else "NUMBER")
    if base == "TINYINT":
        return "NUMBER(3)"
    if base == "SMALLINT":
        return "NUMBER(5)"
    if base == "MEDIUMINT":
        return "NUMBER(8)"
    if base == "INT":
        return "NUMBER(10)"
    if base == "BIGINT":
        return "NUMBER(19)"
    if base == "DATE":
        return "DATE"
    if base in {"DATETIME", "TIMESTAMP"}:
        return "TIMESTAMP"
    if base == "TIME":
        return "VARCHAR2(8)"
    if base == "FLOAT":
        return "BINARY_FLOAT"
    if base == "DOUBLE":
        return "BINARY_DOUBLE"
    if base in {"TEXT", "MEDIUMTEXT", "LONGTEXT", "JSON"}:
        return "CLOB"
    raise MetaApplyError(f"Oracle 不支持的列类型：{data_type}")


def _sqlserver_type(data_type: str) -> str:
    base, p1, p2 = _split_type(data_type)
    if base == "VARCHAR":
        return f"NVARCHAR({p1})" if p1 else "NVARCHAR(MAX)"
    if base == "CHAR":
        return f"NCHAR({p1})" if p1 else "NCHAR(1)"
    if base == "DECIMAL":
        return f"DECIMAL({p1},{p2})" if p1 and p2 else (f"DECIMAL({p1})" if p1 else "DECIMAL(18,2)")
    if base in {"TINYINT", "SMALLINT", "INT", "BIGINT"}:
        return base
    if base == "MEDIUMINT":
        return "INT"
    if base == "DATE":
        return "DATE"
    if base in {"DATETIME", "TIMESTAMP"}:
        return "DATETIME2"
    if base == "TIME":
        return "TIME"
    if base == "FLOAT":
        return "REAL"
    if base == "DOUBLE":
        return "FLOAT"
    if base in {"TEXT", "MEDIUMTEXT", "LONGTEXT", "JSON"}:
        return "NVARCHAR(MAX)"
    raise MetaApplyError(f"SQL Server 不支持的列类型：{data_type}")


def _ddl_type(data_type: str, driver: str) -> str:
    if driver == "postgresql":
        return _pg_type(data_type)
    if driver == "oracle":
        return _oracle_type(data_type)
    if driver == "sqlserver":
        return _sqlserver_type(data_type)
    return data_type


def _ddl_ident(name: str, driver: str) -> str:
    """一律引用标识符：保证建出来的表/列名与提案、语义层、上传路由完全一致。

    Oracle 若裸写小写名会被折叠成大写，后续引用（尤其是带引号的）
    就对不上；统一加引号是这里唯一不会产生歧义的做法。
    """
    return quote_identifier(name, driver)


def build_create_table(
    table_name: str, columns: list[dict], *, driver: str = "mysql"
) -> str:
    """按校验过的列清单**重建**建表语句（按驱动映射类型）。

    这是「不执行 LLM 的 SQL」的落地点：入参只有表名与列定义，没有任何
    自由文本；注释里的引号会被转义，不可能闭合出去。非 MySQL 驱动不写
    内联注释（PostgreSQL/Oracle 的注释是独立语句；SQL Server 用扩展属性）。
    """
    table = validate_identifier(table_name)
    lines = []
    for col in columns:
        piece = f"  {_ddl_ident(col['column_name'], driver)} {_ddl_type(col['data_type'], driver)}"
        piece += "" if col["nullable"] else " NOT NULL"
        if driver == "mysql" and col["column_comment"]:
            comment = col["column_comment"].replace("\\", "\\\\").replace("'", "''")
            piece += f" COMMENT '{comment}'"
        lines.append(piece)
    body = ",\n".join(lines)
    head = f"CREATE TABLE {_ddl_ident(table, driver)} (\n{body}\n)"
    if driver == "mysql":
        head += " COMMENT='由观象问数 AI 提案创建'"
    return head


def _table_exists(ds_conn, db_name: str, table: str) -> bool:
    from app.datasource import introspect

    return bool(introspect.describe_table(ds_conn, db_name, table))


def _open(ds: dict, *, env, opener):
    from app.datasource.connect import open_datasource
    from app.datasource.registry import DatasourceError

    open_ = opener or open_datasource
    try:
        return open_(ds, env=env)
    except DatasourceError as e:
        raise MetaApplyError(f"无法连接数据源 {ds['code']}：{e.detail}") from e
    except Exception as e:  # noqa: BLE001
        raise MetaApplyError(
            f"无法连接数据源 {ds['code']}，请先做一次连通测试再采纳提案"
        ) from e


def _register_upload_route(conn, row: dict, payload: dict, columns: list[dict]) -> dict:
    """把新表登记为上传路由 + 列映射，后续业务人员上传才有地方落。

    路由编码取表名（唯一键就在这张表上）。已存在同表路由 → **不覆盖**：
    那说明这张表早就在上传体系里了，此时改动路由等于改别人的配置。

    先查后插，而不是 `INSERT ... ON DUPLICATE KEY` 再看 rowcount：
    「有没有建出来」要报给管理员，靠 rowcount 的 0/1/2 语义去猜太脆。
    """
    target = str(row.get("target_table"))
    business_name = str(payload.get("business_name") or target)[:100]
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM sys_upload_type_route WHERE target_table = %s", (target,)
        )
        found = cur.fetchone()
    if found:
        route_created = False
        route_id = int(found["id"])
    else:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO sys_upload_type_route"
                " (route_code, upload_type, target_table, required_columns,"
                "  batch_required, status, remark)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (target, business_name, target, None, 1, 1, "由 AI 建表提案创建"),
            )
            route_id = int(cur.lastrowid)
        route_created = True

    mapping = payload.get("column_mapping")
    mapping = mapping if isinstance(mapping, dict) else {}
    real = {c["column_name"] for c in columns}
    rows = []
    for file_column, db_column in mapping.items():
        header = str(file_column or "").strip()[:128]
        target_col = str(db_column or "").strip()
        if header and target_col in real:
            rows.append((route_id, target, header, target_col, 0, None, 1))
    written = 0
    if rows:
        from app import system_sql

        sql = system_sql.upsert_sql(
            getattr(conn, "driver", "mysql"),
            "sys_upload_column_map",
            ["route_id", "target_table", "file_column", "db_column",
             "required", "data_type", "status"],
            ["%s"] * 7,
            ["route_id", "file_column"],
            update_columns=["db_column"],
            updates={"status": "1"},
        )
        with conn.cursor() as cur:
            cur.executemany(sql, rows)
        written = len(rows)
    return {"route_created": route_created, "route_id": route_id, "mappings": written}


def apply_table_design(conn, row: dict, payload: dict, *, env=None, opener=None) -> dict:
    """建表提案生效：校验 → 建表 → 注册语义层与上传路由。"""
    from app.datasource import registry

    target = validate_identifier(row.get("target_table"), what="表名")
    columns = normalize_columns(payload.get("columns"))

    datasource_id = row.get("datasource_id")
    if not datasource_id:
        raise MetaApplyError("提案没有关联数据源，无法建表")
    ds = registry.get_datasource(conn, int(datasource_id))
    if int(ds.get("status") or 0) != 1:
        raise MetaApplyError(f"数据源 {ds['code']} 已停用，请先启用再采纳提案")
    if int(ds.get("read_only") or 0) == 1:
        raise MetaApplyError(
            f"数据源 {ds['code']} 登记为只读，不能建表"
            "（要建表请在数据源里把它改为可写）"
        )
    ddl = build_create_table(target, columns, driver=registry.driver_of(ds))

    ds_conn = _open(ds, env=env, opener=opener)
    try:
        if _table_exists(ds_conn, ds.get("db_name"), target):
            raise MetaApplyError(
                f"数据源里已存在表 {target}，已拒绝建表"
                "（避免把「采纳提案」变成「悄悄接管一张同名表」）"
            )
        with ds_conn.cursor() as cur:
            cur.execute(ddl)
        ds_conn.commit()
    except MetaApplyError:
        raise
    except Exception as e:  # noqa: BLE001 —— 建表失败原因不细说，只给中文结论
        logger.warning("建表失败：table=%s 原因=%s", target, type(e).__name__)
        raise MetaApplyError(
            f"在数据源 {ds['code']} 上建表失败，请检查账号是否有建表权限"
        ) from e
    finally:
        try:
            ds_conn.close()
        except Exception:  # noqa: BLE001
            pass

    # 表已经建出来了。从这里往后若失败，表会留在库里而系统库什么都没登记，
    # 所以必须把「表已建出」写进报错信息里——报个干巴巴的「注册失败」，
    # 管理员会以为什么都没发生，然后重试一次建表再失败一遍。
    table_raw = payload.get("table") if isinstance(payload.get("table"), dict) else {}
    business_name = str(
        payload.get("business_name") or table_raw.get("business_name") or target
    )[:200]
    from app.meta.apply import _upsert

    try:
        _upsert(
            conn,
            "sys_table_meta",
            ["domain_id", "table_name", "business_name", "channel", "date_range", "enabled"],
            ["table_name"],
            "business_name = VALUES(business_name), enabled = VALUES(enabled),"
            " domain_id = COALESCE(VALUES(domain_id), domain_id)",
            [(row.get("domain_id"), target, business_name, None, None, 1)],
        )
        _upsert(
            conn,
            "sys_column_meta",
            ["table_name", "column_name", "column_comment", "semantics", "unit", "sample_values"],
            ["table_name", "column_name"],
            "column_comment = COALESCE(VALUES(column_comment), column_comment)",
            [(target, c["column_name"], c["column_comment"] or None, None, None, None)
             for c in columns],
        )
        route = _register_upload_route(conn, row, payload, columns)
    except Exception as e:  # noqa: BLE001
        logger.error("建表成功但注册失败：table=%s 原因=%s", target, type(e).__name__)
        raise MetaApplyError(
            f"表 {target} 已在数据源 {ds['code']} 中建出，但登记语义层/上传路由失败"
            "（本次登记已回滚，表仍在库里）。请先在库里确认这张表，"
            "再重新提取一次以生成可采纳的提案，不要重复建表。"
        ) from e

    warnings = [
        f"已在数据源 {ds['code']} 建表 {target}（{len(columns)} 列），"
        f"并登记上传路由 {target}、{route['mappings']} 条列映射。",
        "新表已进入语义层，问数接口立即可见；上传路由已就绪，业务人员可以开始上传。",
    ]
    if not route["route_created"]:
        warnings.append(
            f"表 {target} 已存在于上传路由中，未改动既有路由配置（列映射按本次提案补充）。"
        )
    return {
        "kind": "table_design",
        "target_table": target,
        "ddl": ddl,
        "counts": {"columns": len(columns), "mappings": route["mappings"],
                   "route_created": 1 if route["route_created"] else 0},
        "warnings": warnings,
    }


def draft_ddl(payload: dict) -> dict:
    """把提案里的 DDL 草案与「服务端会执行的语句」并列展示给审批人看。

    审批人要能一眼看出两者是否一致——这正是「AI 写的 SQL 不执行」这条规矩
    在界面上的体现，不是装饰。
    """
    items = payload.get("columns") if isinstance(payload.get("columns"), list) else []
    table_name = str(payload.get("table_name") or "").strip()
    try:
        normalized = normalize_columns(items)
        rebuilt = build_create_table(table_name, normalized)
        error = None
    except MetaApplyError as e:
        normalized = []
        rebuilt = None
        error = e.detail
    return {
        "draft": payload.get("ddl"),
        "rebuilt": rebuilt,
        "columns": normalized,
        "error": error,
        "same": bool(rebuilt) and _loose_equal(payload.get("ddl"), rebuilt),
    }


def _loose_equal(draft, rebuilt) -> bool:
    """草案与重建语句的宽松比较：只比语义骨架（去空白、去注释），不逐字比。

    逐字比没有意义——LLM 会加反引号、会换行；关键是列名与类型对不对。
    注释有两种写法（列上 `COMMENT 'x'`、表上 `COMMENT='x'`），都要剥掉：
    注释文本是给人看的，AI 措辞与我们的措辞不可能一致，留着比它必然判「不一致」。
    """
    def skeleton(text: str) -> list[str]:
        text = re.sub(r"COMMENT\s*=?\s*'[^']*'", "", str(text or ""), flags=re.IGNORECASE)
        text = text.replace("`", "").replace("\n", " ").upper()
        return re.findall(r"[A-Z_][A-Z0-9_]*\([^)]*\)|[A-Z_][A-Z0-9_]*", text)

    if not draft:
        return False
    return skeleton(draft) == skeleton(rebuilt)
