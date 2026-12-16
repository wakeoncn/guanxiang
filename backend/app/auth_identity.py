"""管理员账号与业务用户绑定解析（登录/问数端共用）。"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def find_admin_by_username(conn, username: str) -> dict | None:
    """按登录名取管理员账号（含口令哈希，调用方不得回显）。"""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, user_id, phone, name, role_type, password_hash, status"
            " FROM sys_admin_user WHERE username = %s",
            (username,),
        )
        return cur.fetchone()


def resolve_business_user_id(conn, admin_row: dict) -> int | None:
    """账号 → 业务用户 id。

    优先用管理员账号显式绑定的 user_id；没有绑定时才退回手机号匹配
    （启用中的 sys_user，且必须唯一）。
    """
    user_id = admin_row.get("user_id")
    if user_id:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id FROM sys_user WHERE id = %s AND status = 1",
                (int(user_id),),
            )
            row = cur.fetchone()
        return int(row["id"]) if row else None
    phone = str(admin_row.get("phone") or "").strip()
    if not phone:
        return None
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM sys_user WHERE phone = %s AND status = 1 LIMIT 2",
            (phone,),
        )
        rows = cur.fetchall() or []
    return int(rows[0]["id"]) if len(rows) == 1 else None
