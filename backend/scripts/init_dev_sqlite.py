"""初始化 SQLite 系统库：建结构 + 从原 MySQL 系统库搬数据。

SQLite 是系统库的默认后端（生产也可用）；并发/备份取舍见
`docs/deployment/data-and-migration.md`。多用户高并发生产建议 MySQL/PostgreSQL。

默认行为（对应 `GUANXIANG_SYS_*` 里的原库连接）：

1. 解析 `sql/001_guanxiang_sys.sql` + `sql/migrations/*.sql`，生成 SQLite 结构；
2. 建表、建索引、建 `ON UPDATE CURRENT_TIMESTAMP` 触发器、写 `sys_migration` 台账；
3. 连原 MySQL `guanxiang_sys`，按「目标列 ∩ 源列」逐表搬行（保留主键 id、
   口令哈希、权限、数据源、大模型配置与 Web 问数历史）；
4. 目标表非空时默认跳过（不覆盖本地新产生的审计/报告），`--refresh` 才覆盖；
5. 原库没有可用管理员时才创建（口令只经环境变量或随机生成并只打印一次）。

用法（在 backend 目录下）：

    python scripts/init_dev_sqlite.py
    python scripts/init_dev_sqlite.py --check
    python scripts/init_dev_sqlite.py --refresh
    python scripts/init_dev_sqlite.py --source none --with-demo

搬完后把脚本打印的两行写进 `backend/.env`（`.env` 不入库、不打印）：

    GUANXIANG_SYS_DRIVER=sqlite
    GUANXIANG_SYS_PATH=<脚本打印的绝对路径>

安全：只打印表名与行数，不打印任何行内容、口令或连接凭据。
"""

from __future__ import annotations

import argparse
import dataclasses
import getpass
import os
import re
import secrets
import sqlite3
import subprocess
import sys
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
for candidate in (str(BACKEND), str(HERE)):
    if candidate not in sys.path:
        sys.path.insert(0, candidate)

import config  # noqa: E402
import sqlite_schema  # noqa: E402
from app.datasource.sqlite import SqlitePathError  # noqa: E402
from app.sqlite_system import DATETIME_FORMAT, open_system_sqlite  # noqa: E402

DEFAULT_DB = config.BACKEND_DIR / "dev" / "guanxiang_sys.sqlite"
_IDENT = re.compile(r"^[A-Za-z_][\w$]*$")
_ALLOWED_SUFFIXES = {".sqlite", ".sqlite3", ".db"}


# --------------------------------------------------------------------------
# 路径与重建
# --------------------------------------------------------------------------

def target_path(db_arg: str | None) -> Path:
    if db_arg:
        path = Path(db_arg).expanduser()
    elif config.GUANXIANG_SYS.driver == "sqlite" and config.GUANXIANG_SYS.path:
        path = Path(config.GUANXIANG_SYS.path)
    else:
        path = DEFAULT_DB
    if not path.is_absolute():
        path = (config.BACKEND_DIR / path).resolve()
    return path


def _within_backend(path: Path) -> bool:
    try:
        path.resolve().relative_to(config.BACKEND_DIR.resolve())
        return True
    except ValueError:
        return False


def reset_file(path: Path, *, assume_yes: bool) -> None:
    if not path.exists():
        return
    if path.suffix.lower() not in _ALLOWED_SUFFIXES or not _within_backend(path):
        raise SystemExit(
            f"拒绝删除 {path}：只允许重建 backend/ 下的 .sqlite / .sqlite3 / .db 文件"
        )
    if not assume_yes:
        if not sys.stdin.isatty():
            raise SystemExit("非交互环境重建本地库必须加 --yes")
        answer = input(f"将删除本地系统库 {path}（不含远端库），继续？[y/N] ")
        if answer.strip().lower() not in {"y", "yes"}:
            raise SystemExit("已取消")
    for suffix in ("", "-wal", "-shm"):
        victim = Path(str(path) + suffix)
        if victim.exists():
            victim.unlink()
    print(f"已删除本地库：{path}")


# --------------------------------------------------------------------------
# 建结构
# --------------------------------------------------------------------------

def _add_missing_columns(conn: sqlite3.Connection, schema: sqlite_schema.Schema) -> list[str]:
    """给已有表补上迁移新增的列；返回补了哪些列（`表.列`）。

    只建表不补列，库结构会停在建库那天：迁移里的 ADD COLUMN 在 SQLite 侧
    由结构编译器折进 CREATE TABLE，`IF NOT EXISTS` 不会碰已有表，直到运行时
    才报「no column named」。这里把这件事在初始化时做掉。
    """
    added: list[str] = []
    for table in schema.tables.values():
        existing = {
            row[1] for row in conn.execute(f'PRAGMA table_info("{table.name}")')
        }
        if not existing:
            raise SystemExit(
                f"表 {table.name} 不存在，无法补列；请用 --reset 重建本地库"
            )
        for column in table.columns:
            if column.name in existing:
                continue
            try:
                conn.execute(sqlite_schema.add_column_sql(table.name, column))
            except sqlite_schema.SchemaError as exc:
                raise SystemExit(f"{exc}；请用 --reset 重建本地库") from exc
            added.append(f"{table.name}.{column.name}")
    return added


def apply_schema(path: Path, schema: sqlite_schema.Schema) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ddl = sqlite_schema.render_sqlite(schema)
    # 建表 → 补列 → 索引/触发器：索引可能引用新增列，必须排在其后
    tables_ddl = [s for s in ddl if s.lstrip().upper().startswith("CREATE TABLE")]
    rest_ddl = [s for s in ddl if s not in tables_ddl]
    conn = sqlite3.connect(str(path))
    try:
        for statement in tables_ddl:
            conn.execute(statement)
        added = _add_missing_columns(conn, schema)
        for statement in rest_ddl:
            conn.execute(statement)
        for filename in schema.applied_migrations:
            conn.execute(
                'INSERT OR IGNORE INTO "sys_migration" ("filename") VALUES (?)',
                (filename,),
            )
        conn.commit()
    finally:
        conn.close()
    for item in added:
        print(f"补列：{item}")
    print(
        f"结构就绪：{len(schema.tables)} 张表、"
        f"{sqlite_schema.trigger_count(schema)} 个更新时间触发器、"
        f"{len(schema.applied_migrations)} 条迁移台账"
        + (f"、补列 {len(added)} 个" if added else "")
    )


# --------------------------------------------------------------------------
# 从原 MySQL 搬数据
# --------------------------------------------------------------------------

def common_columns(source: list[str], target: list[str]) -> list[str]:
    """按目标列顺序取交集：结构始终以目标库为准。"""
    source_set = set(source)
    return [column for column in target if column in source_set]


def adapt_value(value):
    if isinstance(value, datetime):
        return value.strftime(DATETIME_FORMAT)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    return value


def _mysql_ident(name: str) -> str:
    if not _IDENT.match(name):
        raise SystemExit(f"拒绝非法表名/库名：{name!r}")
    return f"`{name}`"


def source_config(args):
    cfg = dataclasses.replace(config.GUANXIANG_SYS, driver="mysql")
    updates = {}
    if args.source_host:
        updates["host"] = args.source_host
    if args.source_port:
        updates["port"] = int(args.source_port)
    if args.source_user:
        updates["user"] = args.source_user
    if args.source_db:
        updates["database"] = args.source_db
    password = cfg.password
    if args.source_password_env:
        password = os.getenv(args.source_password_env, "")
        if not password:
            raise SystemExit(f"环境变量 {args.source_password_env} 为空")
    updates["password"] = password
    cfg = dataclasses.replace(cfg, **updates)
    missing = [
        name
        for name, value in (
            ("主机", cfg.host), ("账号", cfg.user),
            ("库名", cfg.database), ("密码", cfg.password),
        )
        if not value
    ]
    if missing:
        raise SystemExit(
            "原 MySQL 系统库连接信息不完整（缺：" + "、".join(missing) + "）。"
            "请检查 backend/.env 的 GUANXIANG_SYS_*，或用 --source-* / "
            "--source-password-env 显式指定；只想建空库可加 --source none。"
        )
    return cfg


def copy_from_mysql(
    target: Path,
    schema: sqlite_schema.Schema,
    source_cfg,
    *,
    refresh: bool,
) -> tuple[int, int]:
    """逐表搬行；返回 (搬入行数, 跳过表数)。不打印任何行内容。"""
    from app.db import connect

    try:
        source = connect(source_cfg)
    except Exception as exc:  # noqa: BLE001 —— 连不上要给出可执行的下一步
        raise SystemExit(
            f"连不上原 MySQL 系统库（{type(exc).__name__}）。"
            "请确认网络与凭据；也可以先用 --source none 建空库，稍后再搬。"
        ) from exc

    dest = open_system_sqlite(target)
    copied_rows = 0
    skipped = 0
    try:
        with source.cursor() as cur:
            cur.execute("SHOW TABLES")
            source_tables = {
                str(next(iter(row.values()))) for row in cur.fetchall()
            }
        with dest.cursor() as cur:
            cur.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
                " AND name NOT LIKE 'sqlite_%'"
            )
            dest_tables = {row["name"] for row in cur.fetchall()}

        for table_name, table in schema.tables.items():
            if table_name == "sys_migration":
                continue
            target_columns = [c.name for c in table.columns]
            if table_name not in source_tables:
                print(f"  源库无此表，跳过：{table_name}")
                continue
            with source.cursor() as cur:
                cur.execute(
                    f"SHOW COLUMNS FROM {_mysql_ident(source_cfg.database)}"
                    f".{_mysql_ident(table_name)}"
                )
                source_columns = [row["Field"] for row in cur.fetchall()]
            columns = common_columns(source_columns, target_columns)
            if not columns:
                print(f"  没有共同列，跳过：{table_name}")
                continue

            with dest.cursor() as cur:
                cur.execute(f'SELECT COUNT(*) AS n FROM "{table_name}"')
                existing = int(cur.fetchone()["n"])
            if existing and not refresh:
                print(f"  目标已有 {existing} 行，跳过：{table_name}（用 --refresh 覆盖）")
                skipped += 1
                continue
            if existing and refresh:
                with dest.cursor() as cur:
                    cur.execute(f'DELETE FROM "{table_name}"')

            select_sql = (
                "SELECT " + ", ".join(f"`{c}`" for c in columns)
                + f" FROM {_mysql_ident(source_cfg.database)}"
                + f".{_mysql_ident(table_name)}"
            )
            with source.cursor() as cur:
                cur.execute(select_sql)
                rows = cur.fetchall()
            if not rows:
                print(f"  0 行：{table_name}")
                continue

            values = [
                tuple(adapt_value(row.get(column)) for column in columns)
                for row in rows
            ]
            columns_sql = ", ".join(f'"{c}"' for c in columns)
            placeholders = ", ".join(["%s"] * len(columns))
            with dest.cursor() as cur:
                cur.executemany(
                    f'INSERT INTO "{table_name}" ({columns_sql}) '
                    f"VALUES ({placeholders})",
                    values,
                )
            copied_rows += len(values)
            print(f"  {len(values)} 行：{table_name}")

        dest.commit()
    except Exception:
        dest.rollback()
        raise
    finally:
        dest.close()
        source.close()
    return copied_rows, skipped


# --------------------------------------------------------------------------
# 管理员兜底
# --------------------------------------------------------------------------

def _existing_admins(conn) -> list[str]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT username FROM sys_admin_user"
            " WHERE username IS NOT NULL AND username <> ''"
            " AND password_hash IS NOT NULL AND status = 1"
            " ORDER BY id"
        )
        return [row["username"] for row in cur.fetchall()]


def _resolve_admin_password(args) -> str | None:
    if args.admin_password_env:
        value = os.getenv(args.admin_password_env, "")
        if not value:
            raise SystemExit(f"环境变量 {args.admin_password_env} 为空")
        return value
    if not args.reset_admin_password:
        return None
    if not sys.stdin.isatty():
        raise SystemExit("非交互环境重置管理员口令请用 --admin-password-env")
    first = getpass.getpass("请输入新的管理员口令：")
    second = getpass.getpass("再输一次：")
    if first != second or not first:
        raise SystemExit("两次输入不一致或口令为空")
    return first


def ensure_admin(conn, args) -> None:
    from create_admin import ensure_full_access_user, upsert_admin

    admins = _existing_admins(conn)
    reset = args.reset_admin_password or bool(args.admin_password_env)
    if admins and not reset:
        print("管理员已在原库数据中：用户名 " + "、".join(admins))
        return

    password = _resolve_admin_password(args)
    generated = False
    if password is None:
        password = secrets.token_urlsafe(12)
        generated = True
    username = args.admin_username or "admin"
    admin_id = upsert_admin(
        conn,
        username=username,
        password=password,
        role="system_admin",
        name=username,
    )
    if args.full_access or generated or not admins:
        user_id, domains = ensure_full_access_user(conn, name=username)
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE sys_admin_user SET user_id = %s WHERE id = %s",
                (user_id, admin_id),
            )
        print(f"业务身份已绑定：user_id={user_id}，数据域 {domains or '（暂无）'}")
    conn.commit()
    if generated:
        print(f"已创建管理员 {username}；初始口令（仅显示一次）：{password}")
    else:
        print(f"管理员 {username} 的口令已按传入值设置（未打印）")


# --------------------------------------------------------------------------
# 校验
# --------------------------------------------------------------------------

def check(path: Path, schema: sqlite_schema.Schema) -> int:
    if not path.exists():
        print(f"本地库不存在：{path}")
        return 1
    conn = sqlite3.connect(str(path))
    problems = 0
    try:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
                " AND name NOT LIKE 'sqlite_%'"
            )
        }
        expected = set(schema.tables)
        missing = sorted(expected - tables)
        extra = sorted(tables - expected)
        if missing:
            problems += 1
            print("缺表：" + "、".join(missing))
        if extra:
            print("多出的表（不影响运行）：" + "、".join(extra))

        ledger = {
            row[0] for row in conn.execute('SELECT filename FROM "sys_migration"')
        }
        missing_ledger = sorted(set(schema.applied_migrations) - ledger)
        if missing_ledger:
            problems += 1
            print("台账缺项：" + "、".join(missing_ledger))

        # 迁移里的加列不会改已有表：缺列必须在运行前发现，而不是等写入报错
        for name, table in schema.tables.items():
            if name not in tables:
                continue
            columns = {
                row[1] for row in conn.execute(f'PRAGMA table_info("{name}")')
            }
            missing_columns = [c.name for c in table.columns if c.name not in columns]
            if missing_columns:
                problems += 1
                print(
                    f"表 {name} 缺列：" + "、".join(missing_columns)
                    + "（重跑本脚本可补列）"
                )

        triggers = conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type = 'trigger'"
        ).fetchone()[0]
        if triggers != sqlite_schema.trigger_count(schema):
            problems += 1
            print(
                f"触发器数量不符：期望 {sqlite_schema.trigger_count(schema)}，"
                f"实际 {triggers}"
            )

        checks = [
            ("数据域", "SELECT COUNT(*) FROM sys_data_domain"),
            ("业务用户", "SELECT COUNT(*) FROM sys_user"),
            ("管理员", "SELECT COUNT(*) FROM sys_admin_user"),
            ("数据源", "SELECT COUNT(*) FROM sys_datasource"),
            ("大模型配置", "SELECT COUNT(*) FROM sys_llm_config"),
            ("权限规则", "SELECT COUNT(*) FROM sys_perm_rule"),
            ("Web 线程", "SELECT COUNT(*) FROM sys_web_thread"),
            ("Web 提问", "SELECT COUNT(*) FROM sys_web_ask"),
        ]
        for label, sql in checks:
            try:
                count = conn.execute(sql).fetchone()[0]
            except sqlite3.Error as exc:
                problems += 1
                print(f"{label}：查询失败（{exc}）")
                continue
            print(f"{label}：{count}")

        query_source = conn.execute(
            "SELECT COUNT(*) FROM sys_datasource WHERE is_default = 1 AND status = 1"
        ).fetchone()[0]
        if not query_source:
            print("提示：没有平台查询源；问数会返回 503，到「数据接入」登记或 --with-demo")

        admins = conn.execute(
            "SELECT COUNT(*) FROM sys_admin_user"
            " WHERE username IS NOT NULL AND username <> ''"
            " AND password_hash IS NOT NULL AND status = 1"
        ).fetchone()[0]
        if not admins:
            problems += 1
            print("没有可登录的管理员：请重跑本脚本（不带 --check）补建")
    finally:
        conn.close()
    if problems:
        print(f"校验未通过：{problems} 项需要处理")
        return 1
    print("校验通过。")
    return 0


# --------------------------------------------------------------------------
# 演示库（可选）
# --------------------------------------------------------------------------

def run_demo(path: Path) -> None:
    env = dict(os.environ)
    env["GUANXIANG_SYS_DRIVER"] = "sqlite"
    env["GUANXIANG_SYS_PATH"] = str(path)
    build = HERE / "demo" / "build_all_demos.py"
    seed = HERE / "demo" / "seed_demo_domains.py"
    subprocess.run([sys.executable, str(build), "--force"], check=True,
                   cwd=config.BACKEND_DIR, env=env)
    subprocess.run([sys.executable, str(seed), "--grant-all"], check=True,
                   cwd=config.BACKEND_DIR, env=env)


# --------------------------------------------------------------------------
# 入口
# --------------------------------------------------------------------------

def print_next_steps(path: Path) -> None:
    print()
    print("把下面两行加入 backend/.env（.env 不入库）：")
    print("  GUANXIANG_SYS_DRIVER=sqlite")
    print(f"  GUANXIANG_SYS_PATH={path.as_posix()}")
    if not config.SESSION_SECRET:
        print("另外建议设置 SESSION_SECRET（本地随便生成一个）：")
        print('  python -c "import secrets;print(secrets.token_hex(32))"')


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="初始化本地 SQLite 系统库（仅开发/测试）"
    )
    parser.add_argument("--db", default=None, help="本地库路径（默认 backend/dev/guanxiang_sys.sqlite）")
    parser.add_argument("--reset", action="store_true", help="删除并重建本地库文件")
    parser.add_argument("--yes", action="store_true", help="非交互环境重建时确认")
    parser.add_argument(
        "--source", choices=("mysql", "none"), default="mysql",
        help="数据来源：mysql=原 MySQL 系统库（默认）；none=只建空结构",
    )
    parser.add_argument("--source-host", default=None)
    parser.add_argument("--source-port", default=None)
    parser.add_argument("--source-user", default=None)
    parser.add_argument("--source-db", default=None)
    parser.add_argument(
        "--source-password-env", default=None,
        help="原库密码所在环境变量名（默认 GUANXIANG_SYS_PASSWORD）",
    )
    parser.add_argument("--refresh", action="store_true", help="目标表非空时也覆盖为源库快照")
    parser.add_argument("--check", action="store_true", help="只校验，不写库")
    parser.add_argument("--admin-username", default=None)
    parser.add_argument("--admin-password-env", default=None)
    parser.add_argument("--reset-admin-password", action="store_true")
    parser.add_argument("--full-access", action="store_true", help="新建/重置管理员时开通全权限业务身份")
    parser.add_argument("--with-demo", action="store_true", help="额外生成并登记 O2O 演示库")
    args = parser.parse_args(argv)

    path = target_path(args.db)
    schema = sqlite_schema.compile_schema()

    if args.check:
        return check(path, schema)

    print(f"本地系统库：{path}")
    if args.reset:
        reset_file(path, assume_yes=args.yes)
    apply_schema(path, schema)

    if args.source == "mysql":
        cfg = source_config(args)
        rows, skipped = copy_from_mysql(
            path, schema, cfg, refresh=args.refresh
        )
        print(f"搬运完成：{rows} 行；跳过 {skipped} 张非空表")
    else:
        print("按 --source none 建了空结构，未搬数据。")

    conn = open_system_sqlite(path)
    try:
        ensure_admin(conn, args)
    finally:
        conn.close()

    if args.with_demo:
        print("生成并登记 O2O 演示库……")
        run_demo(path)

    print_next_steps(path)
    print()
    print("下一步：编辑 backend/.env 后运行 bash scripts/dev.sh")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
