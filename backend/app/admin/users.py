"""业务用户检索 / 详情 / 停用 / 组织树（管理端「用户与组织」页）。

隐私默认：手机号是 PII，接口只回**打码值**（138****0000）——
管理端识别用户靠姓名/职位/账号即可，原始号码不出接口、不进日志。
详情页比列表更容易顺手把原始号码带出去，所以 `_user_row` 是唯一的出口。
"""

from __future__ import annotations

import logging

from app.apikey import key_state
from app.domain.service import load_user_domains
from app.permission import tree
from app.permission.identity_rules import SCOPE_LABELS
from app.permission.injector import load_category_perms

logger = logging.getLogger(__name__)

MAX_PAGE_SIZE = 200
DEFAULT_PAGE_SIZE = 20

# 组织树默认上限与「是否含人员」默认值
ORG_TREE_LIMIT = 2000
ORG_TYPE_DEPT = 1
ORG_TYPE_POST = 2
ORG_TYPE_PERSON = 3

_PHONE_HEAD = 3
_PHONE_TAIL = 4


class UserNotFoundError(Exception):
    """用户不存在。"""


class InvalidUserStatusError(Exception):
    """非法状态值（只允许 0 停用 / 1 启用）。"""


def mask_phone(phone) -> str | None:
    """手机号打码：保留前 3 后 4；过短则整体打码（不泄漏长度分布以外信息）。"""
    text = str(phone or "").strip()
    if not text:
        return None
    if len(text) <= _PHONE_HEAD + _PHONE_TAIL:
        return "*" * len(text)
    return f"{text[:_PHONE_HEAD]}{'*' * (len(text) - _PHONE_HEAD - _PHONE_TAIL)}{text[-_PHONE_TAIL:]}"


def _like_pattern(keyword: str) -> str:
    """LIKE 通配符转义：关键字里的 % 和 _ 是字面量，不是通配符。"""
    escaped = (
        keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    )
    return f"%{escaped}%"


def _user_row(row: dict) -> dict:
    return {
        "id": row.get("id"),
        "name": row.get("name"),
        "username": row.get("username"),
        "position": row.get("position"),
        "org_id": row.get("org_id"),
        "phone_masked": mask_phone(row.get("phone")),
        "status": int(row.get("status") or 0),
    }


def search_users(
    conn,
    *,
    keyword: str | None = None,
    status: int | None = None,
    limit: int = DEFAULT_PAGE_SIZE,
    offset: int = 0,
) -> dict:
    """按姓名/账号/手机号模糊检索（结果分页，手机号打码）。"""
    size = max(1, min(int(limit or DEFAULT_PAGE_SIZE), MAX_PAGE_SIZE))
    start = max(0, int(offset or 0))
    sql = (
        "SELECT id, name, phone, username, position, org_id, status FROM sys_user"
        " WHERE 1 = 1"
    )
    params: list = []
    text = (keyword or "").strip()
    if text:
        sql += (
            " AND (name LIKE %s ESCAPE '\\\\' OR username LIKE %s ESCAPE '\\\\'"
            " OR phone LIKE %s ESCAPE '\\\\')"
        )
        pattern = _like_pattern(text)
        params += [pattern, pattern, pattern]
    if status is not None:
        sql += " AND status = %s"
        params.append(int(status))
    sql += " ORDER BY id LIMIT %s OFFSET %s"
    params += [size, start]

    with conn.cursor() as cur:
        cur.execute(sql, params)
        rows = list(cur.fetchall() or [])

    return {
        "items": [_user_row(row) for row in rows],
        "limit": size,
        "offset": start,
        "keyword": text or None,
    }


def _fetchone(conn, sql: str, params):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()


def _fetchall(conn, sql: str, params=()):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return list(cur.fetchall() or [])


def _org_node(conn, org_id: str | None) -> dict | None:
    if not org_id:
        return None
    row = _fetchone(
        conn,
        "SELECT org_id, name, node_type, parent_id, hierarchy_path, level, status"
        " FROM sys_org_node WHERE org_id = %s",
        (org_id,),
    )
    if not row:
        return None
    return {
        "org_id": row.get("org_id"),
        "name": row.get("name"),
        "node_type": row.get("node_type"),
        "parent_id": row.get("parent_id"),
        "hierarchy_path": row.get("hierarchy_path"),
        "level": row.get("level"),
    }


def _identity_rows(conn, user_id: int) -> list[dict]:
    """身份行 + 节点展示名（与审批页共用 SCOPE_LABELS，不各译一套）。"""
    rows = _fetchall(
        conn,
        "SELECT scope_type, node_id, include_descendants, role_label, source, status"
        " FROM sys_user_org_role WHERE user_id = %s AND status = 1 ORDER BY id",
        (user_id,),
    )
    node_labels = tree.node_labels(
        conn, [str(row.get("node_id") or "") for row in rows]
    )
    items = []
    for row in rows:
        scope = str(row.get("scope_type") or "")
        node_id = str(row.get("node_id") or "")
        items.append(
            {
                "scope_type": scope,
                "scope_label": SCOPE_LABELS.get(scope, scope or "未知"),
                "node_id": node_id or None,
                "node_name": node_labels.get(node_id),
                "include_descendants": int(row.get("include_descendants") or 0) == 1,
                "role_label": row.get("role_label"),
                "source": row.get("source"),
            }
        )
    return items


def _active_api_keys(conn, user_id: int) -> list[dict]:
    """该用户**生效中**的 Key（停用前要让人看到会连带失效什么）。"""
    rows = _fetchall(
        conn,
        "SELECT id, key_prefix, name, status, expires_at FROM sys_api_key"
        " WHERE user_id = %s AND status = 1 ORDER BY id",
        (user_id,),
    )
    keys = []
    for row in rows:
        if key_state(row.get("status"), row.get("expires_at")) != "active":
            continue
        keys.append(
            {
                "id": row.get("id"),
                "key_prefix": row.get("key_prefix"),
                "name": row.get("name"),
                "expires_at": row.get("expires_at"),
            }
        )
    return keys


def user_detail(conn, user_id: int) -> dict:
    """用户档案 + 权限快照（身份 / 数据域 / 分类 / 生效 Key）。

    权限快照是「他凭什么能看到数据」的汇总视图；逐维度的规则值仍归权限规则页，
    这里不重复一份，免得两处显示不一致。
    """
    row = _fetchone(
        conn,
        "SELECT id, name, phone, username, position, org_id, status, created_at, updated_at"
        " FROM sys_user WHERE id = %s",
        (user_id,),
    )
    if not row:
        raise UserNotFoundError(f"用户不存在：{user_id}")
    detail = _user_row(row)
    detail.update(
        {
            "created_at": row.get("created_at"),
            "updated_at": row.get("updated_at"),
            "org_node": _org_node(conn, row.get("org_id")),
            "identity": _identity_rows(conn, user_id),
            "domains": load_user_domains(conn, user_id),
            "category_perms": load_category_perms(conn, user_id),
            "active_api_keys": _active_api_keys(conn, user_id),
        }
    )
    return detail


def set_user_status(conn, user_id: int, status: int) -> dict:
    """启用（1）/ 停用（0）业务用户。

    停用是真停用：取数链路（API Key 解析、SSO 登录）一律要求 `sys_user.status = 1`，
    所以这一列是开关而不是标记。停用不改动权限数据 —— 恢复时原样生效，
    避免「停用一下权限就没了」这种不可逆的意外。
    """
    if int(status) not in (0, 1):
        raise InvalidUserStatusError(f"非法状态：{status}（只允许 0 停用 / 1 启用）")
    row = _fetchone(conn, "SELECT id FROM sys_user WHERE id = %s", (user_id,))
    if not row:
        raise UserNotFoundError(f"用户不存在：{user_id}")
    with conn.cursor() as cur:
        cur.execute("UPDATE sys_user SET status = %s WHERE id = %s", (int(status), user_id))
    conn.commit()
    logger.info("业务用户状态变更：user_id=%s status=%s", user_id, status)
    return {"id": user_id, "status": int(status)}


def org_tree(
    conn,
    *,
    include_people: bool = False,
    limit: int = ORG_TREE_LIMIT,
) -> dict:
    """组织树（只读，按 parent_id 嵌套）。

    默认**不返回人员节点**：人员数量是部门的上百倍，一次拉全公司人名既是
    性能问题也是隐私问题；要按人看就显式 `include_people=1`。
    父节点被过滤掉（或本来就缺）的子节点提升为根，而不是让它消失 ——
    组织树里少一个节点，管理员会以为这个组织不存在。
    """
    size = max(1, min(int(limit or ORG_TREE_LIMIT), ORG_TREE_LIMIT))
    sql = (
        "SELECT org_id, name, node_type, parent_id, hierarchy_path, level, status"
        " FROM sys_org_node WHERE status = 1"
    )
    if not include_people:
        sql += f" AND node_type IN ({ORG_TYPE_DEPT}, {ORG_TYPE_POST})"
    sql += " ORDER BY level, org_id LIMIT %s"
    rows = _fetchall(conn, sql, (size,))

    nodes: dict[str, dict] = {}
    for row in rows:
        org_id = row.get("org_id")
        if not org_id:
            continue
        nodes[org_id] = {
            "org_id": org_id,
            "name": row.get("name"),
            "node_type": row.get("node_type"),
            "hierarchy_path": row.get("hierarchy_path"),
            "level": row.get("level"),
            "children": [],
        }

    items: list[dict] = []
    for row in rows:
        org_id = row.get("org_id")
        node = nodes.get(org_id)
        if node is None:
            continue
        parent = nodes.get(row.get("parent_id")) if row.get("parent_id") else None
        if parent is None or parent is node:
            items.append(node)
        else:
            parent["children"].append(node)

    return {
        "items": items,
        "total": len(rows),
        "truncated": len(rows) >= size,
        "people_included": bool(include_people),
    }
