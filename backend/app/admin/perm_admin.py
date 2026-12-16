"""权限维度注册与规则管理（G2 管理端「权限规则」页）。

约束 4：权限模型**数据驱动**——语义层登记的任何维度都能注册为权限维度并
给用户配值规则；本模块不含任何「角色 → 列」映射，也没有业务角色字样。

四条写操作红线：
  1. **标识符白名单**：来源表/列名来自管理员输入，只有通过正则的标识符才允许
     拼入 SQL（同步值字典要 `SELECT DISTINCT 列 FROM 表`）；
  2. **规则覆盖式保存**：同一「用户 × 域」先删后插且在同一事务内，空值集 =
     清除该维度规则（不是写入一条空规则，避免语义歧义）；
  3. **停用不许悄悄放大权限**：维度仍有生效规则时停用 → 409（规则会被引擎忽略，
     等于放开约束），要求管理员先清规则；
  4. **写操作全审计**：维度注册/改配/停用、值字典同步、规则保存都写
     sys_admin_audit_log（fail-safe，不阻断主流程）。

有效权限视图直接复用引擎（load_dimensions + resolve_rules + build_rule_plan），
保证「管理端看到的」与「查询时注入的」是同一份计算结果。
"""

from __future__ import annotations

import json
import logging
import re

from app.admin.audit import (
    ACTION_PERM_DIM_CREATE,
    ACTION_PERM_DIM_DEACTIVATE,
    ACTION_PERM_DIM_UPDATE,
    ACTION_PERM_RULE_SAVE,
    ACTION_PERM_VALUE_SYNC,
    record_admin_op,
)
from app.permission.rules import (
    ALL_VALUES,
    MAX_RULE_VALUES,
    RESOLVE_DIRECT,
    RESOLVE_MAPPED,
    build_rule_plan,
    load_dimensions,
    parse_rule_values,
    resolve_rules,
)

logger = logging.getLogger(__name__)

# 维度键：小写字母开头，字母/数字/下划线（前端建议用来源列名的小写）
KEY_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
# 表名/列名标识符（业务库表列名可能是大写，如 PROD_LINE）
IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")

MAX_NAME_LEN = 200
MAX_VALUE_LEN = 200
# 值字典同步上限（防超大基数维度把字典表撑爆）
MAX_SYNC_VALUES = 5000
# 列表接口的分页上限
MAX_PAGE_SIZE = 1000

# update_dimension 的「不改此字段」哨兵（None 表示显式改为跨域/清空）
KEEP = "__keep__"


class PermAdminError(Exception):
    """管理端权限配置错误：直接映射为 HTTP 状态 + 中文提示。"""

    def __init__(self, detail: str, status: int = 422):
        super().__init__(detail)
        self.detail = detail
        self.status = status


# --------------------------------------------------------------------------- #
# 取数小工具（全部单表查询，便于测试替身按 SQL 分派）
# --------------------------------------------------------------------------- #

def _fetchall(conn, sql: str, params=None) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return list(cur.fetchall() or [])


def _fetchone(conn, sql: str, params=None) -> dict | None:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
    return row or None


def _cell(row) -> int:
    """取一行的第一个值（DictCursor → 字典，普通游标 → 元组）。"""
    if row is None:
        return 0
    if isinstance(row, dict):
        return int(next(iter(row.values())) or 0)
    return int(row[0] or 0)


def _counts(conn, sql: str, params=None) -> dict[str, int]:
    """dimension_key → 计数。"""
    return {
        str(row["dimension_key"]): int(row.get("c") or 0)
        for row in _fetchall(conn, sql, params)
        if row.get("dimension_key")
    }


def _dim_row(row: dict, values: dict, rules: dict) -> dict:
    key = row.get("dimension_key")
    return {
        "dimension_key": key,
        "dimension_name": row.get("dimension_name") or key,
        "domain_id": row.get("domain_id"),
        "source_table": row.get("source_table"),
        "source_column": row.get("source_column"),
        "resolve_kind": row.get("resolve_kind") or RESOLVE_DIRECT,
        "resolve_table": row.get("resolve_table"),
        "resolve_column": row.get("resolve_column"),
        "governed": bool(row.get("governed")),
        "active": bool(row.get("status")),
        "value_count": values.get(key, 0),
        "rule_count": rules.get(key, 0),
    }


def load_dimension_row(conn, dimension_key: str) -> dict | None:
    return _fetchone(
        conn,
        "SELECT dimension_key, dimension_name, domain_id, source_table, source_column,"
        " resolve_kind, resolve_table, resolve_column, governed, status"
        " FROM sys_perm_dimension WHERE dimension_key = %s",
        (dimension_key,),
    )


def list_dimensions(conn) -> list[dict]:
    """已注册维度（含停用），带值字典与生效规则条数。"""
    rows = _fetchall(
        conn,
        "SELECT dimension_key, dimension_name, domain_id, source_table, source_column,"
        " resolve_kind, resolve_table, resolve_column, governed, status"
        " FROM sys_perm_dimension ORDER BY dimension_key",
    )
    values = _counts(
        conn,
        "SELECT dimension_key, COUNT(*) AS c FROM sys_dim_value"
        " WHERE status = 1 GROUP BY dimension_key",
    )
    rules = _counts(
        conn,
        "SELECT dimension_key, COUNT(*) AS c FROM sys_perm_rule"
        " WHERE status = 1 GROUP BY dimension_key",
    )
    return [_dim_row(row, values, rules) for row in rows]


# --------------------------------------------------------------------------- #
# 校验
# --------------------------------------------------------------------------- #

def _check_key(dimension_key) -> str:
    text = str(dimension_key or "").strip()
    if not KEY_RE.match(text):
        raise PermAdminError(
            "维度键需为小写字母开头的字母/数字/下划线（2-64 位），如 region"
        )
    return text


def _check_ident(value, label: str) -> str:
    text = str(value or "").strip()
    if not IDENT_RE.match(text):
        raise PermAdminError(f"{label}需为合法标识符（字母/数字/下划线）")
    return text


def _check_name(value, label: str = "名称") -> str:
    text = str(value or "").strip()
    if not text:
        raise PermAdminError(f"{label}不能为空")
    if len(text) > MAX_NAME_LEN:
        raise PermAdminError(f"{label}过长（≤{MAX_NAME_LEN} 字符）")
    return text


def _check_domain(conn, domain_id) -> int | None:
    if domain_id in (None, ""):
        return None
    try:
        value = int(domain_id)
    except (TypeError, ValueError) as e:
        raise PermAdminError("数据域 id 需为整数") from e
    if value <= 0:
        raise PermAdminError("数据域 id 需为正整数")
    row = _fetchone(conn, "SELECT id FROM sys_data_domain WHERE id = %s", (value,))
    if not row:
        raise PermAdminError(f"数据域不存在：{value}", 404)
    return value


def _resolve_config(resolve_kind, resolve_table, resolve_column) -> tuple[str, str | None, str | None]:
    kind = str(resolve_kind or RESOLVE_DIRECT).strip().lower()
    if kind not in (RESOLVE_DIRECT, RESOLVE_MAPPED):
        raise PermAdminError("解析方式只能是 direct 或 mapped")
    if kind == RESOLVE_DIRECT:
        # direct 维度不需要解析表；传了也丢弃，避免留下自相矛盾的配置
        return kind, None, None
    return (
        kind,
        _check_ident(resolve_table, "解析表名"),
        _check_ident(resolve_column, "解析成员列名"),
    )


def normalize_rule_values(values, allow_all: bool = False) -> tuple[str, ...]:
    """规则值归一化：去空白、去重、排序；"*" 视为全量；空值集 = 无规则。"""
    if allow_all:
        return (ALL_VALUES,)
    items = values or []
    if not isinstance(items, (list, tuple)):
        raise PermAdminError("规则值需为数组")
    out: list[str] = []
    for item in items:
        if isinstance(item, (int, float)) and not isinstance(item, bool):
            text = str(item)
        elif isinstance(item, str):
            text = item
        else:
            raise PermAdminError("规则值需为字符串")
        text = text.strip()
        if not text:
            continue
        if text == ALL_VALUES:
            return (ALL_VALUES,)
        if len(text) > MAX_VALUE_LEN:
            raise PermAdminError(f"规则值过长（≤{MAX_VALUE_LEN} 字符）：{text[:20]}…")
        out.append(text)
    unique = sorted(set(out))
    if len(unique) > MAX_RULE_VALUES:
        raise PermAdminError(f"单维度规则值过多（≤{MAX_RULE_VALUES} 个）")
    return tuple(unique)


def verify_source_column(sales_conn, table: str, column: str) -> bool:
    """来源表/列是否真实存在于业务库（注册前核对，杜绝凭空维度）。"""
    from app.datasource import introspect

    return introspect.table_has_column(sales_conn, table, column)


def _check_source(sales_conn, table: str, column: str, label: str = "来源") -> None:
    if sales_conn is None:
        return
    if not verify_source_column(sales_conn, table, column):
        raise PermAdminError(f"{label}列不存在：业务库表 {table} 无列 {column}")


# --------------------------------------------------------------------------- #
# 维度注册 / 改配 / 停用
# --------------------------------------------------------------------------- #

def create_dimension(
    conn,
    *,
    dimension_key,
    dimension_name,
    source_table,
    source_column,
    domain_id=None,
    resolve_kind=RESOLVE_DIRECT,
    resolve_table=None,
    resolve_column=None,
    governed=False,
    sales_conn=None,
    admin_id=None,
    admin_role=None,
    ip=None,
) -> dict:
    key = _check_key(dimension_key)
    name = _check_name(dimension_name, "维度名称")
    table = _check_ident(source_table, "来源表名")
    column = _check_ident(source_column, "来源列名")
    domain = _check_domain(conn, domain_id)
    kind, r_table, r_column = _resolve_config(resolve_kind, resolve_table, resolve_column)
    if load_dimension_row(conn, key):
        raise PermAdminError(f"维度键已注册：{key}", 409)
    _check_source(sales_conn, table, column)
    if kind == RESOLVE_MAPPED:
        _check_source(sales_conn, r_table or "", r_column or "", label="解析")

    sql = (
        "INSERT INTO sys_perm_dimension (dimension_key, dimension_name, domain_id,"
        " source_table, source_column, resolve_kind, resolve_table, resolve_column,"
        " governed, status) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 1)"
    )
    params = (key, name, domain, table, column, kind, r_table, r_column, int(bool(governed)))
    with conn.cursor() as cur:
        cur.execute(sql, params)
    conn.commit()
    record = _dim_row(
        {
            "dimension_key": key,
            "dimension_name": name,
            "domain_id": domain,
            "source_table": table,
            "source_column": column,
            "resolve_kind": kind,
            "resolve_table": r_table,
            "resolve_column": r_column,
            "governed": governed,
            "status": 1,
        },
        {},
        {},
    )
    record["notice"] = _governed_notice(conn, key, bool(governed))
    record_admin_op(
        conn,
        admin_id=admin_id,
        admin_role=admin_role,
        ip=ip,
        action=ACTION_PERM_DIM_CREATE,
        target=key,
        detail={
            "dimension_key": key,
            "dimension_name": name,
            "domain_id": domain,
            "source": f"{table}.{column}",
            "resolve_kind": kind,
            "resolve_table": r_table,
            "resolve_column": r_column,
            "governed": bool(governed),
        },
    )
    return record


def _governed_notice(conn, dimension_key: str, governed: bool) -> str:
    """开启强管控时提示将受影响的用户数（无规则即看不到数据）。"""
    if not governed:
        return ""
    count = users_without_rule(conn, dimension_key)
    if count == 0:
        return ""
    return f"该维度已开启强管控：{count} 个未配规则的用户将看不到任何数据，请先补齐规则"


def users_without_rule(conn, dimension_key: str) -> int:
    """生效用户中没有任何该维度规则的人数（强管控开启后的受影响面）。"""
    active = [row.get("id") for row in _fetchall(conn, "SELECT id FROM sys_user WHERE status = 1")]
    granted = {
        row.get("user_id")
        for row in _fetchall(
            conn,
            "SELECT user_id FROM sys_perm_rule WHERE dimension_key = %s AND status = 1",
            (dimension_key,),
        )
    }
    return len([u for u in active if u not in granted])


def update_dimension(
    conn,
    dimension_key: str,
    *,
    dimension_name=None,
    domain_id=KEEP,
    resolve_kind=None,
    resolve_table=None,
    resolve_column=None,
    governed=None,
    status=None,
    sales_conn=None,
    admin_id=None,
    admin_role=None,
    ip=None,
) -> dict:
    """改配维度：名称 / 归属域 / 解析方式 / 强管控开关 / 启停。

    只有显式传入的字段才被修改（None 表示「不改」，domain_id 传 null 表示改为跨域）。
    """
    existing = load_dimension_row(conn, dimension_key)
    if not existing:
        raise PermAdminError(f"维度未注册：{dimension_key}", 404)

    sets: list[str] = []
    params: list = []
    changes: dict = {}

    if dimension_name is not None:
        name = _check_name(dimension_name, "维度名称")
        sets.append("dimension_name = %s")
        params.append(name)
        changes["dimension_name"] = name

    if domain_id != KEEP:
        domain = _check_domain(conn, domain_id)
        sets.append("domain_id = %s")
        params.append(domain)
        changes["domain_id"] = domain

    if resolve_kind is not None or resolve_table is not None or resolve_column is not None:
        kind, r_table, r_column = _resolve_config(
            resolve_kind if resolve_kind is not None else existing.get("resolve_kind"),
            resolve_table if resolve_table is not None else existing.get("resolve_table"),
            resolve_column if resolve_column is not None else existing.get("resolve_column"),
        )
        if kind == RESOLVE_MAPPED:
            _check_source(sales_conn, r_table or "", r_column or "", label="解析")
        sets += ["resolve_kind = %s", "resolve_table = %s", "resolve_column = %s"]
        params += [kind, r_table, r_column]
        changes.update({"resolve_kind": kind, "resolve_table": r_table, "resolve_column": r_column})

    if governed is not None:
        sets.append("governed = %s")
        params.append(int(bool(governed)))
        changes["governed"] = bool(governed)

    if status is not None:
        active = int(status) == 1
        if not active:
            _guard_deactivate(conn, dimension_key)
        sets.append("status = %s")
        params.append(1 if active else 0)
        changes["status"] = 1 if active else 0

    if not sets:
        raise PermAdminError("没有需要修改的字段")

    params.append(dimension_key)
    with conn.cursor() as cur:
        cur.execute(
            f"UPDATE sys_perm_dimension SET {', '.join(sets)} WHERE dimension_key = %s",
            params,
        )
    conn.commit()
    record = _dim_row({**existing, **changes}, {}, {})
    record["notice"] = _governed_notice(conn, dimension_key, record["governed"])
    record_admin_op(
        conn,
        admin_id=admin_id,
        admin_role=admin_role,
        ip=ip,
        action=ACTION_PERM_DIM_UPDATE,
        target=dimension_key,
        detail={"changes": changes},
    )
    return record


def _guard_deactivate(conn, dimension_key: str) -> None:
    """停用前置检查：仍有生效规则 → 拒绝（停用会让规则被忽略 = 权限放大）。"""
    count = _cell(
        _fetchone(
            conn,
            "SELECT COUNT(*) AS c FROM sys_perm_rule WHERE dimension_key = %s AND status = 1",
            (dimension_key,),
        )
    )
    if count:
        raise PermAdminError(
            f"该维度仍有 {count} 条生效规则，停用会使这些规则失效（权限放大）。"
            "请先在规则页清除相关规则",
            409,
        )


def deactivate_dimension(conn, dimension_key: str, *, admin_id=None, admin_role=None, ip=None) -> dict:
    existing = load_dimension_row(conn, dimension_key)
    if not existing:
        raise PermAdminError(f"维度未注册：{dimension_key}", 404)
    _guard_deactivate(conn, dimension_key)
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_perm_dimension SET status = 0 WHERE dimension_key = %s",
            (dimension_key,),
        )
    conn.commit()
    record_admin_op(
        conn,
        admin_id=admin_id,
        admin_role=admin_role,
        ip=ip,
        action=ACTION_PERM_DIM_DEACTIVATE,
        target=dimension_key,
        detail={"dimension_key": dimension_key},
    )
    return _dim_row({**existing, "status": 0}, {}, {})


# --------------------------------------------------------------------------- #
# 值字典
# --------------------------------------------------------------------------- #

def list_values(conn, dimension_key: str, *, limit: int = 200, offset: int = 0) -> dict:
    if not load_dimension_row(conn, dimension_key):
        raise PermAdminError(f"维度未注册：{dimension_key}", 404)
    size = max(1, min(int(limit or 200), MAX_PAGE_SIZE))
    start = max(0, int(offset or 0))
    total = _cell(
        _fetchone(
            conn,
            "SELECT COUNT(*) AS c FROM sys_dim_value WHERE dimension_key = %s",
            (dimension_key,),
        )
    )
    rows = _fetchall(
        conn,
        "SELECT dim_value, status, synced_at FROM sys_dim_value"
        " WHERE dimension_key = %s ORDER BY dim_value LIMIT %s OFFSET %s",
        (dimension_key, size, start),
    )
    return {
        "dimension_key": dimension_key,
        "total": total,
        "limit": size,
        "offset": start,
        "values": [
            {
                "dim_value": row.get("dim_value"),
                "active": bool(row.get("status")),
                "synced_at": _iso(row.get("synced_at")),
            }
            for row in rows
        ],
    }


def _iso(value):
    if value is None or isinstance(value, str):
        return value
    return value.isoformat(sep=" ") if hasattr(value, "isoformat") else str(value)


def sync_values(
    sys_conn,
    sales_conn,
    dimension_key: str,
    *,
    admin_id=None,
    admin_role=None,
    ip=None,
) -> dict:
    """从来源表 DISTINCT 同步值字典；来源表已消失的值标记 status=0（不物理删除）。

    取数上限 MAX_SYNC_VALUES：超限时 truncated=True（管理端提示改用白名单方式），
    而不是静默截断成「字典看起来是全的」。
    """
    dim = load_dimension_row(sys_conn, dimension_key)
    if not dim:
        raise PermAdminError(f"维度未注册：{dimension_key}", 404)
    table = _check_ident(dim.get("source_table"), "来源表名")
    column = _check_ident(dim.get("source_column"), "来源列名")

    sql = f"SELECT DISTINCT `{column}` AS v FROM `{table}` WHERE `{column}` IS NOT NULL LIMIT %s"
    with sales_conn.cursor() as cur:
        cur.execute(sql, (MAX_SYNC_VALUES + 1,))
        rows = list(cur.fetchall() or [])

    truncated = len(rows) > MAX_SYNC_VALUES
    fresh: list[str] = []
    seen: set[str] = set()
    for row in rows[:MAX_SYNC_VALUES]:
        raw = row.get("v") if isinstance(row, dict) else row[0]
        if raw is None:
            continue
        text = str(raw).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        fresh.append(text[:MAX_VALUE_LEN])

    existing = {
        row.get("dim_value"): (row.get("id"), bool(row.get("status")))
        for row in _fetchall(
            sys_conn,
            "SELECT id, dim_value, status FROM sys_dim_value WHERE dimension_key = %s",
            (dimension_key,),
        )
    }
    fresh_set = set(fresh)
    to_insert = [(dimension_key, value) for value in fresh if value not in existing]
    to_reactivate = [
        existing[value][0]
        for value in fresh
        if value in existing and not existing[value][1]
    ]
    to_stale = [
        row_id
        for value, (row_id, active) in existing.items()
        if value not in fresh_set and active
    ]

    with sys_conn.cursor() as cur:
        if to_insert:
            cur.executemany(
                "INSERT INTO sys_dim_value (dimension_key, dim_value, status)"
                " VALUES (%s, %s, 1)",
                to_insert,
            )
        if to_reactivate:
            cur.executemany(
                "UPDATE sys_dim_value SET status = 1, synced_at = NOW() WHERE id = %s",
                [(row_id,) for row_id in to_reactivate],
            )
        if to_stale:
            cur.executemany(
                "UPDATE sys_dim_value SET status = 0 WHERE id = %s",
                [(row_id,) for row_id in to_stale],
            )
    sys_conn.commit()

    result = {
        "dimension_key": dimension_key,
        "source": f"{table}.{column}",
        "synced": len(fresh),
        "added": len(to_insert),
        "stale": len(to_stale),
        "truncated": truncated,
        "max_values": MAX_SYNC_VALUES,
    }
    record_admin_op(
        sys_conn,
        admin_id=admin_id,
        admin_role=admin_role,
        ip=ip,
        action=ACTION_PERM_VALUE_SYNC,
        target=dimension_key,
        detail=result,
    )
    return result


# --------------------------------------------------------------------------- #
# 规则读取 / 保存 / 有效权限视图
# --------------------------------------------------------------------------- #

def _check_user(conn, user_id) -> int:
    try:
        value = int(user_id)
    except (TypeError, ValueError) as e:
        raise PermAdminError("用户 id 需为整数") from e
    row = _fetchone(
        conn, "SELECT id FROM sys_user WHERE id = %s AND status = 1", (value,)
    )
    if not row:
        raise PermAdminError(f"业务用户不存在或已停用：{value}", 404)
    return value


def perm_view(conn, *, user_id, domain_id) -> dict:
    """某用户在某域的有效权限视图（与查询时注入的计划同源）。"""
    uid = _check_user(conn, user_id)
    domain = _check_domain(conn, domain_id)
    from app import system_sql

    domain_eq = system_sql.null_safe_eq(
        getattr(conn, "driver", "mysql"), "domain_id", "%s"
    )
    rows = _fetchall(
        conn,
        "SELECT dimension_key, rule_values, source, status, granted_at"
        f" FROM sys_perm_rule WHERE user_id = %s AND {domain_eq} AND status = 1"
        " ORDER BY dimension_key",
        (uid, domain),
    )
    dimensions = load_dimensions(conn, domain)
    rules = resolve_rules(conn, uid, domain)
    plan = build_rule_plan(dimensions, rules, domain_id=domain)
    # 编辑器改的是「本域专属规则」，全域规则只在有效权限列展示：
    # 没有这个标记，管理员会把全域规则误当本域规则保存一份副本
    local_keys = {row.get("dimension_key") for row in rows}

    effective = []
    for key, dim in sorted(dimensions.items()):
        if not dim.applies_to(domain):
            continue
        rule = rules.get(key)
        if key in plan.denied_dimensions:
            state = "denied"
        elif key in plan.unrestricted_dimensions:
            state = "unrestricted"
        else:
            state = "filtered"
        effective.append(
            {
                "dimension_key": key,
                "dimension_name": dim.dimension_name,
                "governed": dim.governed,
                "kind": dim.resolve_kind,
                "domain_id": dim.domain_id,
                "values": list(rule.values) if rule else [],
                "allow_all": bool(rule.allow_all) if rule else False,
                "sources": list(rule.sources) if rule else [],
                "state": state,
                "has_local_rule": key in local_keys,
            }
        )

    return {
        "user_id": uid,
        "domain_id": domain,
        "rules": [
            {
                "dimension_key": row.get("dimension_key"),
                "rule_values": _values_list(row.get("rule_values")),
                "source": row.get("source"),
                "granted_at": _iso(row.get("granted_at")),
            }
            for row in rows
        ],
        "effective": effective,
        "denies_all": plan.denies_all,
        "denied_dimensions": list(plan.denied_dimensions),
    }


def _values_list(raw) -> list[str]:
    values, allow_all = parse_rule_values(raw)
    return [ALL_VALUES] if allow_all else list(values)


def save_rules(
    conn,
    *,
    user_id,
    domain_id,
    rules,
    admin_id=None,
    admin_role=None,
    ip=None,
) -> dict:
    """覆盖式保存某用户在某域的规则（单事务：先删后插）。

    rules 项：{dimension_key, values: [...], allow_all: bool}；values 为空且
    allow_all 为假 → 该维度规则被清除（在返回的 cleared 里列出）。
    """
    uid = _check_user(conn, user_id)
    domain = _check_domain(conn, domain_id)
    if not isinstance(rules, (list, tuple)):
        raise PermAdminError("rules 需为数组")

    dimensions = load_dimensions(conn, domain)
    prepared: list[tuple[str, str]] = []
    cleared: list[str] = []
    seen: set[str] = set()

    for item in rules:
        if not isinstance(item, dict):
            raise PermAdminError("rules 项需为对象")
        key = _check_key(item.get("dimension_key"))
        if key in seen:
            raise PermAdminError(f"规则中维度重复：{key}")
        seen.add(key)
        dim = dimensions.get(key)
        if dim is None:
            raise PermAdminError(f"维度未注册或已停用：{key}")
        if not dim.applies_to(domain):
            raise PermAdminError(f"维度 {key} 不属于该数据域，无法在此域配置")
        values = normalize_rule_values(item.get("values"), bool(item.get("allow_all")))
        if not values:
            cleared.append(key)
            continue
        prepared.append((key, _dump_values(values)))

    from app import system_sql

    domain_eq = system_sql.null_safe_eq(
        getattr(conn, "driver", "mysql"), "domain_id", "%s"
    )
    with conn.cursor() as cur:
        cur.execute(
            f"DELETE FROM sys_perm_rule WHERE user_id = %s AND {domain_eq}",
            (uid, domain),
        )
        if prepared:
            cur.executemany(
                "INSERT INTO sys_perm_rule (user_id, domain_id, dimension_key,"
                " rule_values, source, status) VALUES (%s, %s, %s, %s, 'manual', 1)",
                [(uid, domain, key, payload) for key, payload in prepared],
            )
    conn.commit()

    view = perm_view(conn, user_id=uid, domain_id=domain)
    view["saved"] = len(prepared)
    view["cleared"] = sorted(cleared)
    record_admin_op(
        conn,
        admin_id=admin_id,
        admin_role=admin_role,
        ip=ip,
        action=ACTION_PERM_RULE_SAVE,
        target=f"user:{uid}",
        detail={
            "user_id": uid,
            "domain_id": domain,
            "saved": [key for key, _ in prepared],
            "cleared": sorted(cleared),
            "denies_all": view["denies_all"],
        },
    )
    return view


def _dump_values(values) -> str:
    return json.dumps(list(values), ensure_ascii=False)
