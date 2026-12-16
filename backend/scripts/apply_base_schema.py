"""执行 sql/001_*.sql 建表（不建库、不切库，可重复执行）。

为什么不是 `mysql < sql/001_guanxiang_sys.sql`：这台机器上没有 mysql 命令行客户端，
而 001 开头有两条应用账号执行不了的语句——

  1. `CREATE DATABASE IF NOT EXISTS guanxiang_sys ...`
     应用账号只有 `ALL PRIVILEGES ON guanxiang_sys.*`，没有全局 CREATE 权限，
     即使库已存在，这条也会报 1044 Access denied。
  2. `USE guanxiang_sys`
     连接本来就连在目标库上，多余。

因此本脚本跳过这两类语句，只执行建表语句；已存在的表跳过（001 是「从零建库」
写法，表存在会报 1050）。库本身必须由 DBA 先建好并授权（见
docs/deployment/data-and-migration.md 2.1）。

用法（在 backend 目录下）：
  python scripts/apply_base_schema.py --dry-run    # 只列出将执行/跳过的语句
  python scripts/apply_base_schema.py              # 执行

安全：只读本仓库 sql/ 目录；不打印连接凭据。
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.db import connect_sys
from scripts.apply_migrations import split_statements

SQL_DIR = Path(__file__).resolve().parents[1] / "sql"

_TABLE_RE = re.compile(
    r"^CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[`\"]?([A-Za-z0-9_]+)[`\"]?",
    re.IGNORECASE,
)

REASON_CREATE_DB = "建库语句（库由 DBA 建好，应用账号无全局 CREATE 权限）"
REASON_USE_DB = "切库语句（连接已在目标库）"
REASON_EXISTS = "表已存在"


@dataclass(frozen=True)
class Skipped:
    statement: str
    reason: str


def table_name(statement: str) -> str | None:
    """从 CREATE TABLE 语句里取表名；不是建表语句返回 None。"""
    match = _TABLE_RE.match(statement.lstrip())
    return match.group(1) if match else None


def plan_statements(
    text: str, existing_tables: set[str]
) -> tuple[list[str], list[Skipped]]:
    """把整份脚本分成「要执行」与「跳过（附原因）」两部分，保持文件内顺序。"""
    to_run: list[str] = []
    skipped: list[Skipped] = []
    for statement in split_statements(text):
        head = statement.lstrip().upper()
        if head.startswith("CREATE DATABASE") or head.startswith("CREATE SCHEMA"):
            skipped.append(Skipped(statement, REASON_CREATE_DB))
            continue
        if head == "USE" or head.startswith("USE "):
            skipped.append(Skipped(statement, REASON_USE_DB))
            continue
        name = table_name(statement)
        if name is not None and name in existing_tables:
            skipped.append(Skipped(statement, REASON_EXISTS))
            continue
        to_run.append(statement)
    return to_run, skipped


def existing_tables(conn) -> set[str]:
    with conn.cursor() as cur:
        cur.execute("SHOW TABLES")
        return {str(list(row.values())[0]) for row in cur.fetchall()}


def _base_file() -> Path:
    files = sorted(SQL_DIR.glob("001_*.sql"))
    if len(files) != 1:
        raise SystemExit(f"在 {SQL_DIR} 下应恰好有一个 001_*.sql，实际 {len(files)} 个")
    return files[0]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="执行 001 建表脚本（跳过建库/切库/已存在的表）")
    parser.add_argument("--dry-run", action="store_true", help="只列出计划，不执行")
    args = parser.parse_args(argv)

    import config

    if config.GUANXIANG_SYS.driver != "mysql":
        raise SystemExit(
            f"当前系统库是 {config.GUANXIANG_SYS.driver}：请运行 "
            f"python scripts/init_system_db.py --driver {config.GUANXIANG_SYS.driver} "
            "建结构/补列；本脚本只用于 MySQL。"
        )

    path = _base_file()
    text = path.read_text(encoding="utf-8")

    conn = connect_sys()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT DATABASE() AS db")
            current = list(cur.fetchone().values())[0]
        present = existing_tables(conn)
        to_run, skipped = plan_statements(text, present)

        print(f"目标库：{current}（现有表 {len(present)} 张）")
        print(f"脚本：{path.name} —— 将执行 {len(to_run)} 条，跳过 {len(skipped)} 条")
        for item in skipped:
            print(f"  [跳过] {item.reason}：{item.statement.splitlines()[0][:70]}")

        if args.dry_run:
            for statement in to_run:
                label = table_name(statement) or "非建表语句"
                print(f"  [执行] {label}")
            return 0

        if not to_run:
            print("没有需要执行的语句。")
            return 0

        with conn.cursor() as cur:
            for statement in to_run:
                cur.execute(statement)
        conn.commit()
        print(f"完成：本次建表 {len(to_run)} 条。")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
