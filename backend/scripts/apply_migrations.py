"""按文件名序执行 sql/migrations/*.sql（幂等）。

为什么需要 ledger：早期迁移（如 20260907 的 ALTER TABLE ADD COLUMN）不是
IF NOT EXISTS 写法，重复执行会报 1060 Duplicate column 而中断。因此用
sys_migration 记账，只执行未记录过的文件；已执行的跳过。

目标库：文件头写 `-- target: sales` 的迁移在业务库执行，其余默认在系统库执行。
台账 `sys_migration` 始终记在系统库（业务库迁移执行完也会登记）。

用法（在 backend 目录下）：
  python scripts/apply_migrations.py --dry-run     # 只列出待执行文件（含目标库）
  python scripts/apply_migrations.py               # 执行
  python scripts/apply_migrations.py --only 20261101_create_perm_rule_tables.sql
  python scripts/apply_migrations.py --mark-applied some_sales_migration.sql
                                                    # 手工执行过的文件补记账

安全：只读本仓库的 sql/migrations/ 目录；不打印连接凭据。
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.db import connect_sales, connect_sys

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "sql" / "migrations"

#: 迁移文件的 `-- target:` 取值 → 连接工厂。
#: 默认 sys：绝大多数迁移改的是系统库自己的表；改业务库的迁移必须在文件头声明，
#: 否则会在系统库里找不到业务表而报 1146（真实踩过，见 target_of 的说明）。
TARGETS = {"sys": connect_sys, "sales": connect_sales}
DEFAULT_TARGET = "sys"

LEDGER_DDL = """
CREATE TABLE IF NOT EXISTS sys_migration (
  filename   VARCHAR(200) NOT NULL PRIMARY KEY,
  applied_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
) COMMENT='迁移执行记录（apply_migrations.py 记账，保证幂等）'
"""


def split_statements(text: str) -> list[str]:
    """把 SQL 文本切成可逐条执行的语句。

    - 去掉 `--` 行注释（不进入字符串）；
    - 单引号字符串内的分号不算语句结束（COMMENT 'a;b' 不会被切坏）；
    - 反斜杠转义与 '' 转义都按 MySQL 语义处理；
    - 丢弃纯注释/空语句。
    """
    statements: list[str] = []
    current: list[str] = []
    in_string = False
    escaped = False
    in_line_comment = False
    i = 0
    length = len(text)
    while i < length:
        ch = text[i]
        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
                current.append(ch)
            i += 1
            continue
        if in_string:
            current.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == "'":
                if i + 1 < length and text[i + 1] == "'":  # '' 转义
                    current.append("'")
                    i += 2
                    continue
                in_string = False
            i += 1
            continue
        if ch == "-" and i + 1 < length and text[i + 1] == "-":
            in_line_comment = True
            i += 2
            continue
        if ch == "'":
            in_string = True
            current.append(ch)
            i += 1
            continue
        if ch == ";":
            statements.append("".join(current))
            current = []
            i += 1
            continue
        current.append(ch)
        i += 1
    statements.append("".join(current))
    return [s.strip() for s in statements if s.strip()]


_TARGET_RE = re.compile(r"^\s*--\s*target:\s*([A-Za-z]+)\s*$", re.IGNORECASE)


def target_of(text: str) -> str:
    """读文件头部的 `-- target: sales` 声明，默认 `sys`。

    为什么需要：`some_sales_migration.sql` 改的是业务库的表，而执行器一律
    连系统库，报 `Table 'guanxiang_sys.sales_detail' doesn't exist`。
    文件本身没错，是「去哪个库执行」这件事没写在文件里。

    只在**第一条语句之前**查找（header），避免正文/字符串里偶然出现的注释被误认。
    """
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("--"):
            match = _TARGET_RE.match(stripped)
            if match:
                name = match.group(1).lower()
                if name not in TARGETS:
                    raise ValueError(
                        f"未知的迁移目标库：{name}（可选：{'/'.join(TARGETS)}）"
                    )
                return name
            continue
        break
    return DEFAULT_TARGET


def pending_files(conn, only: str | None = None) -> tuple[list[Path], list[str]]:
    """返回 (待执行文件, 已执行文件名)。"""
    files = sorted(p for p in MIGRATIONS_DIR.glob("*.sql"))
    if only:
        files = [p for p in files if p.name == only]
        if not files:
            raise SystemExit(f"未找到迁移文件：{only}")
    with conn.cursor() as cur:
        cur.execute("SELECT filename FROM sys_migration")
        applied = {r["filename"] for r in cur.fetchall()}
    return [p for p in files if p.name not in applied], sorted(applied)


def _ensure_ledger(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(LEDGER_DDL)


def _record(conn, filename: str) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "INSERT IGNORE INTO sys_migration (filename) VALUES (%s)", (filename,)
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="按序执行迁移（幂等）")
    parser.add_argument("--dry-run", action="store_true", help="只列出待执行文件")
    parser.add_argument("--only", default=None, help="只执行指定文件名")
    parser.add_argument(
        "--mark-applied", default=None,
        help="把指定文件记为已执行（用于此前手工执行过的迁移）",
    )
    args = parser.parse_args()

    import config

    if config.GUANXIANG_SYS.driver != "mysql":
        raise SystemExit(
            f"当前系统库是 {config.GUANXIANG_SYS.driver}：请运行 "
            f"python scripts/init_system_db.py --driver {config.GUANXIANG_SYS.driver} "
            "建结构/补列；本脚本只用于 MySQL。"
        )

    # 台账永远在系统库；业务库迁移只借用 sales 连接执行语句，不碰台账。
    sys_conn = connect_sys()
    extra_conns: dict[str, object] = {}
    try:
        _ensure_ledger(sys_conn)
        if args.mark_applied:
            _record(sys_conn, args.mark_applied)
            sys_conn.commit()
            print(f"已记账：{args.mark_applied}")
            return

        todo, applied = pending_files(sys_conn, args.only)
        if not todo:
            print(f"无待执行迁移（已执行 {len(applied)} 个）")
            return
        if args.dry_run:
            print(f"待执行 {len(todo)} 个：")
            for path in todo:
                target = target_of(path.read_text(encoding="utf-8"))
                print(f"  {path.name}  [→ {target}]")
            return

        def conn_for(target: str):
            if target == "sys":
                return sys_conn
            if target not in extra_conns:
                extra_conns[target] = TARGETS[target]()
            return extra_conns[target]

        for path in todo:
            text = path.read_text(encoding="utf-8")
            target = target_of(text)
            statements = split_statements(text)
            target_conn = conn_for(target)
            with target_conn.cursor() as cur:
                for stmt in statements:
                    cur.execute(stmt)
            target_conn.commit()
            _record(sys_conn, path.name)
            sys_conn.commit()
            print(f"已执行：{path.name}（{len(statements)} 条语句，库 {target}）")
        print(f"完成：本次执行 {len(todo)} 个，累计 {len(applied) + len(todo)} 个")
    finally:
        for conn in extra_conns.values():
            conn.close()
        sys_conn.close()


if __name__ == "__main__":
    main()
