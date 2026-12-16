"""管理员账号管理（管理端「管理员账号」页，仅系统管理员）。

管理员账号独立于业务用户：`sys_admin_user` 只做后台身份，登录方式是
**用户名 + 口令**（口令只存 PBKDF2 哈希），所以这一页实际上在改
「谁能进后台、以什么角色进」。

两条硬约束，都写在服务端：
  1. **手机号只出打码值**（复用 app.admin.users.mask_phone）——它是 PII，也是
     登录凭据的一半。要换号码就重新录入，不提供「查看原号」的出口。
  2. **不许把最后一个在用系统管理员停用或降级**。账号管理只有系统管理员能做，
     一旦最后一个失去权限，谁都进不来，只能去改库——这是唯一一处会把平台
     锁死的手滑，值得一条专门的规则。

账号不做物理删除：只停用（status=0）。删掉一个管理员，他在审计里的历史
操作就失去了姓名，审计要能回答「是谁干的」。
"""

from __future__ import annotations

import logging
import re

from pymysql.err import IntegrityError

from app.admin.nav import role_name
from app.admin.users import mask_phone
from app.authz import ACCOUNT_ROLES, ROLE_SYSTEM_ADMIN
from app.password import hash_password

logger = logging.getLogger(__name__)

MAX_NAME_LEN = 100
MAX_SCOPE_LEN = 500
MAX_LIST = 500

# 手机号（可选字段，仅用于关联业务用户）：只做宽松校验
_PHONE_RE = re.compile(r"^\d{6,20}$")

# 登录名：字母数字开头，允许 . _ -，3–64 位（与列宽一致）
_USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,63}$")


class AdminAccountNotFoundError(Exception):
    """管理员账号不存在。"""


class InvalidAdminRoleError(Exception):
    """非法管理员角色。"""


class InvalidAdminPhoneError(Exception):
    """非法手机号。"""


class DuplicateAdminPhoneError(Exception):
    """手机号已被占用（唯一键）。"""


class InvalidAdminUsernameError(Exception):
    """非法登录名。"""


class DuplicateAdminUsernameError(Exception):
    """登录名已被占用（唯一键）。"""


class LastSystemAdminError(Exception):
    """最后一个在用系统管理员：停用或降级会让平台无人可管。"""


def normalize_phone(phone: str) -> str:
    """去掉空格与连字符后校验；返回规范化号码。"""
    text = re.sub(r"[\s-]", "", str(phone or ""))
    if not _PHONE_RE.match(text):
        raise InvalidAdminPhoneError("手机号应为 6–20 位数字")
    return text


def normalize_username(username: str) -> str:
    """登录名：3–64 位，字母数字开头，允许 . _ -。"""
    text = str(username or "").strip()
    if not _USERNAME_RE.match(text):
        raise InvalidAdminUsernameError(
            "登录名应为 3–64 位字母、数字、点、下划线或连字符，且以字母或数字开头"
        )
    return text


def _login_pair(username: str | None, password: str | None) -> tuple[str | None, str | None]:
    """用户名与口令必须同时给或同时不给。

    只给一个是**错误**而不是「先建号后补口令」：那样建出来的账号能出现在列表里，
    却怎么都登不进去，现场只会得到「账号明明在，就是密码不对」这种假象。
    """
    has_user = bool(str(username or "").strip())
    has_pass = bool(password)
    if has_user != has_pass:
        raise ValueError("登录名与口令必须同时提供（只给其中一个会建出一个登不进的账号）")
    if not has_user:
        return None, None
    return normalize_username(username), hash_password(password)


def _clean_name(name: str) -> str:
    text = str(name or "").strip()
    if not text:
        raise ValueError("姓名必填")
    if len(text) > MAX_NAME_LEN:
        raise ValueError(f"姓名过长（最多 {MAX_NAME_LEN} 字）")
    return text


def _clean_scope(scope: str | None) -> str | None:
    text = str(scope or "").strip()
    if not text:
        return None
    if len(text) > MAX_SCOPE_LEN:
        raise ValueError(f"权限范围过长（最多 {MAX_SCOPE_LEN} 字）")
    return text


def _clean_role(role_type: str) -> str:
    text = str(role_type or "").strip()
    if text not in ACCOUNT_ROLES:
        raise InvalidAdminRoleError(f"非法管理员角色：{role_type}")
    return text


def _account_row(row: dict) -> dict:
    role = row.get("role_type")
    return {
        "id": row.get("id"),
        "name": row.get("name"),
        "username": row.get("username"),
        # 能不能登录：老账号（只有手机号）没有口令，等于登不进来
        "can_login": bool(row.get("can_login") or row.get("password_hash")),
        # 打码出口只有一个：原号不出接口、不进日志
        "phone_masked": mask_phone(row.get("phone")),
        "role_type": role,
        # 角色中文名由服务端给（与导航同一份 ROLE_NAMES），前端不另译一套
        "role_name": role_name(role),
        "scope": row.get("scope"),
        "status": int(row.get("status") or 0),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def list_accounts(conn, *, limit: int = MAX_LIST) -> dict:
    """全部管理员账号（含已停用：停用之后还要能把他找回来）。"""
    size = max(1, min(int(limit or MAX_LIST), MAX_LIST))
    sql = (
        "SELECT id, phone, username, name, role_type, scope, status, created_at, updated_at,"
        " (password_hash IS NOT NULL) AS can_login"
        " FROM sys_admin_user ORDER BY id LIMIT %s"
    )
    with conn.cursor() as cur:
        cur.execute(sql, (size,))
        rows = list(cur.fetchall() or [])
    return {
        "items": [_account_row(row) for row in rows],
        "total": len(rows),
        "limit": size,
    }


def get_account(conn, admin_id: int) -> dict:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, phone, username, name, role_type, scope, status"
            " FROM sys_admin_user WHERE id = %s",
            (admin_id,),
        )
        row = cur.fetchone()
    if not row:
        raise AdminAccountNotFoundError(f"管理员账号不存在：{admin_id}")
    return dict(row)


def count_active_system_admins(conn, *, exclude_id: int | None = None) -> int:
    """在用（status=1）的系统管理员数量，可排除某个 id。"""
    sql = "SELECT COUNT(*) AS n FROM sys_admin_user WHERE role_type = %s AND status = 1"
    params: list = [ROLE_SYSTEM_ADMIN]
    if exclude_id is not None:
        sql += " AND id <> %s"
        params.append(exclude_id)
    with conn.cursor() as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
    return int((row or {}).get("n") or 0)


def guard_last_system_admin(
    conn,
    admin_id: int,
    *,
    role_type: str | None = None,
    status: int | None = None,
) -> None:
    """改角色 / 改状态前拦一道：不许把最后一个在用系统管理员弄没。

    判断依据是「改完之后」的样子：本来就不是在用系统管理员，或改完仍然是在用
    系统管理员，都放行；否则数一数除他之外还有没有在用的系统管理员。
    """
    current = get_account(conn, admin_id)
    if current.get("role_type") != ROLE_SYSTEM_ADMIN or int(current.get("status") or 0) != 1:
        return
    # 未提供的字段按「保持原样」算，所以这里取的是改完之后的角色与状态
    role_after = current.get("role_type") if role_type is None else role_type
    status_after = int(current.get("status") or 0) if status is None else (1 if int(status) else 0)
    if role_after == ROLE_SYSTEM_ADMIN and status_after == 1:
        return
    if count_active_system_admins(conn, exclude_id=admin_id) == 0:
        raise LastSystemAdminError(
            "这是最后一个在用系统管理员：停用或降级后没有人能再管理平台，已拒绝"
        )


def create_account(
    conn,
    *,
    name: str,
    role_type: str,
    phone: str | None = None,
    scope: str | None = None,
    username: str | None = None,
    password: str | None = None,
) -> dict:
    """新建管理员账号。登录名与手机号都是唯一键，重复即拒（不静默改绑）。

    不给 username/password 也能建号（用于先占位、后补口令），但这样的账号
    `can_login=False`——接口把这件事明说出来，前端就不能假装它能用。
    """
    clean_phone = normalize_phone(phone) if str(phone or "").strip() else None
    clean_username, password_hash = _login_pair(username, password)
    clean_name = _clean_name(name)
    clean_role = _clean_role(role_type)
    clean_scope = _clean_scope(scope)
    sql = (
        "INSERT INTO sys_admin_user (phone, username, password_hash, name, role_type, scope, status)"
        " VALUES (%s, %s, %s, %s, %s, %s, 1)"
    )
    try:
        with conn.cursor() as cur:
            cur.execute(
                sql,
                (clean_phone, clean_username, password_hash, clean_name, clean_role, clean_scope),
            )
            new_id = cur.lastrowid
        conn.commit()
    except IntegrityError as e:
        # 1062 唯一冲突：登录名/号码本身不进日志
        if "uk_username" in str(e):
            logger.warning("管理员登录名冲突（1062）：role=%s", clean_role)
            raise DuplicateAdminUsernameError("该登录名已被占用") from e
        logger.warning("管理员手机号冲突（1062）：role=%s", clean_role)
        raise DuplicateAdminPhoneError("该手机号已绑定其他管理员账号") from e
    logger.info("新建管理员账号：admin_id=%s role=%s 可登录=%s", new_id, clean_role, bool(password_hash))
    return {
        "id": new_id,
        "name": clean_name,
        "role_type": clean_role,
        "username": clean_username,
        "can_login": bool(password_hash),
    }


def update_account(
    conn,
    admin_id: int,
    *,
    name: str | None = None,
    role_type: str | None = None,
    scope: str | None = None,
    phone: str | None = None,
    username: str | None = None,
    password: str | None = None,
) -> dict:
    """改姓名 / 角色 / 权限范围 / 手机号 / 登录名 / 口令（未提供的字段不动）。

    角色变化会立即改变他能做什么，所以先过「最后一个系统管理员」这道闸。
    `password` 就是「重置口令」：管理端不提供查看原口令的出口，只有覆盖。
    """
    clean_role = _clean_role(role_type) if role_type is not None else None
    guard_last_system_admin(conn, admin_id, role_type=clean_role)

    sets: list[str] = []
    params: list = []
    if name is not None:
        sets.append("name = %s")
        params.append(_clean_name(name))
    if clean_role is not None:
        sets.append("role_type = %s")
        params.append(clean_role)
    if scope is not None:
        sets.append("scope = %s")
        params.append(_clean_scope(scope))
    if phone is not None:
        sets.append("phone = %s")
        params.append(normalize_phone(phone))
    if username is not None:
        sets.append("username = %s")
        params.append(normalize_username(username))
    if password is not None:
        if not password:
            raise ValueError("口令不能为空；要停用账号请改状态")
        # 有口令但没有登录名 = 依然登不进来，这种「改了个寂寞」要当场拦下
        if username is None and not get_account(conn, admin_id).get("username"):
            raise ValueError("该账号还没有登录名：请同时提供登录名，否则口令设了也用不上")
        sets.append("password_hash = %s")
        params.append(hash_password(password))
    if not sets:
        return {"id": admin_id, "changed": 0}

    sql = f"UPDATE sys_admin_user SET {', '.join(sets)} WHERE id = %s"
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params + [admin_id])
        conn.commit()
    except IntegrityError as e:
        if "uk_username" in str(e):
            logger.warning("管理员登录名冲突（1062）：admin_id=%s", admin_id)
            raise DuplicateAdminUsernameError("该登录名已被占用") from e
        logger.warning("管理员手机号冲突（1062）：admin_id=%s", admin_id)
        raise DuplicateAdminPhoneError("该手机号已绑定其他管理员账号") from e
    logger.info("管理员账号变更：admin_id=%s fields=%s", admin_id, len(sets))
    return {"id": admin_id, "changed": len(sets)}


def set_account_status(conn, admin_id: int, status: int) -> dict:
    """启用（1）/ 停用（0）管理员账号。

    停用是真停用：`app.authz.load_admin_role` 要求 status=1，停用后该账号立刻
    进不了后台。停用不改动任何权限数据。
    """
    value = int(status)
    if value not in (0, 1):
        raise ValueError(f"非法状态：{status}（只允许 0 停用 / 1 启用）")
    guard_last_system_admin(conn, admin_id, status=value)
    with conn.cursor() as cur:
        cur.execute("UPDATE sys_admin_user SET status = %s WHERE id = %s", (value, admin_id))
    conn.commit()
    logger.info("管理员账号状态变更：admin_id=%s status=%s", admin_id, value)
    return {"id": admin_id, "status": value}
