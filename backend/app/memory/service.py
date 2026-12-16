"""业务记忆门面：Web / Admin 路由与提问链路共用的业务规则。

路由只做协议与身份；归属、校验、软删除、上限都在这里和 store 里完成。
所有 Web 读写都显式带 `user_id`，他人资源一律 404。
"""

from __future__ import annotations

import json
import logging
import uuid

import config
from app.domain.service import has_domain_perm
from app.web_agent import store as web_store

from . import constants as c
from . import parse, store
from .errors import MemoryConflict, MemoryDisabled, MemoryNotFound, MemoryValidationError

logger = logging.getLogger(__name__)

MAX_API_TITLE_CHARS = 100
MAX_API_CONTENT_CHARS = 2000
MAX_ASK_STATUSES = frozenset({"done", "failed"})


# --------------------------------------------------------------------------- #
# 提问链路：采集原始观察（best-effort，绝不阻断提问）
# --------------------------------------------------------------------------- #


def record_question_observation(
    conn,
    *,
    user_id: int,
    domain_id: int,
    thread_id: int,
    ask_id: int,
    question: str,
) -> int | None:
    if not config.MEMORY_ENABLED:
        return None
    text = parse.sanitize_memory_text(question, max_chars=MAX_API_CONTENT_CHARS)
    if not text:
        return None
    try:
        return store.record_observation(
            conn,
            user_id=int(user_id),
            domain_id=int(domain_id),
            thread_id=int(thread_id),
            ask_id=int(ask_id),
            kind=c.KIND_QUESTION,
            content=text,
            dedup_key=f"q:{int(ask_id)}",
        )
    except Exception:  # noqa: BLE001 —— 记忆采集失败不影响问数
        logger.warning("提问观察落库失败：ask=%s（不记录正文）", ask_id)
        return None


def record_question_observations(
    conn,
    *,
    user_id: int,
    domain_ids: list[int],
    thread_id: int,
    ask_id: int,
    question: str,
) -> list[int | None]:
    """多域提问：每个域各落一条观察，`dedup_key` 必须域内唯一。

    单域仍用 `q:{ask_id}`，与存量观察保持一致；多域加上域后缀，
    否则全局唯一的 dedup 键会让第二个域静默丢写。
    """
    if not config.MEMORY_ENABLED:
        return []
    ordered = list(dict.fromkeys(int(value) for value in domain_ids or []))
    text = parse.sanitize_memory_text(question, max_chars=MAX_API_CONTENT_CHARS)
    if not ordered or not text:
        return []
    recorded: list[int | None] = []
    for domain_id in ordered:
        key = (
            f"q:{int(ask_id)}"
            if len(ordered) == 1
            else f"q:{int(ask_id)}:{domain_id}"
        )
        try:
            recorded.append(store.record_observation(
                conn,
                user_id=int(user_id),
                domain_id=domain_id,
                thread_id=int(thread_id),
                ask_id=int(ask_id),
                kind=c.KIND_QUESTION,
                content=text,
                dedup_key=key,
            ))
        except Exception:  # noqa: BLE001 —— 记忆采集失败不影响问数
            logger.warning(
                "提问观察落库失败：ask=%s domain=%s（不记录正文）",
                ask_id, domain_id,
            )
            recorded.append(None)
    return recorded


def record_answer_excerpt(conn, *, ask_id: int, answer_md: str | None) -> None:
    if not config.MEMORY_ENABLED or not answer_md:
        return
    excerpt = parse.sanitize_memory_text(answer_md, max_chars=1000)
    if not excerpt:
        return
    try:
        store.update_observation_excerpt(conn, ask_id=int(ask_id), excerpt=excerpt)
    except Exception:  # noqa: BLE001
        logger.warning("结论摘录落库失败：ask=%s（不记录正文）", ask_id)


def record_correction(
    conn,
    *,
    user_id: int,
    ask_id: int,
    content: str,
    category_hint: str | None = None,
) -> dict:
    if not config.MEMORY_ENABLED:
        raise MemoryDisabled("业务记忆功能未启用")
    ask = web_store.get_ask(conn, ask_id=int(ask_id), user_id=int(user_id))
    if not ask:
        raise MemoryNotFound("任务不存在")
    if ask.get("status") not in MAX_ASK_STATUSES:
        raise MemoryConflict("分析尚未结束，结束后才能补充纠正")
    text = _clean_content(content)
    hint = _clean_category(category_hint, required=False)
    domain_id = _thread_domain(conn, ask)
    if not has_domain_perm(conn, int(user_id), domain_id):
        # 与「他人资源」同一口径：不泄露任务所属域是否存在。
        raise MemoryNotFound("任务不存在")
    obs_id = store.record_observation(
        conn,
        user_id=int(user_id),
        domain_id=domain_id,
        thread_id=int(ask["thread_id"]),
        ask_id=int(ask_id),
        kind=c.KIND_CORRECTION,
        content=text,
        dedup_key=f"c:{uuid.uuid4().hex}",
        category_hint=hint,
    )
    return {"id": obs_id, "status": c.OBS_PENDING}


# --------------------------------------------------------------------------- #
# 用户业务层（Web 端）
# --------------------------------------------------------------------------- #


def list_my_memories(conn, *, user_id: int, domain_id: int) -> dict:
    rows, _ = store.list_user_memories(
        conn,
        user_id=int(user_id),
        domain_id=int(domain_id),
        status=c.STATUS_ACTIVE,
        limit=config.MEMORY_MAX_USER_ENTRIES,
    )
    globals_, _ = store.list_globals(
        conn, domain_id=int(domain_id), status=c.STATUS_ACTIVE,
        limit=config.MEMORY_MAX_GLOBAL_ENTRIES,
    )
    return {
        "items": [to_user_item(row) for row in rows],
        "globals": [to_global_item(row) for row in globals_],
        "limits": {
            "max_entries": int(config.MEMORY_MAX_USER_ENTRIES),
            "max_content_chars": MAX_API_CONTENT_CHARS,
            "max_title_chars": MAX_API_TITLE_CHARS,
        },
        "categories": public_categories(),
        "relations": [
            {"value": value, "label": label}
            for value, label in c.RELATION_LABELS.items()
        ],
    }


def create_my_memory(
    conn,
    *,
    user_id: int,
    domain_id: int,
    title: str,
    content: str,
    category: str,
    memory_key: str | None = None,
) -> dict:
    if not config.MEMORY_ENABLED:
        raise MemoryDisabled("业务记忆功能未启用")
    title = _clean_title(title)
    content = _clean_content(content)
    category = _clean_category(category)
    key = parse.normalize_key(memory_key) if memory_key else None
    if memory_key and not key:
        raise MemoryValidationError("记忆标识只能用英文小写字母、数字和下划线")
    key = key or parse.derive_key(title, category)
    row = store.create_or_update_user_memory(
        conn,
        user_id=int(user_id),
        domain_id=int(domain_id),
        memory_key=key,
        title=title,
        content=content,
        category=category,
        max_entries=int(config.MEMORY_MAX_USER_ENTRIES),
    )
    return to_user_item(row)


def update_my_memory(
    conn,
    *,
    user_id: int,
    memory_id: int,
    title: str,
    content: str,
    category: str,
) -> dict:
    if not config.MEMORY_ENABLED:
        raise MemoryDisabled("业务记忆功能未启用")
    row = get_my_memory(conn, user_id=user_id, memory_id=memory_id)
    title = _clean_title(title)
    content = _clean_content(content)
    category = _clean_category(category)
    updated = store.create_or_update_user_memory(
        conn,
        user_id=int(user_id),
        domain_id=int(row["domain_id"]),
        memory_key=row["memory_key"],
        title=title,
        content=content,
        category=category,
        max_entries=int(config.MEMORY_MAX_USER_ENTRIES),
    )
    return to_user_item(updated)


def delete_my_memory(conn, *, user_id: int, memory_id: int) -> None:
    if not config.MEMORY_ENABLED:
        raise MemoryDisabled("业务记忆功能未启用")
    get_my_memory(conn, user_id=user_id, memory_id=memory_id)
    if not store.archive_user_memory(
        conn,
        memory_id=int(memory_id),
        reason=c.ARCHIVE_USER_DELETED,
        user_id=int(user_id),
    ):
        raise MemoryNotFound("业务记忆不存在")


def get_my_memory(conn, *, user_id: int, memory_id: int) -> dict:
    row = store.get_user_memory(
        conn, memory_id=int(memory_id), user_id=int(user_id)
    )
    if not row or row.get("status") != c.STATUS_ACTIVE:
        raise MemoryNotFound("业务记忆不存在")
    return row


# --------------------------------------------------------------------------- #
# 序列化与校验
# --------------------------------------------------------------------------- #


def to_user_item(row: dict) -> dict:
    source = row.get("source") or c.SOURCE_AUTO
    relation = row.get("relation") or c.RELATION_LOCAL
    return {
        "id": int(row["id"]),
        "memory_key": row.get("memory_key"),
        "title": row.get("title"),
        "content": row.get("content"),
        "category": row.get("category"),
        "category_label": c.category_label(row.get("category")),
        "source": source,
        "source_label": c.SOURCE_LABELS.get(source, source),
        "relation": relation,
        "relation_label": c.RELATION_LABELS.get(relation, relation),
        "global_memory_id": row.get("global_memory_id"),
        "version": int(row.get("version") or 1),
        "evidence_count": int(row.get("evidence_count") or 0),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def to_global_item(row: dict) -> dict:
    return {
        "id": int(row["id"]),
        "memory_key": row.get("memory_key"),
        "title": row.get("title"),
        "content": row.get("content"),
        "category": row.get("category"),
        "category_label": c.category_label(row.get("category")),
        "supporting_user_count": int(row.get("supporting_user_count") or 0),
        "source": row.get("source"),
        "source_label": c.SOURCE_LABELS.get(row.get("source"), row.get("source")),
        "updated_at": row.get("updated_at"),
    }


# --------------------------------------------------------------------------- #
# 管理端：全局记忆修正与用户记忆清理
# --------------------------------------------------------------------------- #

GLOBAL_STATUS_LABELS = {
    c.STATUS_ACTIVE: "已生效",
    c.STATUS_CANDIDATE: "候选",
    c.STATUS_ARCHIVED: "已归档",
}
USER_STATUS_LABELS = {
    c.STATUS_ACTIVE: "生效中",
    c.STATUS_ARCHIVED: "已归档",
}


def _status_options(statuses, labels) -> list[dict]:
    return [{"value": value, "label": labels[value]} for value in statuses]


def _check_global_status(value: str | None) -> str | None:
    text = str(value or "").strip().lower() or None
    if text is not None and text not in c.GLOBAL_MEMORY_STATUSES:
        raise MemoryValidationError("记忆状态不在允许范围")
    return text


def _check_user_status(value: str | None) -> str | None:
    text = str(value or "").strip().lower() or None
    if text is not None and text not in c.USER_MEMORY_STATUSES:
        raise MemoryValidationError("记忆状态不在允许范围")
    return text


def list_admin_globals(
    conn,
    *,
    domain_id: int | None = None,
    status: str | None = None,
    keyword: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict:
    status = _check_global_status(status)
    rows, total = store.list_globals(
        conn,
        domain_id=domain_id,
        status=status,
        keyword=str(keyword or "").strip()[:100] or None,
        limit=int(limit),
        offset=int(offset),
    )
    return {
        "items": [to_admin_global(row) for row in rows],
        "total": total,
        "limits": _admin_limits(),
        "statuses": _status_options(
            (c.STATUS_ACTIVE, c.STATUS_CANDIDATE, c.STATUS_ARCHIVED),
            GLOBAL_STATUS_LABELS,
        ),
        "categories": public_categories(),
    }


def create_admin_global(
    conn,
    *,
    admin_id: int,
    domain_id: int,
    title: str,
    content: str,
    category: str,
    memory_key: str | None = None,
    status: str = c.STATUS_ACTIVE,
) -> dict:
    if not config.MEMORY_ENABLED:
        raise MemoryDisabled("业务记忆功能未启用")
    status = _check_global_status(status)
    if status not in (c.STATUS_ACTIVE, c.STATUS_CANDIDATE):
        raise MemoryValidationError("新建时只能是生效或候选状态")
    title = _clean_title(title)
    content = _clean_content(content)
    category = _clean_category(category)
    key = parse.normalize_key(memory_key) if memory_key else None
    if memory_key and not key:
        raise MemoryValidationError("记忆标识只能用英文小写字母、数字和下划线")
    key = key or parse.derive_key(title, category)
    if store.get_global_by_key(conn, domain_id=int(domain_id), memory_key=key):
        raise MemoryConflict("同一数据域内已有相同标识的业务记忆")
    row = store.admin_create_global(
        conn,
        admin_id=int(admin_id),
        domain_id=int(domain_id),
        memory_key=key,
        title=title,
        content=content,
        category=category,
        status=status,
    )
    return to_admin_global(row)


def update_admin_global(
    conn,
    *,
    admin_id: int,
    global_id: int,
    title: str,
    content: str,
    category: str,
) -> dict:
    if not config.MEMORY_ENABLED:
        raise MemoryDisabled("业务记忆功能未启用")
    title = _clean_title(title)
    content = _clean_content(content)
    category = _clean_category(category)
    row = store.admin_update_global(
        conn,
        admin_id=int(admin_id),
        global_id=int(global_id),
        title=title,
        content=content,
        category=category,
    )
    if row is None:
        raise MemoryNotFound("全局业务记忆不存在")
    return to_admin_global(row)


def set_admin_global_status(
    conn,
    *,
    admin_id: int,
    global_id: int,
    status: str,
    reason: str | None = None,
) -> dict:
    if not config.MEMORY_ENABLED:
        raise MemoryDisabled("业务记忆功能未启用")
    status = _check_global_status(status)
    if status == c.STATUS_CANDIDATE:
        raise MemoryValidationError("候选状态不能手动设置")
    row = store.admin_set_global_status(
        conn,
        admin_id=int(admin_id),
        global_id=int(global_id),
        status=status,
        reason=reason,
    )
    if row is None:
        raise MemoryNotFound("全局业务记忆不存在")
    return to_admin_global(row)


def list_admin_user_memories(
    conn,
    *,
    domain_id: int | None = None,
    user_id: int | None = None,
    status: str | None = None,
    keyword: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict:
    status = _check_user_status(status)
    rows, total = store.list_user_memories(
        conn,
        user_id=user_id,
        domain_id=domain_id,
        status=status,
        keyword=str(keyword or "").strip()[:100] or None,
        limit=int(limit),
        offset=int(offset),
    )
    return {
        "items": [to_admin_user_memory(row) for row in rows],
        "total": total,
        "limits": _admin_limits(),
        "statuses": _status_options(
            (c.STATUS_ACTIVE, c.STATUS_ARCHIVED), USER_STATUS_LABELS
        ),
        "categories": public_categories(),
    }


def archive_admin_user_memory(
    conn,
    *,
    admin_id: int,
    memory_id: int,
    reason: str,
) -> dict:
    if not config.MEMORY_ENABLED:
        raise MemoryDisabled("业务记忆功能未启用")
    text = parse.sanitize_memory_text(reason, max_chars=100)
    if not text:
        raise MemoryValidationError("请填写清理原因")
    row = store.get_user_memory(conn, memory_id=int(memory_id))
    if not row or row.get("status") != c.STATUS_ACTIVE:
        raise MemoryNotFound("用户业务记忆不存在")
    archived = store.archive_user_memory(
        conn,
        user_id=int(row["user_id"]),
        memory_id=int(memory_id),
        reason=f"{c.ARCHIVE_ADMIN_ARCHIVED}:{text}",
    )
    if not archived:
        raise MemoryNotFound("用户业务记忆不存在")
    return {"archived": True, "id": int(memory_id)}


def list_admin_runs(conn, *, limit: int = 20) -> dict:
    rows = store.list_runs(conn, limit=int(limit))
    return {"items": [to_run_item(row) for row in rows]}


def to_admin_global(row: dict) -> dict:
    status = row.get("status")
    return {
        "id": int(row["id"]),
        "domain_id": int(row["domain_id"]),
        "domain_name": row.get("domain_name"),
        "memory_key": row.get("memory_key"),
        "title": row.get("title"),
        "content": row.get("content"),
        "category": row.get("category"),
        "category_label": c.category_label(row.get("category")),
        "status": status,
        "status_label": GLOBAL_STATUS_LABELS.get(status, status),
        "source": row.get("source"),
        "source_label": c.SOURCE_LABELS.get(row.get("source"), row.get("source")),
        "admin_locked": bool(row.get("admin_locked")),
        "supporting_user_count": int(row.get("supporting_user_count") or 0),
        "confidence": row.get("confidence"),
        "activation_reason": row.get("activation_reason"),
        "version": int(row.get("version") or 1),
        "reviewed_at": row.get("reviewed_at"),
        "activated_at": row.get("activated_at"),
        "archived_reason": row.get("archived_reason"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def to_admin_user_memory(row: dict) -> dict:
    status = row.get("status")
    item = to_user_item(row)
    item.update({
        "user_id": int(row["user_id"]),
        "user_name": row.get("user_name"),
        "domain_id": int(row["domain_id"]),
        "domain_name": row.get("domain_name"),
        "status": status,
        "status_label": USER_STATUS_LABELS.get(status, status),
        "archived_reason": row.get("archived_reason"),
    })
    return item


def to_run_item(row: dict) -> dict:
    raw = row.get("stats_json")
    if isinstance(raw, str):
        try:
            stats = json.loads(raw) if raw else {}
        except ValueError:
            stats = {}
    else:
        stats = dict(raw or {})
    status = row.get("status")
    run_type = row.get("run_type")
    return {
        "id": int(row["id"]),
        "run_type": run_type,
        "run_type_label": c.RUN_TYPE_LABELS.get(run_type, run_type),
        "triggered_by": row.get("triggered_by"),
        "scope_domain_id": row.get("scope_domain_id"),
        "scope_user_id": row.get("scope_user_id"),
        "status": status,
        "status_label": c.RUN_STATUS_LABELS.get(status, status),
        "stats": stats,
        "error_message": row.get("error_message"),
        "started_at": row.get("started_at"),
        "heartbeat_at": row.get("heartbeat_at"),
        "finished_at": row.get("finished_at"),
        "created_at": row.get("created_at"),
    }


def _admin_limits() -> dict:
    return {
        "max_entries": int(config.MEMORY_MAX_USER_ENTRIES),
        "max_global_entries": int(config.MEMORY_MAX_GLOBAL_ENTRIES),
        "max_content_chars": MAX_API_CONTENT_CHARS,
        "max_title_chars": MAX_API_TITLE_CHARS,
    }


def public_categories() -> list[dict]:
    return [
        {
            "value": value,
            "label": label,
            "consolidatable": c.is_consolidatable(value),
        }
        for value, label in c.CATEGORY_LABELS.items()
    ]


def _clean_title(value) -> str:
    if parse.contains_unsafe(str(value or "")):
        raise MemoryValidationError("标题包含不支持的指令内容")
    text = parse.sanitize_memory_text(value, max_chars=MAX_API_TITLE_CHARS)
    if not text:
        raise MemoryValidationError("标题不能为空")
    return text


def _clean_content(value) -> str:
    if parse.contains_unsafe(str(value or "")):
        raise MemoryValidationError("内容包含不支持的指令或脚本片段")
    text = parse.sanitize_memory_text(value, max_chars=MAX_API_CONTENT_CHARS)
    if not text:
        raise MemoryValidationError("内容不能为空")
    return text


def _clean_category(value, *, required: bool = True) -> str | None:
    text = str(value or "").strip().lower()
    if not text:
        if required:
            raise MemoryValidationError("请选择记忆类别")
        return None
    if text not in c.ALL_CATEGORIES:
        raise MemoryValidationError("记忆类别不在允许范围")
    return text


def _thread_domain(conn, ask: dict) -> int:
    thread = web_store.get_thread(
        conn, thread_id=int(ask["thread_id"]), user_id=int(ask["user_id"])
    )
    if not thread:
        raise MemoryNotFound("任务不存在")
    return int(thread["domain_id"])
