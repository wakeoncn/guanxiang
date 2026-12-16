"""同步语义层字段元数据 sys_column_meta（从业务库 information_schema 补全缺失列）。

幂等：只 INSERT 缺失列，不改写已有人工维护的 comment/semantics/unit/sample_values。
只读业务库 sales 的 information_schema（列名 + 注释），写系统库 guanxiang_sys。

背景：表注册进 sys_table_meta 后，sys_column_meta 有时只补了「度量列」、漏了共享维度/时间列
（YEAR/MONTH/PROV_COMPANY/PROVINCE…），导致 SQL 列白名单不全——LLM 一旦 GROUP BY 时间/组织，
就被「列不在白名单」拦截（如「2025年4月各组织指标完成率」命中 sales_target）。

跳过规则：无注释列（内部列）与自增主键 id 不进语义层白名单。
"""

from __future__ import annotations

import os
import sys

import pymysql

# 允许从任意目录运行（把 backend/ 加入 sys.path 以导入 config）
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config


def _load_enabled_tables(cur) -> list[str]:
    cur.execute("SELECT table_name FROM sys_table_meta WHERE enabled = 1")
    return [r["table_name"] for r in cur.fetchall()]


def _load_actual_columns(cur, database: str, table: str) -> list[dict]:
    cur.execute(
        "SELECT COLUMN_NAME, COLUMN_COMMENT"
        " FROM information_schema.COLUMNS"
        " WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s",
        (database, table),
    )
    return cur.fetchall()


def _load_registered_columns(cur, table: str) -> set[str]:
    cur.execute("SELECT column_name FROM sys_column_meta WHERE table_name = %s", (table,))
    return {r["column_name"] for r in cur.fetchall()}


def _should_skip(name: str, comment: str) -> bool:
    """内部列不进白名单：无注释列 + 自增主键 id。"""
    return name.lower() == "id" or not comment.strip()


def main() -> None:
    sys_cfg = config.GUANXIANG_SYS
    sales_cfg = config.SALES

    sys_conn = pymysql.connect(
        host=sys_cfg.host, port=sys_cfg.port, user=sys_cfg.user,
        password=sys_cfg.password, database=sys_cfg.database,
        charset="utf8mb4", cursorclass=pymysql.cursors.DictCursor,
    )
    sales_conn = pymysql.connect(
        host=sales_cfg.host, port=sales_cfg.port, user=sales_cfg.user,
        password=sales_cfg.password, database=sales_cfg.database,
        charset="utf8mb4", cursorclass=pymysql.cursors.DictCursor,
    )

    try:
        with sys_conn.cursor() as cur, sales_conn.cursor() as bcur:
            tables = _load_enabled_tables(cur)
            if not tables:
                print("无启用表，无需同步。")
                return

            total_added = 0
            for table in tables:
                registered = _load_registered_columns(cur, table)
                try:
                    actual = _load_actual_columns(bcur, sales_cfg.database, table)
                except pymysql.err.ProgrammingError as e:
                    print(f"[{table}] 业务库无此表，跳过（{e}）")
                    continue

                added = 0
                for c in actual:
                    name = c["COLUMN_NAME"]
                    comment = (c["COLUMN_COMMENT"] or "").strip()
                    if _should_skip(name, comment):
                        continue
                    if name in registered:
                        continue
                    cur.execute(
                        "INSERT INTO sys_column_meta (table_name, column_name, column_comment)"
                        " VALUES (%s, %s, %s)",
                        (table, name, comment),
                    )
                    added += 1
                total_added += added
                if added:
                    print(f"[{table}] 新增 {added} 列")
                else:
                    print(f"[{table}] 无缺失")

        sys_conn.commit()
        print(f"\n同步完成，共新增 {total_added} 列（幂等，可重复运行）。")
    finally:
        sys_conn.close()
        sales_conn.close()


if __name__ == "__main__":
    main()
