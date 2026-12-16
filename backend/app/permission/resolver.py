"""时变权限解析器：组织树节点 / 本人 / 全量三种身份。

数据范围最终落到「业务对象」：组织节点 × 分类 → 可见对象，
归属按年月变动，权限键 = (year, month, entity_name)。

身份不再有固定层级列：
  - ``all``  → 无约束；
  - ``node`` → 该节点及其全部下级（或仅本节点）下的业务对象；
  - ``self`` → 负责人姓名 + 手机号匹配的业务对象。

G1 起查询链路使用通用维度值规则引擎（app.permission.rules）；本模块保留
``build_scope_filter`` / ``resolve_visible_entities`` 作为物化/预览的参考实现。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import config
from app.permission import tree

logger = logging.getLogger(__name__)

SCOPE_ALL = "all"
SCOPE_NODE = "node"
SCOPE_SELF = "self"


@dataclass(frozen=True)
class ScopeRole:
    """一条有效身份。

    ``node_ids`` 是节点身份已展开后的可见节点集合（含自身/全部下级）；
    ``all`` / ``self`` 不使用该字段。
    """

    scope_type: str
    node_ids: tuple[str, ...] = ()
    node_id: str = ""
    include_descendants: bool = True


def build_scope_filter(
    roles: list[ScopeRole], user_name: str, user_phone: str
) -> tuple[str | None, list]:
    """生成业务范围表的 WHERE 片段（不含 year/month）。

    返回 (condition_sql, params)：
    - 全量身份 → (None, [])：无对象约束；
    - 无任何有效身份 → ("1 = 0", [])：最小权限；
    - 否则 → 各身份条件 OR 并集。
    """
    parts: list[str] = []
    params: list = []

    from app.datasource import dialect

    org_col = dialect.quote_identifier(config.PERMISSION_ORG_NODE_COLUMN)
    owner_name_col = dialect.quote_identifier(config.PERMISSION_OWNER_NAME_COLUMN)
    owner_phone_col = dialect.quote_identifier(config.PERMISSION_OWNER_PHONE_COLUMN)

    for role in roles:
        if role.scope_type == SCOPE_ALL:
            return None, []
        if role.scope_type == SCOPE_SELF:
            if user_name and user_phone:
                parts.append(f"({owner_name_col} = %s AND {owner_phone_col} = %s)")
                params.extend([user_name, user_phone])
            else:
                logger.warning("本人身份缺少姓名或手机号，跳过")
            continue
        if role.scope_type == SCOPE_NODE:
            if not role.node_ids:
                logger.warning("组织节点身份没有可见节点，跳过：%s", role.node_id)
                continue
            placeholders = ", ".join(["%s"] * len(role.node_ids))
            parts.append(f"({org_col} IN ({placeholders}))")
            params.extend(role.node_ids)
            continue
        logger.warning("未知身份类型，忽略：%s", role.scope_type)

    if not parts:
        return "1 = 0", []
    return " OR ".join(parts), params


def build_period_filter(year_months: list[tuple[int, int]]) -> tuple[str, list]:
    """[(year, month), ...] → 期间条件（按驱动处理多列 IN）。"""
    from app.datasource import dialect

    return dialect.period_filter(year_months)


def load_user_identity(conn, user_id: int) -> tuple[str, str]:
    """sys_user 取人员身份键（姓名 + 手机号）。"""
    sql = "SELECT name, phone FROM sys_user WHERE id = %s AND status = 1"
    with conn.cursor() as cur:
        cur.execute(sql, (user_id,))
        row = cur.fetchone()
    if row is None:
        raise ValueError(f"用户不存在或已停用：user_id={user_id}")
    if not row["phone"]:
        raise ValueError(f"用户手机号缺失，无法解析本人范围：user_id={user_id}")
    return row["name"], row["phone"]


def load_user_roles(conn, user_id: int) -> list[ScopeRole]:
    """sys_user_org_role 取有效身份列表，并展开组织节点。"""
    sql = (
        "SELECT scope_type, node_id, include_descendants FROM sys_user_org_role"
        " WHERE user_id = %s AND status = 1 ORDER BY id"
    )
    with conn.cursor() as cur:
        cur.execute(sql, (user_id,))
        rows = cur.fetchall() or []

    roles: list[ScopeRole] = []
    for row in rows:
        scope = str(row.get("scope_type") or "").strip().lower()
        node_id = str(row.get("node_id") or "").strip()
        include = int(row.get("include_descendants") or 0) == 1
        if scope == SCOPE_NODE:
            try:
                node_ids = (
                    tree.descendant_ids(conn, [node_id])
                    if include else ([node_id] if node_id else [])
                )
            except tree.TreeExpansionTooLarge:
                logger.warning("组织节点展开过大，按空范围处理：user_id=%s node=%s", user_id, node_id)
                node_ids = []
            roles.append(
                ScopeRole(
                    scope_type=SCOPE_NODE,
                    node_ids=tuple(node_ids),
                    node_id=node_id,
                    include_descendants=include,
                )
            )
        elif scope in (SCOPE_ALL, SCOPE_SELF):
            roles.append(ScopeRole(scope_type=scope))
        else:
            logger.warning("未知身份类型，忽略：user_id=%s scope=%r", user_id, scope)
    return roles


def require_active_user(conn, user_id: int) -> dict:
    """账号必须存在且启用；否则抛 ValueError（调用方转 403 中文提示）。"""
    sql = "SELECT id, name, phone FROM sys_user WHERE id = %s AND status = 1"
    with conn.cursor() as cur:
        cur.execute(sql, (user_id,))
        row = cur.fetchone()
    if row is None:
        raise ValueError(f"用户不存在或已停用：user_id={user_id}")
    return row


def resolve_visible_entities(
    conn,
    roles: list[ScopeRole],
    user_name: str,
    user_phone: str,
    year_months: list[tuple[int, int]],
) -> list[dict]:
    """物化方式：查询可见 (year, month, entity_name) 集合。"""
    cond, params = build_scope_filter(roles, user_name, user_phone)
    period_cond, period_params = build_period_filter(year_months)
    where = " AND ".join(c for c in (cond, period_cond) if c)
    table = config.PERMISSION_SCOPE_TABLE
    entity_col = config.PERMISSION_SCOPE_COLUMN
    sql = f"""
    SELECT DISTINCT year, month, {entity_col} AS entity_name
      FROM {table}
     WHERE {where}
    """
    with conn.cursor() as cur:
        cur.execute(sql, params + period_params)
        return cur.fetchall()
