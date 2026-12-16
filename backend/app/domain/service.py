"""数据域服务（P9）。

数据域 = 第一级权限容器：一个域 = 一组表 + 指标 + 模板 + 路由 + 设置（独立业务层）。
问数在选表之前先选域、校验 sys_user_domain_perm，再在域内收敛语义层。

提供：
  读 —— list_domains / load_user_domains / choose_domain / get_domain_meta
  写（后台）—— create_domain / update_domain / delete_domain + 业务层条目 CRUD

字段白名单：业务层条目 CRUD 只允许写受控列，值全参数化，杜绝任意列注入。
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

# 可管理数据域/业务层的后台角色
DOMAIN_ADMIN_ROLES = frozenset({"system_admin", "business_admin"})

# 业务层资源类型 → (表名, 可写列白名单, 是否全局资源)。
# is_global=True 的资源（字段元数据/同义词）无 domain_id 列，不按数据域隔离；
# is_global=False 的资源按数据域隔离，domain_id 由系统强制写入，不开放给前端。
RESOURCE_TABLES = {
    "tables": ("sys_table_meta", [
        "table_name", "business_name", "channel", "date_range", "enabled",
    ], False),
    "metrics": ("sys_metric_def", [
        "metric_code", "metric_name", "definition", "prompt_template",
        "params", "table_refs", "status",
    ], False),
    "templates": ("sys_query_template", [
        "template_name", "typical_ask", "status", "sql_structure",
        "chart_type", "target_table", "remark",
    ], False),
    "routes": ("sys_table_route", [
        "scenario", "user_phrases", "target_table", "channel",
        "remark", "priority", "status",
    ], False),
    "columns": ("sys_column_meta", [
        "table_name", "column_name", "column_comment", "semantics", "unit", "sample_values",
    ], True),
    "synonyms": ("sys_synonym", [
        "standard_term", "synonym", "status",
    ], True),
    "settings": ("sys_business_setting", [
        "user_id", "setting_key", "setting_value",
    ], False),
}

# 每个资源表用于「归属校验/唯一键」的 id 列（统一用 id 主键）
ITEM_ID_COL = "id"

# 资源的中文名。顺序即管理端 tab 顺序。
RESOURCE_LABELS: dict[str, str] = {
    "tables": "业务表",
    "metrics": "指标",
    "templates": "查询模板",
    "routes": "路由",
    "columns": "字段元数据",
    "synonyms": "同义词",
    "settings": "业务设置",
}

# 字段的界面描述：(字段名, 中文标签, 输入类型, 是否必填)。
# 输入类型只有四种：text / textarea / number / status（0/1 开关）。
RESOURCE_FIELD_META: dict[str, tuple[tuple[str, str, str, bool], ...]] = {
    "tables": (
        ("table_name", "表名", "text", True),
        ("business_name", "业务名", "text", False),
        ("channel", "渠道", "text", False),
        ("date_range", "数据期间", "text", False),
        ("enabled", "启用", "status", False),
    ),
    "metrics": (
        ("metric_code", "指标编码", "text", True),
        ("metric_name", "指标名称", "text", True),
        ("definition", "口径定义", "textarea", False),
        ("prompt_template", "问法模板", "textarea", False),
        ("params", "参数", "textarea", False),
        ("table_refs", "引用表", "text", False),
        ("status", "状态", "status", False),
    ),
    "templates": (
        ("template_name", "模板名称", "text", True),
        ("typical_ask", "典型问法", "text", False),
        ("sql_structure", "SQL 结构", "textarea", False),
        ("chart_type", "图表类型", "text", False),
        ("target_table", "目标表", "text", False),
        ("remark", "备注", "textarea", False),
        ("status", "状态", "status", False),
    ),
    "routes": (
        ("scenario", "场景", "text", True),
        ("user_phrases", "用户问法", "textarea", False),
        ("target_table", "目标表", "text", True),
        ("channel", "渠道", "text", False),
        ("priority", "优先级", "number", False),
        ("remark", "备注", "textarea", False),
        ("status", "状态", "status", False),
    ),
    "columns": (
        ("table_name", "表名", "text", True),
        ("column_name", "字段名", "text", True),
        ("column_comment", "字段说明", "text", False),
        ("semantics", "语义", "text", False),
        ("unit", "单位", "text", False),
        ("sample_values", "样例值", "textarea", False),
    ),
    "synonyms": (
        ("standard_term", "标准术语", "text", True),
        ("synonym", "同义词", "text", True),
        ("status", "状态", "status", False),
    ),
    "settings": (
        ("user_id", "用户ID", "number", False),
        ("setting_key", "设置键", "text", True),
        ("setting_value", "设置值", "text", True),
    ),
}


def resource_catalog() -> list[dict]:
    """业务层资源目录：界面照着它渲染表单，不另抄一份字段清单。

    字段只认 RESOURCE_TABLES 的可写白名单，这里补的是中文标签与输入类型。
    三份定义（表/标签/字段描述）一旦对不上就抛错——宁可接口报错，也不能让
    界面渲染出一个服务端根本不接受的字段，让人白填一遍。
    """
    keys = set(RESOURCE_TABLES)
    if set(RESOURCE_LABELS) != keys or set(RESOURCE_FIELD_META) != keys:
        raise InvalidBusinessResourceError("业务层资源定义不一致：表 / 标签 / 字段描述三者键集不同")

    items: list[dict] = []
    for key, (table, allowed, is_global) in RESOURCE_TABLES.items():
        metas = RESOURCE_FIELD_META[key]
        described = {m[0] for m in metas}
        if described != set(allowed):
            diff = sorted(described ^ set(allowed))
            raise InvalidBusinessResourceError(f"资源 {key} 的字段描述与可写白名单不一致：{diff}")
        items.append({
            "key": key,
            "label": RESOURCE_LABELS[key],
            "table": table,
            "global": is_global,
            "fields": [
                {"name": name, "label": label, "kind": kind, "required": required}
                for name, label, kind, required in metas
            ],
        })
    return items


class DomainNotFoundError(Exception):
    """数据域不存在。"""


class DomainPermissionDeniedError(Exception):
    """用户无此数据域权限。"""


class NotDomainAdminError(Exception):
    """操作人无后台管理权限。"""


class InvalidBusinessResourceError(Exception):
    """非法业务层资源类型或字段。"""


# --------------------------------------------------------------------------- #
# 读
# --------------------------------------------------------------------------- #

def list_domains(conn, enabled_only: bool = True) -> list[dict]:
    sql = "SELECT id, domain_code, domain_name, description, status FROM sys_data_domain"
    if enabled_only:
        sql += " WHERE status = 1"
    sql += " ORDER BY id"
    with conn.cursor() as cur:
        cur.execute(sql)
        return cur.fetchall()


def get_domain(conn, domain_id: int) -> dict:
    sql = "SELECT id, domain_code, domain_name, description, status FROM sys_data_domain WHERE id = %s"
    with conn.cursor() as cur:
        cur.execute(sql, (domain_id,))
        row = cur.fetchone()
    if not row:
        raise DomainNotFoundError(domain_id)
    return row


def load_user_domains(conn, user_id: int) -> list[dict]:
    """当前用户有权限的数据域（第一级权限过滤）。"""
    sql = (
        "SELECT d.id, d.domain_code, d.domain_name, d.description"
        " FROM sys_user_domain_perm p"
        " JOIN sys_data_domain d ON p.domain_id = d.id"
        " WHERE p.user_id = %s AND p.status = 1 AND d.status = 1"
        " ORDER BY d.id"
    )
    with conn.cursor() as cur:
        cur.execute(sql, (user_id,))
        return cur.fetchall()


def has_domain_perm(conn, user_id: int, domain_id: int) -> bool:
    """用户对该域有权限，且域本身处于启用状态（停用域不可再查询）。"""
    sql = (
        "SELECT p.id FROM sys_user_domain_perm p"
        " JOIN sys_data_domain d ON d.id = p.domain_id"
        " WHERE p.user_id = %s AND p.domain_id = %s AND p.status = 1 AND d.status = 1"
    )
    with conn.cursor() as cur:
        cur.execute(sql, (user_id, domain_id))
        return cur.fetchone() is not None


# --------------------------------------------------------------------------- #
# 选域（纯逻辑，可测）
# --------------------------------------------------------------------------- #

def resolve_domain_name(text: str, domains: list[dict]) -> int | None:
    """把 LLM/关键词输出解析为域 id：精确名/编码 → 子串命中。"""
    t = (text or "").strip()
    if not t:
        return None
    for d in domains:
        if t == d["domain_name"] or t == d["domain_code"]:
            return d["id"]
    for d in domains:
        if d["domain_name"] in t or d["domain_code"] in t:
            return d["id"]
    return None


def keyword_domain(question: str, domains: list[dict]) -> int | None:
    """关键词兜底：域名/编码出现在问题中即命中。"""
    for d in domains:
        name = d.get("domain_name") or ""
        code = d.get("domain_code") or ""
        if name and name in question:
            return d["id"]
        if code and code in question:
            return d["id"]
    return None


def choose_domain(domains: list[dict], question: str, llm=None) -> int | None:
    """在用户可见域中选择目标域（纯逻辑）。

    - 无域 → None（不收敛，兼容未授权/未分配场景）
    - 单域 → 直接返回
    - 多域 → LLM 语义优先，关键词兜底，最后退回首域
    """
    if not domains:
        return None
    if len(domains) == 1:
        return domains[0]["id"]
    if llm is not None:
        name = llm.select_domain(question, domains)
        chosen = resolve_domain_name(name, domains)
        if chosen:
            return chosen
    chosen = keyword_domain(question, domains)
    return chosen or domains[0]["id"]


# --------------------------------------------------------------------------- #
# 业务层查看
# --------------------------------------------------------------------------- #

def get_domain_meta(conn, domain_id: int) -> dict:
    """域内业务层：表/指标/模板/路由/设置。"""
    domain = get_domain(conn, domain_id)

    def _rows(sql: str) -> list[dict]:
        with conn.cursor() as cur:
            cur.execute(sql, (domain_id,))
            return cur.fetchall()

    return {
        "domain": domain,
        "tables": _rows(
            "SELECT id, domain_id, table_name, business_name, channel, date_range, enabled"
            " FROM sys_table_meta WHERE domain_id = %s ORDER BY id"
        ),
        "metrics": _rows(
            "SELECT id, domain_id, metric_code, metric_name, definition, prompt_template,"
            " params, table_refs, status FROM sys_metric_def WHERE domain_id = %s ORDER BY id"
        ),
        "templates": _rows(
            "SELECT id, domain_id, template_name, typical_ask, status, sql_structure,"
            " chart_type, target_table, remark FROM sys_query_template WHERE domain_id = %s ORDER BY id"
        ),
        "routes": _rows(
            "SELECT id, domain_id, scenario, user_phrases, target_table, channel, remark,"
            " priority, status FROM sys_table_route WHERE domain_id = %s ORDER BY id"
        ),
        "settings": _rows(
            "SELECT id, domain_id, user_id, setting_key, setting_value, updated_at"
            " FROM sys_business_setting WHERE domain_id = %s ORDER BY id"
        ),
    }


# --------------------------------------------------------------------------- #
# 后台：数据域 CRUD
# --------------------------------------------------------------------------- #

def require_domain_admin(conn, admin_id: int) -> None:
    sql = "SELECT role_type, status FROM sys_admin_user WHERE id = %s"
    with conn.cursor() as cur:
        cur.execute(sql, (admin_id,))
        row = cur.fetchone()
    if not row or row["status"] != 1:
        raise NotDomainAdminError("管理员不存在或已停用")
    if row["role_type"] not in DOMAIN_ADMIN_ROLES:
        raise NotDomainAdminError("无后台管理权限")


def create_domain(conn, *, domain_code: str, domain_name: str, description: str | None) -> dict:
    sql = (
        "INSERT INTO sys_data_domain (domain_code, domain_name, description, status)"
        " VALUES (%s, %s, %s, 1)"
    )
    with conn.cursor() as cur:
        cur.execute(sql, (domain_code.strip(), domain_name.strip(), description))
        domain_id = cur.lastrowid
    conn.commit()
    return {"id": domain_id, "domain_code": domain_code, "domain_name": domain_name}


def update_domain(
    conn, domain_id: int, *, domain_name: str | None, description: str | None, status: int | None
) -> dict:
    get_domain(conn, domain_id)
    sets: list[str] = []
    params: list = []
    if domain_name is not None:
        sets.append("domain_name = %s")
        params.append(domain_name.strip())
    if description is not None:
        sets.append("description = %s")
        params.append(description)
    if status is not None:
        sets.append("status = %s")
        params.append(1 if status else 0)
    if sets:
        with conn.cursor() as cur:
            cur.execute(
                f"UPDATE sys_data_domain SET {', '.join(sets)} WHERE id = %s",
                params + [domain_id],
            )
        conn.commit()
    return {"id": domain_id}


def delete_domain(conn, domain_id: int) -> dict:
    return update_domain(conn, domain_id, domain_name=None, description=None, status=0)


# --------------------------------------------------------------------------- #
# 后台：业务层条目 CRUD（以数据域为标签）
# --------------------------------------------------------------------------- #

def _resource_table(resource: str) -> tuple[str, list[str], bool]:
    entry = RESOURCE_TABLES.get(resource)
    if entry is None:
        raise InvalidBusinessResourceError(f"非法业务层资源：{resource}")
    return entry


def _is_global(resource: str) -> bool:
    _, _, is_global = _resource_table(resource)
    return is_global


def _pick_fields(resource: str, fields: dict) -> tuple[list[str], list]:
    """按白名单过滤字段，返回 (列名列表, 值列表)。"""
    _, allowed, _ = _resource_table(resource)
    cols, vals = [], []
    for c in allowed:
        if c in fields:
            cols.append(c)
            vals.append(fields[c])
    if not cols:
        raise InvalidBusinessResourceError("未提供任何可写字段")
    return cols, vals


def list_business_items(conn, resource: str, domain_id: int) -> list[dict]:
    table, _, is_global = _resource_table(resource)
    if is_global:
        sql = f"SELECT * FROM {table} ORDER BY id"
        params: list = []
    else:
        get_domain(conn, domain_id)
        sql = f"SELECT * FROM {table} WHERE domain_id = %s ORDER BY id"
        params = [domain_id]
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def create_business_item(conn, resource: str, domain_id: int, fields: dict) -> dict:
    table, _, is_global = _resource_table(resource)
    if not is_global:
        get_domain(conn, domain_id)
    cols, vals = _pick_fields(resource, fields)
    if not is_global:
        cols.append("domain_id")
        vals.append(domain_id)
    col_sql = ", ".join(cols)
    placeholders = ", ".join(["%s"] * len(cols))
    sql = f"INSERT INTO {table} ({col_sql}) VALUES ({placeholders})"
    with conn.cursor() as cur:
        cur.execute(sql, vals)
        item_id = cur.lastrowid
    conn.commit()
    return {"id": item_id, "domain_id": domain_id}


def update_business_item(conn, resource: str, domain_id: int, item_id: int, fields: dict) -> dict:
    table, _, is_global = _resource_table(resource)
    if not is_global:
        get_domain(conn, domain_id)
    cols, vals = _pick_fields(resource, fields)
    set_sql = ", ".join(f"{c} = %s" for c in cols)
    if is_global:
        sql = f"UPDATE {table} SET {set_sql} WHERE id = %s"
        params = vals + [item_id]
    else:
        sql = f"UPDATE {table} SET {set_sql} WHERE id = %s AND domain_id = %s"
        params = vals + [item_id, domain_id]
    with conn.cursor() as cur:
        cur.execute(sql, params)
    conn.commit()
    return {"id": item_id, "domain_id": domain_id}


def delete_business_item(conn, resource: str, domain_id: int, item_id: int) -> dict:
    table, _, is_global = _resource_table(resource)
    if not is_global:
        get_domain(conn, domain_id)
    if is_global:
        sql = f"DELETE FROM {table} WHERE id = %s"
        params: list = [item_id]
    else:
        sql = f"DELETE FROM {table} WHERE id = %s AND domain_id = %s"
        params = [item_id, domain_id]
    with conn.cursor() as cur:
        cur.execute(sql, params)
    conn.commit()
    return {"id": item_id, "domain_id": domain_id}
