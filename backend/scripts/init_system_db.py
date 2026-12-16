"""初始化系统库：SQLite（默认）或 PostgreSQL。

唯一 schema 来源仍是 `sql/001_guanxiang_sys.sql` + `sql/migrations/*.sql`；
本脚本把同一份结构渲染成目标后端的 DDL：

- `--driver sqlite`：委托 `init_dev_sqlite.py`（建表/补列/搬 MySQL 数据/管理员）；
- `--driver postgresql`：建表/索引/更新时间触发器/迁移台账，可选建管理员。

首版 PostgreSQL 不搬 MySQL 数据（`--source none` 语义）：新库从空结构开始，
用 `create_admin.py` 或本脚本的 `--admin-*` 建第一个管理员。

用法（在 backend 目录下）：
  python scripts/init_system_db.py --driver sqlite
  python scripts/init_system_db.py --driver postgresql --check
  python scripts/init_system_db.py --driver postgresql --admin-username admin \
      --admin-password-env ADMIN_PW --full-access

安全：只打印表名/行数/状态，不打印任何行内容、口令或连接凭据。
"""

from __future__ import annotations

import argparse
import dataclasses
import os
import secrets
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
for candidate in (str(BACKEND), str(HERE)):
    if candidate not in sys.path:
        sys.path.insert(0, candidate)

import config  # noqa: E402
import sqlite_schema  # noqa: E402


def _strip_driver(argv: list[str]) -> list[str]:
    filtered: list[str] = []
    skip = False
    for arg in argv:
        if skip:
            skip = False
            continue
        if arg == "--driver":
            skip = True
            continue
        if arg.startswith("--driver="):
            continue
        filtered.append(arg)
    return filtered


def _pg_connect():
    from app.postgres_system import connect_postgres_system

    cfg = dataclasses.replace(config.GUANXIANG_SYS, driver="postgresql")
    missing = [
        name
        for name, value in (
            ("GUANXIANG_SYS_HOST", cfg.host),
            ("GUANXIANG_SYS_USER", cfg.user),
            ("GUANXIANG_SYS_DB", cfg.database),
            ("GUANXIANG_SYS_PASSWORD", cfg.password),
        )
        if not value
    ]
    if missing:
        raise SystemExit(
            "PostgreSQL 系统库连接信息不完整（缺：" + "、".join(missing) + "）"
        )
    return connect_postgres_system(cfg)


def _pg_tables(conn) -> set[str]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT table_name FROM information_schema.tables"
            " WHERE table_schema = current_schema() AND table_type = 'BASE TABLE'"
        )
        return {row["table_name"] for row in cur.fetchall()}


def _pg_columns(conn, table: str) -> set[str]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_schema = current_schema() AND table_name = %s",
            (table,),
        )
        return {row["column_name"] for row in cur.fetchall()}


def _apply_schema(conn, schema: sqlite_schema.Schema) -> None:
    try:
        with conn.cursor() as cur:
            for statement in sqlite_schema.render_postgres(schema):
                cur.execute(statement)
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def _add_missing_columns(conn, schema: sqlite_schema.Schema) -> list[str]:
    added: list[str] = []
    for table in schema.tables.values():
        existing = _pg_columns(conn, table.name)
        if not existing:
            continue
        for column in table.columns:
            if column.name in existing:
                continue
            try:
                sql = sqlite_schema.add_column_sql_pg(table.name, column)
            except sqlite_schema.SchemaError as exc:
                raise SystemExit(f"{exc}；请重建 PostgreSQL 系统库") from exc
            with conn.cursor() as cur:
                cur.execute(sql)
            added.append(f"{table.name}.{column.name}")
    conn.commit()
    return added


def _record_ledger(conn, schema: sqlite_schema.Schema) -> None:
    with conn.cursor() as cur:
        for filename in schema.applied_migrations:
            cur.execute(
                "INSERT INTO sys_migration (filename) VALUES (%s)"
                " ON CONFLICT DO NOTHING",
                (filename,),
            )
    conn.commit()


def _check(conn, schema: sqlite_schema.Schema) -> int:
    tables = _pg_tables(conn)
    expected = set(schema.tables)
    missing = sorted(expected - tables)
    problems = 0
    if missing:
        problems += 1
        print("缺表：" + "、".join(missing))
    for name in sorted(expected & tables):
        existing = _pg_columns(conn, name)
        missing_columns = [c.name for c in schema.tables[name].columns if c.name not in existing]
        if missing_columns:
            problems += 1
            print(f"表 {name} 缺列：" + "、".join(missing_columns))
    with conn.cursor() as cur:
        cur.execute("SELECT filename FROM sys_migration")
        ledger = {row["filename"] for row in cur.fetchall()}
    missing_ledger = sorted(set(schema.applied_migrations) - ledger)
    if missing_ledger:
        problems += 1
        print("台账缺项：" + "、".join(missing_ledger))
    with conn.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) AS n FROM information_schema.triggers"
            " WHERE trigger_schema = current_schema()"
        )
        row = cur.fetchone()
    triggers = int((row or {}).get("n") or 0)
    if triggers < sqlite_schema.trigger_count(schema):
        problems += 1
        print(
            f"触发器数量不足：期望至少 {sqlite_schema.trigger_count(schema)}，实际 {triggers}"
        )
    print(f"表：{len(expected & tables)}/{len(expected)}；触发器：{triggers}")
    if problems:
        print(f"校验未通过：{problems} 项需要处理")
        return 1
    print("校验通过。")
    return 0


def _ensure_admin(conn, args) -> None:
    from create_admin import ensure_full_access_user, upsert_admin

    with conn.cursor() as cur:
        cur.execute(
            "SELECT username FROM sys_admin_user"
            " WHERE username IS NOT NULL AND username <> ''"
            " AND password_hash IS NOT NULL AND status = 1 ORDER BY id"
        )
        admins = [row["username"] for row in cur.fetchall()]
    if admins:
        print("管理员已存在：用户名 " + "、".join(admins))
        return
    password = None
    generated = False
    if args.admin_password_env:
        password = os.getenv(args.admin_password_env, "")
        if not password:
            raise SystemExit(f"环境变量 {args.admin_password_env} 为空")
    if password is None:
        password = secrets.token_urlsafe(12)
        generated = True
    username = args.admin_username or "admin"
    admin_id = upsert_admin(
        conn, username=username, password=password, role="system_admin", name=username
    )
    if args.full_access or generated:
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
        print(f"管理员 {username} 已创建（口令未打印）")


def _pg_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="初始化 PostgreSQL 系统库")
    parser.add_argument("--check", action="store_true", help="只校验，不写库")
    parser.add_argument("--reset", action="store_true", help="删除已知表后重建（危险）")
    parser.add_argument("--yes", action="store_true", help="非交互确认重建")
    parser.add_argument("--admin-username", default=None)
    parser.add_argument("--admin-password-env", default=None)
    parser.add_argument("--full-access", action="store_true")
    args = parser.parse_args(argv)

    schema = sqlite_schema.compile_schema()
    conn = _pg_connect()
    try:
        if args.check:
            return _check(conn, schema)
        if args.reset:
            if not args.yes and not sys.stdin.isatty():
                raise SystemExit("非交互环境重建必须加 --yes")
            if not args.yes:
                answer = input("将删除 PostgreSQL 系统库中的已知表，继续？[y/N] ")
                if answer.strip().lower() not in {"y", "yes"}:
                    raise SystemExit("已取消")
            with conn.cursor() as cur:
                for table in reversed(list(schema.tables)):
                    cur.execute(f'DROP TABLE IF EXISTS "{table}" CASCADE')
            conn.commit()
            print("已删除已知表。")
        _apply_schema(conn, schema)
        added = _add_missing_columns(conn, schema)
        _record_ledger(conn, schema)
        print(
            f"结构就绪：{len(schema.tables)} 张表、"
            f"{sqlite_schema.trigger_count(schema)} 个更新时间触发器、"
            f"{len(schema.applied_migrations)} 条迁移台账"
            + (f"、补列 {len(added)} 个" if added else "")
        )
        _ensure_admin(conn, args)
    finally:
        conn.close()
    print()
    print("把下面几行加入 backend/.env（.env 不入库）：")
    print("  GUANXIANG_SYS_DRIVER=postgresql")
    print(f"  GUANXIANG_SYS_DB={config.GUANXIANG_SYS.database or '<库名>'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    driver = config.GUANXIANG_SYS.driver
    for index, arg in enumerate(raw):
        if arg == "--driver" and index + 1 < len(raw):
            driver = raw[index + 1]
        elif arg.startswith("--driver="):
            driver = arg.split("=", 1)[1]
    driver = (driver or "sqlite").strip().lower()
    if driver == "sqlite":
        import init_dev_sqlite

        args = _strip_driver(raw)
        # 新脚本默认空库起步；要搬旧 MySQL 系统库需显式 --source mysql
        if not any(a == "--source" or a.startswith("--source=") for a in args):
            args.extend(["--source", "none"])
        return init_dev_sqlite.main(args)
    if driver == "postgresql":
        return _pg_main(_strip_driver(raw))
    raise SystemExit(f"不支持的系统库驱动：{driver}（可选 sqlite / postgresql）")


if __name__ == "__main__":
    raise SystemExit(main())
