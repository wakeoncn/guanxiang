"""权限申请/审批服务（P5，纯逻辑 + 系统库 IO）。

申请 → 单级审批 → 生效：
  申请   —— 写 sys_apply（status=pending），apply_type 区分「身份 / 分类 / 数据域」。
  审批   —— 业务管理员通过/驳回；通过后写生效权限：
            identity → sys_user_org_role（source='apply'）+ 维度值规则同步
            category → sys_user_category_perm
            domain   → sys_user_domain_perm（第一级权限）
            并写 sys_approval、更新 sys_apply 状态。

身份申请按**组织节点**（node_id）而非角色名称：申请目标即 sys_org_node.org_id；
全量/本人身份为既有身份，不走申请审批。
产品通用化：本模块不含任何角色名称常量，节点语义见 app.permission.tree。

**身份审批必须同时写维度值规则**（G1 之后的硬要求）：行级权限已由
sys_perm_rule 驱动，sys_user_org_role 只剩留痕与快照用途。若只写旧表，
审批人以为授权成功，被批准的人却什么也看不到 —— 静默空操作比报错更危险。
映射住在 app.permission.identity_rules（与一次性迁移脚本同源），避免
「迁移出来的规则」与「审批出来的规则」漂移。
"""

from __future__ import annotations

import json
import logging
import secrets
from datetime import datetime

from app.domain.service import load_user_domains
from app.permission import tree
from app.permission.identity_rules import (
    IDENTITY_DIMENSION_KEYS,
    SCOPE_LABELS,
    merge_identity_rules,
    plan_user_rules,
)
from app.permission.injector import load_category_perms
from app.permission.resolver import load_user_roles
from app.permission.rules import ALL_VALUES, load_dimensions, parse_rule_values

logger = logging.getLogger(__name__)

APPLY_IDENTITY = "identity"
APPLY_CATEGORY = "category"
APPLY_DOMAIN = "domain"
APPLY_TYPES = frozenset({APPLY_IDENTITY, APPLY_CATEGORY, APPLY_DOMAIN})

STATUS_PENDING = "pending"
STATUS_APPROVED = "approved"
STATUS_REJECTED = "rejected"

ACTION_APPROVE = "approve"
ACTION_REJECT = "reject"

# 可申请的身份只有组织节点；全量/本人为既有身份，不走申请审批

# 审批人角色：业务管理员 + 系统管理员（全权）
APPROVER_ROLES = frozenset({"business_admin", "system_admin"})


class InvalidApplyError(Exception):
    """申请内容非法（类型/目标/组织范围）。"""


class ApplyNotFoundError(Exception):
    """按 apply_no 找不到申请单。"""


class AlreadyProcessedError(Exception):
    """申请已处理（非 pending），拒绝重复审批。"""


class NotBusinessAdminError(Exception):
    """审批人无审批权限。"""


def _gen_no(prefix: str, now: datetime) -> str:
    return f"{prefix}{now.strftime('%Y%m%d%H%M%S')}-{secrets.token_hex(3).upper()}"


def _validate_apply(conn, apply_type: str, target: str) -> str:
    """校验申请内容，返回规范化后的 target。

    - identity：目标为启用中的组织节点 org_id；
    - category：目标为分类值；
    - domain  ：目标为数据域 id（须存在且启用）。
    """
    if apply_type not in APPLY_TYPES:
        raise InvalidApplyError(f"非法申请类型：{apply_type}")
    target = (target or "").strip()
    if not target:
        raise InvalidApplyError("申请目标不能为空")
    if apply_type == APPLY_IDENTITY:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT org_id FROM sys_org_node WHERE org_id = %s AND status = 1",
                (target,),
            )
            if cur.fetchone() is None:
                raise InvalidApplyError("组织节点不存在或已停用")
        return target
    if apply_type == APPLY_DOMAIN:
        try:
            domain_id = int(target)
        except (TypeError, ValueError):
            raise InvalidApplyError("数据域 id 非法") from None
        if domain_id <= 0:
            raise InvalidApplyError("数据域 id 非法")
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id FROM sys_data_domain WHERE id = %s AND status = 1", (domain_id,)
            )
            if cur.fetchone() is None:
                raise InvalidApplyError("数据域不存在或已停用")
        return str(domain_id)
    return target


def apply_permission(
    conn,
    *,
    user_id: int,
    apply_type: str,
    target: str,
    reason: str | None = None,
    now: datetime | None = None,
) -> dict:
    """提交申请，返回 {apply_no, apply_id, status}。"""
    now = now or datetime.now()
    target = _validate_apply(conn, apply_type, target)
    apply_no = _gen_no("APL", now)
    sql = (
        "INSERT INTO sys_apply (apply_no, user_id, apply_type, target, reason, status)"
        " VALUES (%s, %s, %s, %s, %s, 'pending')"
    )
    with conn.cursor() as cur:
        cur.execute(sql, (apply_no, user_id, apply_type, target, reason))
        apply_id = cur.lastrowid
    conn.commit()
    return {"apply_no": apply_no, "apply_id": apply_id, "status": STATUS_PENDING}


def apply_permissions(
    conn,
    *,
    user_id: int,
    items: list[dict],
    reason: str | None = None,
    now: datetime | None = None,
) -> dict:
    """批量提交申请：一次申请可同时含身份/分类/数据域中的任意项。

    每项单独校验并生成独立 sys_apply 行（独立 apply_no，仍走单级审批），
    任一项非法即整体拒绝（不落库），返回所有成功项单号。
    """
    now = now or datetime.now()
    if not items:
        raise InvalidApplyError("申请项不能为空")
    normalized: list[tuple[str, str]] = []
    for it in items:
        apply_type = it.get("apply_type")
        target = it.get("target")
        norm_target = _validate_apply(conn, apply_type, target)
        normalized.append((apply_type, norm_target))

    sql = (
        "INSERT INTO sys_apply (apply_no, user_id, apply_type, target, reason, status)"
        " VALUES (%s, %s, %s, %s, %s, 'pending')"
    )
    apply_nos: list[str] = []
    with conn.cursor() as cur:
        for (apply_type, target) in normalized:
            apply_no = _gen_no("APL", now)
            cur.execute(sql, (apply_no, user_id, apply_type, target, reason))
            apply_nos.append(apply_no)
    conn.commit()
    return {"apply_nos": apply_nos, "count": len(apply_nos), "status": STATUS_PENDING}


def get_apply(conn, apply_no: str) -> dict:
    sql = "SELECT * FROM sys_apply WHERE apply_no = %s"
    with conn.cursor() as cur:
        cur.execute(sql, (apply_no,))
        row = cur.fetchone()
    if not row:
        raise ApplyNotFoundError(apply_no)
    return row


def list_applies(conn, *, user_id: int | None = None, status: str | None = None) -> list[dict]:
    """列出申请（审批人用 status=pending；用户用 user_id 过滤）。"""
    sql = "SELECT * FROM sys_apply WHERE 1 = 1"
    params: list = []
    if user_id is not None:
        sql += " AND user_id = %s"
        params.append(user_id)
    if status is not None:
        sql += " AND status = %s"
        params.append(status)
    sql += " ORDER BY id DESC"
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def load_user_permissions(conn, user_id: int) -> dict:
    """当前用户的权限快照：数据域 / 组织节点身份 / 分类。"""
    roles = load_user_roles(conn, user_id)
    labels = tree.node_labels(conn, [r.node_id for r in roles if r.node_id])
    return {
        "domains": load_user_domains(conn, user_id),
        "identities": [
            {
                "scope_type": r.scope_type,
                "scope_label": SCOPE_LABELS.get(r.scope_type, r.scope_type),
                "node_id": r.node_id or None,
                "node_name": labels.get(r.node_id),
                "node_ids": list(r.node_ids),
                "include_descendants": r.include_descendants,
            }
            for r in roles
        ],
        "category_perms": load_category_perms(conn, user_id),
    }


# --------------------------------------------------------------------------- #
# 审批收件箱（给人看的字段）
# --------------------------------------------------------------------------- #

APPLY_TYPE_NAMES = {
    APPLY_IDENTITY: "组织节点",
    APPLY_CATEGORY: "分类",
    APPLY_DOMAIN: "数据域授权",
}


def _load_user_names(conn, user_ids: set[int]) -> dict[int, str]:
    if not user_ids:
        return {}
    placeholders = ", ".join(["%s"] * len(user_ids))
    sql = f"SELECT id, name FROM sys_user WHERE id IN ({placeholders})"
    with conn.cursor() as cur:
        cur.execute(sql, tuple(sorted(user_ids)))
        return {int(r["id"]): r.get("name") for r in cur.fetchall()}


def _load_domain_names(conn, domain_ids: set[int]) -> dict[int, str]:
    if not domain_ids:
        return {}
    placeholders = ", ".join(["%s"] * len(domain_ids))
    sql = f"SELECT id, domain_name FROM sys_data_domain WHERE id IN ({placeholders})"
    with conn.cursor() as cur:
        cur.execute(sql, tuple(sorted(domain_ids)))
        return {int(r["id"]): r.get("domain_name") for r in cur.fetchall()}


def _as_int(value) -> int | None:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _target_name(
    apply: dict,
    domain_names: dict[int, str],
    node_names: dict[str, str],
) -> str:
    """申请目标的中文名（数据域名 / 组织节点名 / 分类原样）。"""
    target = apply.get("target")
    apply_type = apply.get("apply_type")
    if apply_type == APPLY_DOMAIN:
        number = _as_int(target)
        name = domain_names.get(number) if number is not None else None
        return name or f"已失效的数据域（#{target}）"
    if apply_type == APPLY_IDENTITY:
        return node_names.get(str(target)) or f"已失效的组织节点（{target}）"
    return str(target)


def enrich_applies(conn, rows: list[dict]) -> list[dict]:
    """补上审批人看得懂的名字：申请人是**谁**、申请的是**什么**。

    原始 sys_apply 行只有 user_id 与 target 数字。让前端自己去翻译会把同一份
    映射复制进界面，而且前端拿不到用户表与数据域表 —— 名字只能服务端给。
    """
    if not rows:
        return []
    user_ids = {_as_int(r.get("user_id")) for r in rows}
    domain_ids = {
        _as_int(r.get("target"))
        for r in rows
        if r.get("apply_type") == APPLY_DOMAIN
    }
    node_ids = {
        str(r.get("target"))
        for r in rows
        if r.get("apply_type") == APPLY_IDENTITY and r.get("target")
    }
    user_names = _load_user_names(conn, {i for i in user_ids if i is not None})
    domain_names = _load_domain_names(conn, {i for i in domain_ids if i is not None})
    node_names = tree.node_labels(conn, sorted(node_ids))

    items = []
    for row in rows:
        item = dict(row)
        user_id = _as_int(row.get("user_id"))
        item["user_name"] = user_names.get(user_id) if user_id is not None else None
        item["apply_type_name"] = APPLY_TYPE_NAMES.get(
            row.get("apply_type"), row.get("apply_type")
        )
        item["target_name"] = _target_name(row, domain_names, node_names)
        items.append(item)
    return items


def _require_approver(conn, approver_id: int) -> None:
    sql = "SELECT role_type, status FROM sys_admin_user WHERE id = %s"
    with conn.cursor() as cur:
        cur.execute(sql, (approver_id,))
        row = cur.fetchone()
    if not row or row["status"] != 1:
        raise NotBusinessAdminError("审批人不存在或已停用")
    if row["role_type"] not in APPROVER_ROLES:
        raise NotBusinessAdminError("审批人无审批权限")


def _grant_sql(apply: dict, driver: str = "mysql") -> tuple[str, tuple]:
    """按申请类型生成生效权限的 upsert SQL 与参数（幂等）。"""
    from app import system_sql

    if apply["apply_type"] == APPLY_IDENTITY:
        # 身份一律按组织节点生效；role_label 为自由标签（可空），不参与权限解析
        sql = system_sql.upsert_sql(
            driver,
            "sys_user_org_role",
            ["user_id", "scope_type", "node_id", "include_descendants",
             "role_label", "source", "status"],
            ["%s", "'node'", "%s", "1", "NULL", "'apply'", "1"],
            ["user_id", "scope_type", "node_id", "include_descendants"],
            updates={"status": "1", "source": "'apply'"},
        )
        return sql, (apply["user_id"], str(apply["target"]))
    if apply["apply_type"] == APPLY_DOMAIN:
        sql = system_sql.upsert_sql(
            driver,
            "sys_user_domain_perm",
            ["user_id", "domain_id", "source", "status"],
            ["%s", "%s", "'apply'", "1"],
            ["user_id", "domain_id"],
            updates={"status": "1", "source": "'apply'"},
        )
        return sql, (apply["user_id"], int(apply["target"]))
    sql = system_sql.upsert_sql(
        driver,
        "sys_user_category_perm",
        ["user_id", "category", "status"],
        ["%s", "%s", "1"],
        ["user_id", "category"],
        updates={"status": "1"},
    )
    return sql, (apply["user_id"], apply["target"])


def _load_identity_rows(conn, user_id: int) -> list[dict]:
    sql = (
        "SELECT user_id, scope_type, node_id, include_descendants"
        " FROM sys_user_org_role WHERE user_id = %s AND status = 1 ORDER BY id"
    )
    with conn.cursor() as cur:
        cur.execute(sql, (user_id,))
        return cur.fetchall()


def _load_user(conn, user_id: int) -> dict | None:
    with conn.cursor() as cur:
        cur.execute("SELECT id, name, phone FROM sys_user WHERE id = %s", (user_id,))
        return cur.fetchone()


def _load_global_rules(conn, user_id: int, keys: list[str]) -> dict[str, list[str]]:
    """该用户在这些维度上的**全域**规则值（域专属规则不参与审批重算）。"""
    placeholders = ", ".join(["%s"] * len(keys))
    sql = (
        "SELECT dimension_key, rule_values FROM sys_perm_rule"
        f" WHERE user_id = %s AND status = 1 AND domain_id IS NULL"
        f" AND dimension_key IN ({placeholders})"
    )
    with conn.cursor() as cur:
        cur.execute(sql, (user_id, *keys))
        rows = cur.fetchall()
    existing: dict[str, list[str]] = {}
    for row in rows:
        values, allow_all = parse_rule_values(row.get("rule_values"))
        existing[row["dimension_key"]] = [ALL_VALUES] if allow_all else list(values)
    return existing


def _sync_identity_rules(conn, *, user_id: int) -> dict:
    """把用户当前身份同步成维度值规则（在审批的同一事务内调用）。

    计划按用户**全部**身份行重算：身份维度之间是 AND，只按本次申请那一行算会
    把该用户其它维度的既有约束补成 ["*"]，而 ["*"] 在合并时吸收一切 → 越权。

    只处理**已注册且启用**的身份维度：引擎不认的维度写进去只会让人困惑；
    维度未注册（迁移未执行）时不写规则，也不让审批失败 —— 审批本身照常留痕。
    写入只放宽（并集），绝不删除管理员手工配的值。
    """
    dimensions = load_dimensions(conn)
    keys = [k for k in IDENTITY_DIMENSION_KEYS if k in dimensions]
    if not keys:
        logger.warning(
            "身份维度未注册，审批不写维度值规则（请先执行权限迁移）：user_id=%s", user_id
        )
        return {"user_id": user_id, "synced": 0, "reason": "no_registered_dimensions"}

    plan, warnings = plan_user_rules(_load_identity_rows(conn, user_id), _load_user(conn, user_id))
    for warning in warnings:
        logger.warning("身份规则同步：%s", warning)
    if plan is None:
        # 无有效身份 → 不写规则；governed 维度无规则即 1=0，等价旧引擎
        return {"user_id": user_id, "synced": 0, "reason": "no_effective_identity"}

    merged = merge_identity_rules(
        _load_global_rules(conn, user_id, keys),
        {k: v for k, v in plan.items() if k in keys},
    )
    placeholders = ", ".join(["%s"] * len(keys))
    with conn.cursor() as cur:
        # 先删后插：domain_id 为 NULL 时 MySQL 唯一键不生效（NULL 互不相等），
        # 靠 DELETE 保证重算幂等；删除范围限定在本函数要重写的维度。
        cur.execute(
            "DELETE FROM sys_perm_rule"
            f" WHERE user_id = %s AND domain_id IS NULL AND dimension_key IN ({placeholders})",
            (user_id, *keys),
        )
        cur.executemany(
            "INSERT INTO sys_perm_rule"
            " (user_id, domain_id, dimension_key, rule_values, source, status)"
            " VALUES (%s, %s, %s, %s, 'apply', 1)",
            [
                (user_id, None, key, json.dumps(merged[key], ensure_ascii=False))
                for key in sorted(keys)
                if merged.get(key)
            ],
        )
    return {"user_id": user_id, "synced": len(keys), "dimensions": keys}


def approve_permission(
    conn,
    *,
    apply_no: str,
    approver_id: int,
    action: str,
    comment: str | None = None,
    now: datetime | None = None,
) -> dict:
    """单级审批：通过 → 生效权限 + 写审批记录 + 更新状态；驳回 → 仅记录 + 更新状态。"""
    if action not in (ACTION_APPROVE, ACTION_REJECT):
        raise InvalidApplyError(f"非法审批动作：{action}")
    apply = get_apply(conn, apply_no)
    if apply["status"] != STATUS_PENDING:
        raise AlreadyProcessedError(f"申请已处理：{apply['status']}")
    _require_approver(conn, approver_id)

    new_status = STATUS_APPROVED if action == ACTION_APPROVE else STATUS_REJECTED
    with conn.cursor() as cur:
        if action == ACTION_APPROVE:
            grant_sql, grant_params = _grant_sql(
                apply, getattr(conn, "driver", "mysql")
            )
            cur.execute(grant_sql, grant_params)
        cur.execute(
            "INSERT INTO sys_approval (apply_id, approver_id, action, comment)"
            " VALUES (%s, %s, %s, %s)",
            (apply["id"], approver_id, action, comment),
        )
        cur.execute("UPDATE sys_apply SET status = %s WHERE id = %s", (new_status, apply["id"]))
    if action == ACTION_APPROVE and apply["apply_type"] == APPLY_IDENTITY:
        # 必须紧跟在旧表写入之后（同事务）：读到的身份行要包含本次批准的那一行
        _sync_identity_rules(conn, user_id=apply["user_id"])
    elif action == ACTION_APPROVE and apply["apply_type"] == APPLY_CATEGORY:
        # 分类维度默认 governed=0：审批只写 sys_user_category_perm，不写维度值规则，
        # 避免把「原本不受限」的人突然收紧到只看到这几个分类。
        logger.info(
            "分类申请通过：写 sys_user_category_perm，不改变维度值规则：apply_no=%s",
            apply_no,
        )
    conn.commit()
    return {"apply_no": apply_no, "status": new_status}
