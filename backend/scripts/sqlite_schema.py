"""把仓库的 MySQL 系统库 DDL 编译成 SQLite 结构。

唯一 schema 来源仍是 `sql/001_guanxiang_sys.sql` + `sql/migrations/*.sql`；
本模块只在初始化时于内存生成 SQLite DDL，不落第二份 schema 文件，避免漂移。

为什么不用 sqlglot 转译：它保留 `UBIGINT`、`COMMENT`、`ON UPDATE
CURRENT_TIMESTAMP`、内联 UNIQUE/INDEX，且不支持 `MODIFY COLUMN`。这里的 DDL
形态是可控的（26 + 12 张表），显式解析更可靠。

解析失败一律抛 `SchemaError`（fail-closed）：新增迁移必须被显式支持，
不能悄悄生成一个缺列/缺索引的库。
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from apply_migrations import MIGRATIONS_DIR, split_statements, target_of  # noqa: E402

BASE_SCHEMA = Path(__file__).resolve().parents[1] / "sql" / "001_guanxiang_sys.sql"

#: 整文件跳过：该迁移用 SET @ / PREPARE / information_schema 动态改索引，
#: 而 001 已经是通用化后的最终结构（uk_user_level_org）。其余动态 DDL 不允许。
SKIP_FILES = {
    "20261101_generalize_user_org_role.sql",
    # 001 已含通用权限模型的新列/新表；本迁移只给存量 MySQL 库补列，
    # SQLite/PostgreSQL 由 001 + _add_missing_columns 完成，避免重复列/表。
    "20261216_generic_permission_model.sql",
}

_INT_TYPES = {"TINYINT", "SMALLINT", "MEDIUMINT", "INT", "INTEGER", "BIGINT"}
_TEXT_TYPES = {
    "VARCHAR", "CHAR", "TINYTEXT", "TEXT", "MEDIUMTEXT", "LONGTEXT", "JSON",
}
_REAL_TYPES = {"DECIMAL", "NUMERIC", "FLOAT", "DOUBLE", "REAL"}

_NOW_SQL = "(datetime('now','localtime'))"
_IDENT = r"`[^`]+`|[A-Za-z_][\w$]*"


class SchemaError(Exception):
    """DDL 里出现了编译器未见过的写法。"""


@dataclass
class Column:
    name: str
    type_sql: str
    mysql_type: str = ""
    not_null: bool = False
    default: str | None = None
    auto_increment: bool = False
    primary: bool = False
    on_update: bool = False


@dataclass
class Index:
    name: str
    columns: list[str]
    unique: bool = False


@dataclass
class Table:
    name: str
    columns: list[Column] = field(default_factory=list)
    indexes: list[Index] = field(default_factory=list)
    primary: list[str] = field(default_factory=list)

    def column(self, name: str) -> Column | None:
        for col in self.columns:
            if col.name == name:
                return col
        return None


@dataclass
class Schema:
    tables: dict[str, Table] = field(default_factory=dict)
    applied_migrations: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------
# 词法小工具
# --------------------------------------------------------------------------

def _unquote(name: str) -> str:
    name = name.strip()
    if name.startswith("`") and name.endswith("`"):
        return name[1:-1]
    return name


def split_top_level(text: str) -> list[str]:
    """按顶层逗号切分（尊重引号与括号）。"""
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    quote = ""
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if quote:
            buf.append(ch)
            if ch == "\\" and quote == "'" and i + 1 < n:
                buf.append(text[i + 1])
                i += 2
                continue
            if ch == quote:
                if i + 1 < n and text[i + 1] == quote:
                    buf.append(text[i + 1])
                    i += 2
                    continue
                quote = ""
            i += 1
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if ch == "(":
            depth += 1
            buf.append(ch)
            i += 1
            continue
        if ch == ")":
            depth -= 1
            buf.append(ch)
            i += 1
            continue
        if ch == "," and depth == 0:
            parts.append("".join(buf).strip())
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def _match_paren(text: str, open_index: int) -> int:
    depth = 0
    quote = ""
    i = open_index
    n = len(text)
    while i < n:
        ch = text[i]
        if quote:
            if ch == "\\" and quote == "'" and i + 1 < n:
                i += 2
                continue
            if ch == quote:
                if i + 1 < n and text[i + 1] == quote:
                    i += 2
                    continue
                quote = ""
            i += 1
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            i += 1
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise SchemaError("括号不匹配")


def _take(rest: str, pattern: str) -> tuple[str, bool]:
    if re.search(pattern, rest, flags=re.IGNORECASE):
        return re.sub(pattern, " ", rest, flags=re.IGNORECASE), True
    return rest, False


def _sqlite_type(mysql_type: str) -> str:
    kind = mysql_type.upper()
    if kind in _INT_TYPES:
        return "INTEGER"
    if kind in _TEXT_TYPES:
        return "TEXT"
    if kind in {"DATETIME", "TIMESTAMP"}:
        return "DATETIME"
    if kind == "DATE":
        return "DATE"
    if kind in _REAL_TYPES:
        return "NUMERIC"
    if kind in {"BLOB", "MEDIUMBLOB", "LONGBLOB", "BINARY", "VARBINARY"}:
        return "BLOB"
    raise SchemaError(f"未支持的 MySQL 类型：{mysql_type}")


def _normalize_default(raw: str) -> str | None:
    text = raw.strip()
    upper = text.upper()
    if upper == "NULL":
        return None
    if upper.startswith("CURRENT_TIMESTAMP"):
        return _NOW_SQL
    if re.fullmatch(r"-?\d+(?:\.\d+)?", text):
        return text
    if re.fullmatch(r"'(?:[^'\\]|\\.|'')*'", text, flags=re.S):
        return text
    raise SchemaError(f"未支持的 DEFAULT：{raw}")


# --------------------------------------------------------------------------
# 列 / 索引解析
# --------------------------------------------------------------------------

def parse_column(definition: str) -> Column:
    body = definition.strip()

    comment = re.search(
        r"\s+COMMENT\s+'((?:[^'\\]|\\.|'')*)'\s*$", body, flags=re.IGNORECASE | re.S
    )
    if comment:
        body = body[: comment.start()]

    body, on_update = _take(
        body, r"\s+ON\s+UPDATE\s+CURRENT_TIMESTAMP(?:\s*\(\s*\))?"
    )

    default: str | None = None
    default_match = re.search(r"\s+DEFAULT\s+(.+?)\s*$", body, flags=re.IGNORECASE | re.S)
    if default_match:
        default = _normalize_default(default_match.group(1))
        body = body[: default_match.start()]

    body, auto_increment = _take(body, r"\s+AUTO_INCREMENT\b")
    body, primary = _take(body, r"\s+PRIMARY\s+KEY\b")
    body, not_null = _take(body, r"\s+NOT\s+NULL\b")
    if not not_null:
        body, _ = _take(body, r"\s+NULL\b")
    body = re.sub(r"\s+CHARACTER\s+SET\s+\w+", " ", body, flags=re.IGNORECASE)
    body = re.sub(r"\s+COLLATE\s+\w+", " ", body, flags=re.IGNORECASE)
    body = re.sub(r"\s+UNSIGNED\b", " ", body, flags=re.IGNORECASE)

    match = re.fullmatch(
        rf"\s*({_IDENT})\s+([A-Za-z]+)\s*(?:\(\s*[0-9]+(?:\s*,\s*[0-9]+)?\s*\))?\s*",
        body,
        flags=re.S,
    )
    if not match:
        raise SchemaError(f"无法解析列定义：{definition}")
    name = _unquote(match.group(1))
    mysql_type = match.group(2).upper()

    return Column(
        name=name,
        type_sql=_sqlite_type(mysql_type),
        mysql_type=mysql_type,
        not_null=not_null,
        default=default,
        auto_increment=auto_increment,
        primary=primary,
        on_update=on_update,
    )


def _key_columns(text: str) -> list[str]:
    columns = []
    for part in split_top_level(text):
        match = re.fullmatch(
            rf"\s*({_IDENT})\s*(?:\(\s*\d+\s*\))?\s*", part, flags=re.S
        )
        if not match:
            raise SchemaError(f"无法解析索引列：{part}")
        columns.append(_unquote(match.group(1)))
    return columns


def _split_named_key(item: str, prefix: str) -> tuple[str | None, list[str]]:
    match = re.fullmatch(
        rf"\s*{prefix}\s*(?:({_IDENT})\s*)?\((.*)\)\s*", item,
        flags=re.IGNORECASE | re.S,
    )
    if not match:
        raise SchemaError(f"无法解析索引定义：{item}")
    name = _unquote(match.group(1)) if match.group(1) else None
    return name, _key_columns(match.group(2))


def _index_name(table: str, name: str | None, columns: list[str], used: set[str]) -> str:
    base = f"ix_{table}_{name}" if name else "ix_" + table + "_" + "_".join(columns)
    candidate = base
    suffix = 2
    while candidate in used:
        candidate = f"{base}_{suffix}"
        suffix += 1
    used.add(candidate)
    return candidate


# --------------------------------------------------------------------------
# CREATE TABLE / ALTER TABLE
# --------------------------------------------------------------------------

def apply_create(schema: Schema, statement: str) -> None:
    match = re.match(
        r"^CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?"
        rf"({_IDENT})\s*\(",
        statement,
        flags=re.IGNORECASE | re.S,
    )
    if not match:
        raise SchemaError(f"无法解析 CREATE TABLE：{statement[:80]}")
    name = _unquote(match.group(1))
    open_index = match.end() - 1
    close_index = _match_paren(statement, open_index)
    body = statement[open_index + 1: close_index]

    table = Table(name=name)
    for item in split_top_level(body):
        upper = item.upper()
        if upper.startswith("PRIMARY KEY"):
            inner = item[item.index("(") + 1: item.rindex(")")]
            table.primary = _key_columns(inner)
        elif re.match(r"^UNIQUE\s+(?:KEY|INDEX)\b", item, re.IGNORECASE):
            index_name, columns = _split_named_key(
                item, r"UNIQUE\s+(?:KEY|INDEX)"
            )
            table.indexes.append(Index(name=index_name or "", columns=columns, unique=True))
        elif re.match(r"^(?:KEY|INDEX)\b", item, re.IGNORECASE):
            index_name, columns = _split_named_key(item, r"(?:KEY|INDEX)")
            table.indexes.append(Index(name=index_name or "", columns=columns))
        elif re.match(r"^(?:CONSTRAINT|FOREIGN\s+KEY|CHECK)\b", item, re.IGNORECASE):
            raise SchemaError(f"未支持的表约束：{item}")
        else:
            table.columns.append(parse_column(item))

    if name in schema.tables:
        raise SchemaError(f"重复建表：{name}")
    schema.tables[name] = table


def apply_alter(table: Table, clause: str) -> None:
    """在 AST 上应用一条 ALTER 子句；未知写法直接失败。"""
    text = clause.strip()

    if re.match(r"^ADD\s+UNIQUE\s+(?:KEY|INDEX)\b", text, re.IGNORECASE):
        name, columns = _split_named_key(text[len("ADD"):].strip(), r"UNIQUE\s+(?:KEY|INDEX)")
        table.indexes.append(
            Index(name=name or "", columns=columns, unique=True)
        )
        return

    if re.match(r"^ADD\s+(?:KEY|INDEX)\b", text, re.IGNORECASE):
        name, columns = _split_named_key(text[len("ADD"):].strip(), r"(?:KEY|INDEX)")
        table.indexes.append(Index(name=name or "", columns=columns))
        return

    if re.match(r"^ADD\s+(?:PRIMARY\s+KEY|CONSTRAINT|FOREIGN|CHECK)\b", text, re.IGNORECASE):
        raise SchemaError(f"未支持的 ALTER 子句：{text}")

    if re.match(r"^ADD\s+(?:COLUMN\s+)?", text, re.IGNORECASE):
        definition = re.sub(r"^ADD\s+(?:COLUMN\s+)?", "", text, flags=re.IGNORECASE)
        after = None
        match = re.search(rf"\s+AFTER\s+({_IDENT})\s*$", definition, flags=re.IGNORECASE)
        if match:
            after = _unquote(match.group(1))
            definition = definition[: match.start()]
        column = parse_column(definition)
        if table.column(column.name):
            raise SchemaError(f"{table.name} 重复列：{column.name}")
        if after:
            position = next(
                (i for i, c in enumerate(table.columns) if c.name == after), None
            )
            if position is None:
                raise SchemaError(f"{table.name} 的 AFTER 列不存在：{after}")
            table.columns.insert(position + 1, column)
        else:
            table.columns.append(column)
        return

    if re.match(r"^MODIFY\s+(?:COLUMN\s+)?", text, re.IGNORECASE):
        definition = re.sub(r"^MODIFY\s+(?:COLUMN\s+)?", "", text, flags=re.IGNORECASE)
        column = parse_column(definition)
        for i, existing in enumerate(table.columns):
            if existing.name == column.name:
                table.columns[i] = column
                return
        raise SchemaError(f"{table.name} 的 MODIFY 列不存在：{column.name}")

    if re.match(r"^DROP\s+INDEX\b", text, re.IGNORECASE):
        name = _unquote(text[len("DROP INDEX"):].strip())
        table.indexes = [i for i in table.indexes if i.name != name]
        return

    if re.match(r"^DROP\s+COLUMN\b", text, re.IGNORECASE):
        name = _unquote(text[len("DROP COLUMN"):].strip())
        table.columns = [c for c in table.columns if c.name != name]
        table.indexes = [i for i in table.indexes if name not in i.columns]
        table.primary = [c for c in table.primary if c != name]
        return

    raise SchemaError(f"未支持的 ALTER 子句：{text}")


def apply_alter_statement(schema: Schema, statement: str) -> None:
    match = re.match(
        rf"^ALTER\s+TABLE\s+({_IDENT})\s+(.+)$",
        statement,
        flags=re.IGNORECASE | re.S,
    )
    if not match:
        raise SchemaError(f"无法解析 ALTER TABLE：{statement[:80]}")
    table = schema.tables.get(_unquote(match.group(1)))
    if table is None:
        raise SchemaError(f"ALTER 的表不存在：{match.group(1)}")
    for clause in split_top_level(match.group(2)):
        apply_alter(table, clause)


# --------------------------------------------------------------------------
# 编译
# --------------------------------------------------------------------------

def _classify(statement: str) -> tuple[str, str]:
    text = statement.strip()
    upper = text.upper()
    if not text:
        return "ignore", text
    if upper.startswith(("CREATE DATABASE", "USE ", "DO 0")):
        return "ignore", text
    if upper.startswith("CREATE TABLE"):
        return "create", text
    if upper.startswith("ALTER TABLE"):
        return "alter", text
    if upper.startswith(("SET @", "PREPARE", "EXECUTE", "DEALLOCATE", "DELETE ")):
        raise SchemaError(f"未支持的动态 DDL：{text[:80]}")
    raise SchemaError(f"无法识别的语句：{text[:80]}")


def compile_schema(
    base_path: Path | None = None, migrations_dir: Path | None = None
) -> Schema:
    """解析 001 + 迁移，返回最终结构（不执行）。"""
    base = Path(base_path or BASE_SCHEMA)
    migrations = Path(migrations_dir or MIGRATIONS_DIR)
    schema = Schema()
    creates: list[str] = []
    alters: list[str] = []

    files = [base] + sorted(migrations.glob("*.sql"))
    for path in files:
        text = path.read_text(encoding="utf-8")
        if path != base:
            schema.applied_migrations.append(path.name)
            if path.name in SKIP_FILES:
                continue
            if target_of(text) != "sys":
                continue
        for statement in split_statements(text):
            kind, payload = _classify(statement)
            if kind == "create":
                creates.append(payload)
            elif kind == "alter":
                alters.append(payload)

    # 两遍：先把所有表建出来，再按文件名序应用 ALTER。
    # 原因：20261029_datasource_query_source.sql 的文件名早于建出
    # sys_datasource 的 20261115 迁移；真实库也是先有表再加列。
    for statement in creates:
        apply_create(schema, statement)
    for statement in alters:
        apply_alter_statement(schema, statement)

    if "sys_migration" not in schema.tables:
        schema.tables["sys_migration"] = Table(
            name="sys_migration",
            columns=[
                Column(
                    name="filename",
                    type_sql="TEXT",
                    mysql_type="VARCHAR",
                    not_null=True,
                    primary=True,
                ),
                Column(
                    name="applied_at",
                    type_sql="DATETIME",
                    mysql_type="DATETIME",
                    not_null=True,
                    default=_NOW_SQL,
                ),
            ],
            primary=["filename"],
        )
    return schema


# --------------------------------------------------------------------------
# 生成 SQLite DDL
# --------------------------------------------------------------------------

def _column_sql(column: Column, primary: list[str]) -> str:
    if column.name == "id" and column.auto_increment and primary == ["id"]:
        return f'  "{column.name}" INTEGER PRIMARY KEY AUTOINCREMENT'
    parts = [f'  "{column.name}" {column.type_sql}']
    if column.not_null:
        parts.append("NOT NULL")
    if column.default is not None:
        parts.append(f"DEFAULT {column.default}")
    return " ".join(parts)


def _trigger_sql(table: Table, column: Column) -> str:
    others = [c.name for c in table.columns if c.name != column.name]
    condition = " OR ".join(f'NEW."{n}" IS NOT OLD."{n}"' for n in others) or "0"
    return (
        f'CREATE TRIGGER IF NOT EXISTS "trg_{table.name}_{column.name}_upd"\n'
        f'AFTER UPDATE ON "{table.name}"\n'
        f'WHEN NEW."{column.name}" IS OLD."{column.name}" AND ({condition})\n'
        "BEGIN\n"
        f'  UPDATE "{table.name}" SET "{column.name}" = {_NOW_SQL}'
        " WHERE rowid = OLD.rowid;\n"
        "END;"
    )


def trigger_count(schema: Schema) -> int:
    return sum(
        1 for table in schema.tables.values() for c in table.columns if c.on_update
    )


def add_column_sql(table_name: str, column: Column) -> str:
    """已有表补列（迁移加列后重跑 init_dev_sqlite.py 用）。

    SQLite 的 `ALTER TABLE ... ADD COLUMN` 只能追加到表尾，且不能加主键/自增；
    NOT NULL 列必须带非空默认值，否则已有行无法满足约束——这两种情况都直接
    报错，而不是生成一条注定失败的语句。
    """
    if column.auto_increment or column.primary:
        raise SchemaError(
            f"不能给已有表补主键列：{table_name}.{column.name}"
        )
    if column.not_null and column.default is None:
        raise SchemaError(
            f"不能给已有表补必填列（无默认值）：{table_name}.{column.name}"
        )
    parts = [f'ALTER TABLE "{table_name}" ADD COLUMN "{column.name}" {column.type_sql}']
    if column.not_null:
        parts.append("NOT NULL")
    if column.default is not None:
        parts.append(f"DEFAULT {column.default}")
    return " ".join(parts)


def render_sqlite(schema: Schema) -> list[str]:
    """生成最终 SQLite DDL（确定性：无时间戳、无随机名）。"""
    statements: list[str] = []
    used_indexes: set[str] = set()

    for table in schema.tables.values():
        primary = table.primary or [c.name for c in table.columns if c.primary]
        columns = [_column_sql(c, primary) for c in table.columns]
        if primary and not (primary == ["id"]):
            columns.append(
                "  PRIMARY KEY (" + ", ".join(f'"{c}"' for c in primary) + ")"
            )
        statements.append(
            f'CREATE TABLE IF NOT EXISTS "{table.name}" (\n'
            + ",\n".join(columns)
            + "\n);"
        )

    for table in schema.tables.values():
        for index in table.indexes:
            name = _index_name(table.name, index.name or None, index.columns, used_indexes)
            unique = "UNIQUE " if index.unique else ""
            columns = ", ".join(f'"{c}"' for c in index.columns)
            statements.append(
                f'CREATE {unique}INDEX IF NOT EXISTS "{name}"'
                f' ON "{table.name}" ({columns});'
            )

    for table in schema.tables.values():
        for column in table.columns:
            if column.on_update:
                statements.append(_trigger_sql(table, column))

    return statements


def table_columns(schema: Schema) -> dict[str, list[str]]:
    return {
        name: [c.name for c in table.columns]
        for name, table in schema.tables.items()
    }


# --------------------------------------------------------------------------
# PostgreSQL DDL（同一份 MySQL schema 的第二渲染）
# --------------------------------------------------------------------------

_PG_TYPE = {
    "TINYINT": "SMALLINT",
    "SMALLINT": "SMALLINT",
    "MEDIUMINT": "INTEGER",
    "INT": "INTEGER",
    "INTEGER": "INTEGER",
    "BIGINT": "BIGINT",
    "VARCHAR": "TEXT",
    "CHAR": "TEXT",
    "TINYTEXT": "TEXT",
    "TEXT": "TEXT",
    "MEDIUMTEXT": "TEXT",
    "LONGTEXT": "TEXT",
    "JSON": "TEXT",
    "DECIMAL": "NUMERIC",
    "NUMERIC": "NUMERIC",
    "FLOAT": "DOUBLE PRECISION",
    "DOUBLE": "DOUBLE PRECISION",
    "REAL": "DOUBLE PRECISION",
    "DATE": "DATE",
    "DATETIME": "TIMESTAMP",
    "TIMESTAMP": "TIMESTAMP",
    "TIME": "TIME",
    "BLOB": "BYTEA",
    "MEDIUMBLOB": "BYTEA",
    "LONGBLOB": "BYTEA",
    "BINARY": "BYTEA",
    "VARBINARY": "BYTEA",
}


def _pg_type(column: Column) -> str:
    mysql_type = (column.mysql_type or "").upper()
    if mysql_type in _PG_TYPE:
        return _PG_TYPE[mysql_type]
    raise SchemaError(f"未支持的 MySQL 类型（PostgreSQL）：{mysql_type}")


def _pg_default(default: str | None) -> str | None:
    if default is None:
        return None
    if default == _NOW_SQL or "datetime('now'" in default:
        return "CURRENT_TIMESTAMP"
    if "date('now'" in default:
        return "CURRENT_DATE"
    return default


def _pg_ident(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _pg_column_sql(column: Column, primary: list[str]) -> str:
    if column.name == "id" and column.auto_increment and primary == ["id"]:
        return f'  {_pg_ident(column.name)} BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY'
    parts = [f"  {_pg_ident(column.name)} {_pg_type(column)}"]
    if column.not_null:
        parts.append("NOT NULL")
    default = _pg_default(column.default)
    if default is not None:
        parts.append(f"DEFAULT {default}")
    return " ".join(parts)


def _pg_trigger_sql(table: Table, column: Column) -> list[str]:
    function_name = f"trg_{table.name}_{column.name}_upd"
    function_sql = (
        f'CREATE OR REPLACE FUNCTION {_pg_ident(function_name)}()\n'
        "RETURNS trigger AS $$\n"
        "BEGIN\n"
        f'  NEW.{_pg_ident(column.name)} = CURRENT_TIMESTAMP;\n'
        "  RETURN NEW;\n"
        "END;\n"
        "$$ LANGUAGE plpgsql;"
    )
    drop_sql = (
        f'DROP TRIGGER IF EXISTS {_pg_ident(function_name)}'
        f' ON {_pg_ident(table.name)};'
    )
    trigger_sql = (
        f'CREATE TRIGGER {_pg_ident(function_name)} BEFORE UPDATE ON {_pg_ident(table.name)}\n'
        f'FOR EACH ROW EXECUTE FUNCTION {_pg_ident(function_name)}();'
    )
    return [function_sql, drop_sql, trigger_sql]


def render_postgres(schema: Schema) -> list[str]:
    """生成 PostgreSQL DDL（确定性：无时间戳、无随机名）。"""
    statements: list[str] = []
    used_indexes: set[str] = set()

    for table in schema.tables.values():
        primary = table.primary or [c.name for c in table.columns if c.primary]
        columns = [_pg_column_sql(c, primary) for c in table.columns]
        if primary and primary != ["id"]:
            columns.append(
                "  PRIMARY KEY (" + ", ".join(_pg_ident(c) for c in primary) + ")"
            )
        statements.append(
            f"CREATE TABLE IF NOT EXISTS {_pg_ident(table.name)} (\n"
            + ",\n".join(columns)
            + "\n);"
        )

    for table in schema.tables.values():
        for index in table.indexes:
            name = _index_name(table.name, index.name or None, index.columns, used_indexes)
            unique = "UNIQUE " if index.unique else ""
            columns = ", ".join(_pg_ident(c) for c in index.columns)
            statements.append(
                f'CREATE {unique}INDEX IF NOT EXISTS {_pg_ident(name)}'
                f' ON {_pg_ident(table.name)} ({columns});'
            )

    for table in schema.tables.values():
        for column in table.columns:
            if column.on_update:
                statements.extend(_pg_trigger_sql(table, column))

    return statements


def add_column_sql_pg(table_name: str, column: Column) -> str:
    """已有 PostgreSQL 表补列（迁移加列后升级用）。"""
    if column.auto_increment or column.primary:
        raise SchemaError(f"不能给已有表补主键列：{table_name}.{column.name}")
    if column.not_null and column.default is None:
        raise SchemaError(
            f"不能给已有表补必填列（无默认值）：{table_name}.{column.name}"
        )
    parts = [
        f"ALTER TABLE {_pg_ident(table_name)} ADD COLUMN {_pg_ident(column.name)} {_pg_type(column)}"
    ]
    if column.not_null:
        parts.append("NOT NULL")
    default = _pg_default(column.default)
    if default is not None:
        parts.append(f"DEFAULT {default}")
    return " ".join(parts)
