"""组织树查询：任意深度节点的闭包展开与展示。"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

# 与规则引擎保持一致：单维度可见值上限，避免异常大的闭包生成超长 IN 列表。
MAX_TREE_EXPANSION = 2000


class TreeExpansionTooLarge(Exception):
    """节点闭包展开超过上限（调用方按 fail-closed 处理）。"""


def _placeholders(values: list[str]) -> str:
    return ", ".join(["%s"] * len(values))


def descendant_ids(
    conn,
    node_ids: list[str] | tuple[str, ...],
    *,
    include_self: bool = True,
) -> list[str]:
    """返回 node_ids 及其全部下级的 org_id（去重、排序、带上限）。

    闭包表缺失某节点时仍保留该节点自身（避免管理员刚加节点还没重建闭包时
    完全查不到数据）；超过 MAX_TREE_EXPANSION 抛 TreeExpansionTooLarge，
    调用方必须按拒绝处理，不能静默放开。
    """
    raw = [str(node_id).strip() for node_id in node_ids if str(node_id or "").strip()]
    if not raw:
        return []
    exact = {item[len("exact:"):] for item in raw if item.startswith("exact:")}
    wanted = sorted({item for item in raw if not item.startswith("exact:")})
    found: set[str] = set(exact)
    if include_self:
        found.update(wanted)
    if wanted:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT DISTINCT descendant_id FROM sys_org_closure"
                f" WHERE ancestor_id IN ({_placeholders(wanted)})",
                wanted,
            )
            for row in cur.fetchall() or []:
                value = row.get("descendant_id") if isinstance(row, dict) else row[0]
                if value:
                    found.add(str(value))
    result = sorted(found)
    if len(result) > MAX_TREE_EXPANSION:
        logger.warning(
            "组织树展开超过上限：nodes=%s expanded=%s limit=%s",
            len(wanted), len(result), MAX_TREE_EXPANSION,
        )
        raise TreeExpansionTooLarge(
            f"组织节点范围过大（展开 {len(result)} 个节点，上限 {MAX_TREE_EXPANSION}）"
        )
    return result


def node_info(conn, node_id: str) -> dict | None:
    """单个组织节点信息；不存在返回 None。"""
    text = str(node_id or "").strip()
    if not text:
        return None
    with conn.cursor() as cur:
        cur.execute(
            "SELECT org_id, name, node_type, parent_id, hierarchy_path, level, status"
            " FROM sys_org_node WHERE org_id = %s",
            (text,),
        )
        row = cur.fetchone()
    return dict(row) if row else None


def node_labels(conn, node_ids: list[str] | tuple[str, ...]) -> dict[str, str]:
    """节点 id → 展示名（name + 层级），供审批/用户详情/权限页使用。"""
    wanted = sorted({str(item).strip() for item in node_ids if str(item or "").strip()})
    if not wanted:
        return {}
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT org_id, name, level FROM sys_org_node"
            f" WHERE org_id IN ({_placeholders(wanted)})",
            wanted,
        )
        rows = cur.fetchall() or []
    result: dict[str, str] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or row.get("org_id") or "")
        level = row.get("level")
        result[str(row.get("org_id"))] = f"{name}（L{level}）" if level else name
    return result


def rebuild_closure(conn) -> int:
    """按 parent_id 重建组织树闭包，返回写入行数。

    幂等：先清空再按父子关系递归展开。发现环时抛 ValueError，不写入半套数据。
    """
    with conn.cursor() as cur:
        cur.execute("SELECT org_id, parent_id FROM sys_org_node WHERE status = 1")
        rows = cur.fetchall() or []
    parents: dict[str, str | None] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        org_id = str(row.get("org_id") or "")
        if org_id:
            parent = row.get("parent_id")
            parents[org_id] = str(parent) if parent else None

    children: dict[str, list[str]] = {}
    for org_id, parent in parents.items():
        if parent and parent in parents:
            children.setdefault(parent, []).append(org_id)

    # 检测环：从每个节点向上走，最多 len(parents) 步
    for start in parents:
        seen = {start}
        cursor = parents.get(start)
        steps = 0
        while cursor:
            if cursor in seen:
                raise ValueError(f"组织树存在环：{start}")
            seen.add(cursor)
            cursor = parents.get(cursor)
            steps += 1
            if steps > len(parents):
                raise ValueError(f"组织树层级异常：{start}")

    pairs: list[tuple[str, str, int]] = []

    def walk(node: str, ancestor: str, depth: int) -> None:
        pairs.append((ancestor, node, depth))
        for child in children.get(node, []):
            walk(child, ancestor, depth + 1)

    for org_id in parents:
        walk(org_id, org_id, 0)

    with conn.cursor() as cur:
        cur.execute("DELETE FROM sys_org_closure")
        for pair in pairs:
            cur.execute(
                "INSERT INTO sys_org_closure (ancestor_id, descendant_id, depth)"
                " VALUES (%s, %s, %s)",
                pair,
            )
    return len(pairs)
