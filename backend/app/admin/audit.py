"""管理操作审计（约束 7：写操作全审计，fail-safe 不阻断主流程）。

与问数审计（app.audit.record_query）分表：
  - sys_audit_log      —— 业务用户的查询明细（量大、按用户归因）；
  - sys_admin_audit_log —— 管理员写操作（签发/审批/上传/权限变更，按管理员归因）。

两条红线：
  1. **fail-safe**：审计写入失败只记日志 + 回滚，绝不把异常抛给主流程
     （审计不能成为业务可用性的单点）；
  2. **脱敏**：detail 里的密钥/密码/令牌类字段在写库前丢弃——审计表会被
     导出与检索，绝不能成为第二个密钥载体。
"""

from __future__ import annotations

import csv
import io
import json
import logging
from decimal import Decimal
from datetime import date, datetime

logger = logging.getLogger(__name__)

# detail 中禁止落库的字段名（小写子串匹配）
SENSITIVE_KEY_PARTS = (
    "password", "passwd", "secret", "token", "api_key", "apikey",
    "key_hash", "private", "credential", "口令", "密码", "密钥",
)

# 动作键（管理端与测试共用，避免散落魔法字符串）
ACTION_APIKEY_ISSUE = "apikey.issue"
ACTION_APIKEY_REVOKE = "apikey.revoke"
ACTION_APPLY_APPROVE = "apply.approve"
ACTION_UPLOAD_PREVIEW = "upload.preview"
ACTION_UPLOAD_CONFIRM = "upload.confirm"
ACTION_UPLOAD_ROLLBACK = "upload.rollback"
ACTION_UPLOAD_DELETE = "upload.delete"
ACTION_PERM_DIM_CREATE = "perm.dimension.create"
ACTION_PERM_DIM_UPDATE = "perm.dimension.update"
ACTION_PERM_DIM_DEACTIVATE = "perm.dimension.deactivate"
ACTION_PERM_VALUE_SYNC = "perm.values.sync"
ACTION_PERM_RULE_SAVE = "perm.rule.save"
ACTION_USER_STATUS = "user.status"
ACTION_ACCOUNT_CREATE = "account.create"
ACTION_ACCOUNT_UPDATE = "account.update"
ACTION_ACCOUNT_STATUS = "account.status"
ACTION_DATASOURCE_CREATE = "datasource.create"
ACTION_DATASOURCE_UPDATE = "datasource.update"
ACTION_DATASOURCE_STATUS = "datasource.status"
ACTION_DATASOURCE_TEST = "datasource.test"
ACTION_DATASOURCE_DEFAULT = "datasource.default"
ACTION_META_JOB_CREATE = "meta.job.create"
ACTION_META_PROPOSAL_APPROVE = "meta.proposal.approve"
ACTION_META_PROPOSAL_REJECT = "meta.proposal.reject"
ACTION_META_PROPOSAL_EDIT = "meta.proposal.edit"
ACTION_META_DESIGN_CREATE = "meta.design.create"
ACTION_LLM_CREATE = "llm.create"
ACTION_LLM_UPDATE = "llm.update"
ACTION_LLM_ACTIVATE = "llm.activate"
ACTION_LLM_TEST = "llm.test"
ACTION_LLM_DELETE = "llm.delete"
ACTION_MEMORY_GLOBAL_CREATE = "memory.global.create"
ACTION_MEMORY_GLOBAL_UPDATE = "memory.global.update"
ACTION_MEMORY_GLOBAL_ACTIVATE = "memory.global.activate"
ACTION_MEMORY_GLOBAL_ARCHIVE = "memory.global.archive"
ACTION_MEMORY_USER_ARCHIVE = "memory.user.archive"
ACTION_MEMORY_RUN = "memory.run"

# 动作键 → 中文名。**唯一事实源**：筛选下拉的选项由接口下发，前端不另抄一份，
# 否则新增动作时界面上会出现一个没人认识的英文键。
ACTION_NAMES: dict[str, str] = {
    ACTION_APIKEY_ISSUE: "签发 API 密钥",
    ACTION_APIKEY_REVOKE: "吊销 API 密钥",
    ACTION_APPLY_APPROVE: "审批申请",
    ACTION_UPLOAD_PREVIEW: "上传预检",
    ACTION_UPLOAD_CONFIRM: "确认上传",
    ACTION_UPLOAD_ROLLBACK: "回滚上传批次",
    ACTION_UPLOAD_DELETE: "删除上传批次",
    ACTION_PERM_DIM_CREATE: "注册权限维度",
    ACTION_PERM_DIM_UPDATE: "修改权限维度",
    ACTION_PERM_DIM_DEACTIVATE: "停用权限维度",
    ACTION_PERM_VALUE_SYNC: "同步维度值字典",
    ACTION_PERM_RULE_SAVE: "保存维度值规则",
    ACTION_USER_STATUS: "启用/停用业务用户",
    ACTION_ACCOUNT_CREATE: "新建管理员账号",
    ACTION_ACCOUNT_UPDATE: "修改管理员账号",
    ACTION_ACCOUNT_STATUS: "启用/停用管理员账号",
    ACTION_DATASOURCE_CREATE: "注册数据源",
    ACTION_DATASOURCE_UPDATE: "修改数据源",
    ACTION_DATASOURCE_STATUS: "启用/停用数据源",
    ACTION_DATASOURCE_TEST: "数据源连通测试",
    ACTION_DATASOURCE_DEFAULT: "设为查询源",
    ACTION_META_JOB_CREATE: "发起元数据提取",
    ACTION_META_PROPOSAL_APPROVE: "采纳元数据提案",
    ACTION_META_PROPOSAL_REJECT: "驳回元数据提案",
    ACTION_META_PROPOSAL_EDIT: "修改元数据提案",
    ACTION_META_DESIGN_CREATE: "生成建表设计提案",
    ACTION_LLM_CREATE: "注册大模型配置",
    ACTION_LLM_UPDATE: "修改大模型配置",
    ACTION_LLM_ACTIVATE: "启用大模型",
    ACTION_LLM_TEST: "大模型连通测试",
    ACTION_LLM_DELETE: "删除大模型配置",
    ACTION_MEMORY_GLOBAL_CREATE: "新建全局业务记忆",
    ACTION_MEMORY_GLOBAL_UPDATE: "修订全局业务记忆",
    ACTION_MEMORY_GLOBAL_ACTIVATE: "启用全局业务记忆",
    ACTION_MEMORY_GLOBAL_ARCHIVE: "归档全局业务记忆",
    ACTION_MEMORY_USER_ARCHIVE: "清理用户业务记忆",
    ACTION_MEMORY_RUN: "触发业务记忆整理",
}

# ---- 审计查询（管理端「安全与审计」页）----

DEFAULT_PAGE_SIZE = 50
MAX_LIST_LIMIT = 200
# 导出上限：一次导出几十万行既拖垮库也无人真看；到顶如实告知「文件不全」
EXPORT_MAX_ROWS = 5000

_OPS_COLUMNS = (
    "o.id, o.admin_id, o.admin_role, o.action, o.target, o.detail, o.ip,"
    " o.status, o.created_at, a.name AS admin_name"
)
# 审计要能回答「是谁干的」：只给 admin_id 等于让人自己去查表
_OPS_FROM = "sys_admin_audit_log o LEFT JOIN sys_admin_user a ON a.id = o.admin_id"
_QUERY_COLUMNS = (
    "q.id, q.user_id, q.api_key_id, q.session_id, q.question, q.sql_text,"
    " q.result_rows, q.cost_ms, q.created_at"
)


def _is_sensitive(key) -> bool:
    text = str(key).lower()
    return any(part in text for part in SENSITIVE_KEY_PARTS)


def sanitize_detail(detail) -> dict:
    """递归丢弃密钥/密码类字段（保留其余摘要，值统一转 JSON 友好类型）。"""
    if not isinstance(detail, dict):
        return {}
    cleaned: dict = {}
    for key, value in detail.items():
        if _is_sensitive(key):
            cleaned[key] = "[已脱敏]"
            continue
        if isinstance(value, dict):
            cleaned[key] = sanitize_detail(value)
        elif isinstance(value, (list, tuple)):
            cleaned[key] = [
                sanitize_detail(item) if isinstance(item, dict) else _json_safe(item)
                for item in value
            ]
        else:
            cleaned[key] = _json_safe(value)
    return cleaned


def _json_safe(value):
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        return value.hex()
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def record_admin_op(
    conn,
    *,
    admin_id: int,
    action: str,
    target: str | None = None,
    detail: dict | None = None,
    admin_role: str | None = None,
    ip: str | None = None,
    status: int = 1,
) -> bool:
    """写入一条管理操作审计；失败只记日志并返回 False，不向上抛。

    action 建议用本模块的 ACTION_* 常量；target 为对象标识（不含敏感值）。
    """
    sql = (
        "INSERT INTO sys_admin_audit_log"
        " (admin_id, admin_role, action, target, detail, ip, status)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s)"
    )
    payload = json.dumps(sanitize_detail(detail or {}), ensure_ascii=False)
    try:
        with conn.cursor() as cur:
            cur.execute(
                sql,
                (admin_id, admin_role, action, target, payload, ip, int(status)),
            )
        conn.commit()
        return True
    except Exception:  # noqa: BLE001 —— 审计失败不阻断主流程
        logger.exception("写管理操作审计失败：action=%s admin_id=%s", action, admin_id)
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
        return False


def _clamp_limit(value, maximum: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = DEFAULT_PAGE_SIZE
    return max(1, min(number, maximum))


def _clamp_offset(value) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _like(text: str) -> str:
    """转义 LIKE 通配符（用户输入的 % 和 _ 是字面字符，不该被当成通配符）。"""
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _time_range(start: str | None, end: str | None, prefix: str) -> tuple[str, list]:
    """按日闭区间：[start 00:00, end 次日 00:00)。

    列名一律带表别名前缀：管理操作要 LEFT JOIN sys_admin_user 取管理员姓名，
    而两张表都有 created_at，不限定就是「Column 'created_at' is ambiguous」。
    """
    clauses: list[str] = []
    params: list = []
    if start:
        clauses.append(f"{prefix}created_at >= %s")
        params.append(str(start))
    if end:
        clauses.append(f"{prefix}created_at < DATE_ADD(%s, INTERVAL 1 DAY)")
        params.append(str(end))
    return "".join(f" AND {clause}" for clause in clauses), params


def _ops_where(*, admin_id, action, start, end) -> tuple[str, list]:
    clauses: list[str] = []
    params: list = []
    if admin_id is not None:
        clauses.append("o.admin_id = %s")
        params.append(int(admin_id))
    if action:
        clauses.append("o.action = %s")
        params.append(str(action))
    time_sql, time_params = _time_range(start, end, "o.")
    return "".join(f" AND {c}" for c in clauses) + time_sql, params + time_params


def _query_where(*, user_id, api_key_id, keyword, start, end) -> tuple[str, list]:
    clauses: list[str] = []
    params: list = []
    if user_id is not None:
        clauses.append("q.user_id = %s")
        params.append(int(user_id))
    if api_key_id is not None:
        clauses.append("q.api_key_id = %s")
        params.append(int(api_key_id))
    if keyword:
        clauses.append("(q.question LIKE %s ESCAPE '\\\\' OR q.sql_text LIKE %s ESCAPE '\\\\')")
        pattern = _like(str(keyword))
        params += [pattern, pattern]
    time_sql, time_params = _time_range(start, end, "q.")
    return "".join(f" AND {c}" for c in clauses) + time_sql, params + time_params


def _count(conn, from_clause: str, where: str, params: list) -> int:
    sql = f"SELECT COUNT(*) AS total FROM {from_clause} WHERE 1 = 1{where}"
    with conn.cursor() as cur:
        cur.execute(sql, list(params))
        row = cur.fetchone()
    if not row:
        return 0
    try:
        return int(row["total"])
    except (KeyError, TypeError):
        return int(row[0])


def _decode_detail(row) -> dict:
    """detail 落库是 JSON 文本，接口侧还原成对象（界面要展开看变更摘要）。

    解析失败不抛异常：审计读不出来是显示问题，不该让整个审计页 500。
    """
    item = dict(row)
    raw = item.get("detail")
    if isinstance(raw, (str, bytes, bytearray)) and raw:
        try:
            item["detail"] = json.loads(raw)
        except (ValueError, TypeError):
            item["detail"] = {"raw": str(raw)}
    return item


def _decorate_op(row) -> dict:
    """补两样界面一定会用到、前端却不该自己算的东西：

      - `admin_role_name`：角色中文名（`ROLE_NAMES` 是唯一事实源）；
      - `action_name`：动作中文名（`ACTION_NAMES` 是唯一事实源）。

    历史行里可能有本模块不认识的动作键（旧版本写的），此时回显原键而不是
    显示空白——审计里出现一个「空动作」比出现一个英文键更糟。
    """
    from app.admin.nav import role_name

    item = _decode_detail(row)
    item["admin_role_name"] = role_name(item.get("admin_role"))
    item["action_name"] = ACTION_NAMES.get(str(item.get("action") or ""), item.get("action"))
    return item


def list_admin_ops(
    conn,
    *,
    admin_id: int | None = None,
    action: str | None = None,
    start: str | None = None,
    end: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> list[dict]:
    """管理操作审计查询（管理端「安全与审计」页用）。

    时间范围是**闭区间按日**：`end=2026-10-28` 会包含 28 日全天。
    写成 `created_at <= %s` 会把当天 00:00 之后的记录全漏掉——审计漏一行
    和漏一天是一样的严重，所以这里显式用 `< end + 1 天`。
    """
    where, params = _ops_where(admin_id=admin_id, action=action, start=start, end=end)
    sql = (
        f"SELECT {_OPS_COLUMNS} FROM {_OPS_FROM}"
        f" WHERE 1 = 1{where} ORDER BY o.id DESC LIMIT %s"
    )
    # 服务层只守硬上限（多留一行给导出探针）；「一页最多 200 条」由路由层
    # Query(le=...) 守，否则导出（上限 5000）会被这里悄悄砍到 200 条。
    params.append(_clamp_limit(limit, EXPORT_MAX_ROWS + 1))
    skip = _clamp_offset(offset)
    if skip:
        sql += " OFFSET %s"
        params.append(skip)
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return [_decorate_op(row) for row in (cur.fetchall() or [])]


def count_admin_ops(
    conn,
    *,
    admin_id: int | None = None,
    action: str | None = None,
    start: str | None = None,
    end: str | None = None,
) -> int:
    where, params = _ops_where(admin_id=admin_id, action=action, start=start, end=end)
    return _count(conn, "sys_admin_audit_log o", where, params)


def list_query_logs(
    conn,
    *,
    user_id: int | None = None,
    api_key_id: int | None = None,
    keyword: str | None = None,
    start: str | None = None,
    end: str | None = None,
    limit: int = DEFAULT_PAGE_SIZE,
    offset: int = 0,
) -> dict:
    """问数审计查询：谁、问了什么、跑了什么 SQL、返回几行、耗时多久。"""
    where, params = _query_where(
        user_id=user_id, api_key_id=api_key_id, keyword=keyword, start=start, end=end
    )
    sql = (
        f"SELECT {_QUERY_COLUMNS} FROM sys_audit_log q"
        f" WHERE 1 = 1{where} ORDER BY q.id DESC LIMIT %s"
    )
    size = _clamp_limit(limit, EXPORT_MAX_ROWS + 1)
    skip = _clamp_offset(offset)
    # 分页参数不能混进 count：多一个占位符就少一个 WHERE 值，计数会静默变错
    page_params = [*params, size]
    if skip:
        sql += " OFFSET %s"
        page_params.append(skip)
    with conn.cursor() as cur:
        cur.execute(sql, page_params)
        rows = [dict(row) for row in (cur.fetchall() or [])]
    return {
        "items": rows,
        "total": _count(conn, "sys_audit_log q", where, params),
        "limit": size,
        "offset": skip,
    }


def admin_ops_page(conn, *, limit=DEFAULT_PAGE_SIZE, offset=0, **filters) -> dict:
    """管理操作审计分页（列表 + 总数一次给全，界面才能显示「共 N 条」）。"""
    size = _clamp_limit(limit, MAX_LIST_LIMIT)
    skip = _clamp_offset(offset)
    items = list_admin_ops(conn, limit=size, offset=skip, **filters)
    return {
        "items": items,
        "total": count_admin_ops(conn, **filters),
        "limit": size,
        "offset": skip,
    }


def export_rows(conn, *, kind: str, limit: int = EXPORT_MAX_ROWS, **filters) -> dict:
    """导出用取数：多取一行来判断是否截断，让调用方能如实告知「这份文件不全」。

    静默截断的导出文件比没有导出更危险——使用者会当它是全量。
    """
    cap = max(1, min(int(limit or EXPORT_MAX_ROWS), EXPORT_MAX_ROWS))
    if kind == "ops":
        rows = list_admin_ops(conn, limit=cap + 1, offset=0, **filters)
    elif kind == "queries":
        rows = list_query_logs(conn, limit=cap + 1, offset=0, **filters)["items"]
    else:  # pragma: no cover —— 路由层已限定取值
        raise ValueError(f"未知的审计类型：{kind}")
    return {"rows": rows[:cap], "truncated": len(rows) > cap, "limit": cap}


# ---- CSV 导出 ----

# Excel 会把 = + - @ 开头的单元格当公式执行。审计导出里的「提问」是业务用户
# 自己输入的原文，一个 `=cmd|...` 就能在管理员双击文件时生效——所以导出前
# 给这类单元格加前导单引号（Excel 视为文本，肉眼几乎无差别）。
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _csv_cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        text = json.dumps(value, ensure_ascii=False)
    elif isinstance(value, bool):
        text = "是" if value else "否"
    else:
        text = str(value)
    if text.startswith(_FORMULA_PREFIXES):
        return "'" + text
    return text


def to_csv(kind: str, rows: list[dict]) -> str:
    """审计行 → CSV 文本（含表头）。

    用 `\\r\\n` 行尾：Excel 对 `\\n` 的兼容性在部分版本上会把整份文件读成一行。
    """
    if kind == "ops":
        headers = ("时间", "管理员ID", "角色", "动作", "对象", "结果", "来源IP", "变更摘要")
        pick = lambda r: (  # noqa: E731 —— 就地映射，别处用不到
            r.get("created_at"), r.get("admin_id"), r.get("admin_role"),
            r.get("action"), r.get("target"),
            "成功" if int(r.get("status") or 0) == 1 else "失败",
            r.get("ip"), r.get("detail"),
        )
    elif kind == "queries":
        headers = ("时间", "用户ID", "API Key ID", "提问", "SQL", "返回行数", "耗时(ms)")
        pick = lambda r: (  # noqa: E731
            r.get("created_at"), r.get("user_id"), r.get("api_key_id"),
            r.get("question"), r.get("sql_text"), r.get("result_rows"), r.get("cost_ms"),
        )
    else:  # pragma: no cover —— 路由层已限定取值
        raise ValueError(f"未知的审计类型：{kind}")

    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(headers)
    for row in rows:
        writer.writerow([_csv_cell(cell) for cell in pick(row)])
    return buffer.getvalue()
