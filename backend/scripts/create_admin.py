"""创建（或重置口令的）管理员账号，可选同时开通全权限业务身份。

登录已改为用户名 + 密码（`POST /api/auth/login`），而 `sys_admin_user` 里
只有手机号的老账号没有用户名和口令，无法登录——本脚本就是补这一刀的入口。

做了什么：
  1. 在 `sys_admin_user` 写/更新 username + password_hash + role_type；
  2. `--full-access` 时同时建一个业务用户（sys_user），给它所有数据域的域权限，
     并写 5 个已管控维度的 `["*"]` 规则（= 全量可见），再绑到管理员账号上；
  3. 全程不打印口令。

口令只存 PBKDF2-SHA256 哈希（app/password.py）。`--password` 走命令行会留在
shell 历史里，所以更推荐 `--password-env` 或交互输入（不回显）。

用法（在 backend 目录下）：
  python scripts/create_admin.py --username admin --role system_admin --full-access
  python scripts/create_admin.py --username admin --password-env ADMIN_PW --reset

安全：不打印口令；不打印连接凭据。
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.db import connect_sys
from app.password import hash_password
from app.permission.rules import load_dimensions

ROLES = ("system_admin", "business_admin", "data_admin", "web_user")


def _resolve_password(args) -> str:
    if args.password_env:
        value = os.getenv(args.password_env, "")
        if not value:
            raise SystemExit(f"环境变量 {args.password_env} 为空")
        return value
    if args.password:
        print("⚠ 口令经命令行传入，会留在 shell 历史里；建议改用 --password-env", file=sys.stderr)
        return args.password
    if not sys.stdin.isatty():
        raise SystemExit("非交互环境：请用 --password-env <变量名> 传入口令")
    first = getpass.getpass("请输入口令：")
    second = getpass.getpass("再输一次：")
    if first != second:
        raise SystemExit("两次输入的口令不一致")
    if not first:
        raise SystemExit("口令不能为空")
    return first


def upsert_admin(conn, *, username, password, role, name, phone: str | None = None) -> int:
    digest = hash_password(password)
    with conn.cursor() as cur:
        cur.execute("SELECT id FROM sys_admin_user WHERE username = %s", (username,))
        row = cur.fetchone()
        if row:
            cur.execute(
                "UPDATE sys_admin_user SET password_hash = %s, role_type = %s,"
                " name = %s, phone = %s, status = 1 WHERE id = %s",
                (digest, role, name, phone, row["id"]),
            )
            return int(row["id"])
        cur.execute(
            "INSERT INTO sys_admin_user"
            " (username, password_hash, name, role_type, phone, status)"
            " VALUES (%s, %s, %s, %s, %s, 1)",
            (username, digest, name, role, phone),
        )
        return int(cur.lastrowid)


def ensure_full_access_user(conn, *, name: str) -> tuple[int, list[int]]:
    """建（或复用同名）业务用户，并授予所有数据域 + 每个已管控维度的全量规则。

    已管控（governed=1）维度上「无规则」= `WHERE 1=0`，所以全权限必须逐维度写
    `["*"]`，不能靠「不写规则」蒙混过关。
    """
    with conn.cursor() as cur:
        cur.execute("SELECT id FROM sys_user WHERE name = %s ORDER BY id LIMIT 1", (name,))
        row = cur.fetchone()
        if row:
            user_id = int(row["id"])
        else:
            cur.execute("INSERT INTO sys_user (name, status) VALUES (%s, 1)", (name,))
            user_id = int(cur.lastrowid)

        cur.execute("SELECT id FROM sys_data_domain WHERE status = 1")
        domain_ids = [int(r["id"]) for r in cur.fetchall()]
        from app import system_sql

        ignore_sql = system_sql.insert_ignore_sql(
            getattr(conn, "driver", "mysql"),
            "sys_user_domain_perm",
            ["user_id", "domain_id", "source"],
            ["%s", "%s", "'manual'"],
        )
        for domain_id in domain_ids:
            cur.execute(ignore_sql, (user_id, domain_id))

    governed_keys = sorted(
        key for key, dim in load_dimensions(conn).items() if dim.governed
    )
    with conn.cursor() as cur:
        cur.execute("DELETE FROM sys_perm_rule WHERE user_id = %s AND domain_id IS NULL", (user_id,))
        for key in governed_keys:
            cur.execute(
                "INSERT INTO sys_perm_rule (user_id, domain_id, dimension_key, rule_values, source) "
                "VALUES (%s, NULL, %s, %s, 'manual')",
                (user_id, key, '["*"]'),
            )
    return user_id, domain_ids


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="创建管理员账号（用户名 + 口令）")
    parser.add_argument("--username", required=True, help="登录用户名")
    parser.add_argument("--role", default="system_admin", choices=ROLES)
    parser.add_argument("--name", default=None, help="显示名（缺省=用户名）")
    parser.add_argument("--phone", default=None, help="手机号（可选，用于关联业务用户）")
    parser.add_argument("--password", default=None, help="口令（会进 shell 历史，不推荐）")
    parser.add_argument("--password-env", default=None, help="从该环境变量读口令（推荐）")
    parser.add_argument(
        "--full-access", action="store_true",
        help="同时开通业务身份：所有数据域 + 已管控维度全量可见",
    )
    args = parser.parse_args(argv)

    password = _resolve_password(args)
    name = args.name or args.username

    conn = connect_sys()
    try:
        admin_id = upsert_admin(conn, username=args.username, password=password, role=args.role, name=name, phone=args.phone)
        print(f"管理员已就绪：id={admin_id} username={args.username} role={args.role}")
        if args.full_access:
            user_id, domains = ensure_full_access_user(conn, name=name)
            with conn.cursor() as cur:
                cur.execute("UPDATE sys_admin_user SET user_id = %s WHERE id = %s", (user_id, admin_id))
            print(f"业务身份已绑定：user_id={user_id}，可访问数据域 {domains or '（暂无）'}")
        conn.commit()
        print("口令未打印、未落库明文；如需更换请重新执行本脚本。")
        return 0
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
