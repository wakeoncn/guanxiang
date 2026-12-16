"""业务记忆的全部 SQL 访问。

约定与仓库其他 store 一致：函数接收连接、自己 commit，路由不 commit。
SQL 以 MySQL 写法为主（`%s` / `NOW()` / `DATE_SUB`）；`INSERT IGNORE`
改由 `app.system_sql` 按驱动生成。SQLite 由 `app.sqlite_system` 翻译，
PostgreSQL 由 `app.postgres_system` 翻译。
"""

from __future__ import annotations

import hashlib
import json

from . import constants as c
from .errors import MemoryConflict

LOCK_NAME = "memory"


def content_hash(text: str) -> str:
    return hashlib.sha256((text or "").strip().encode("utf-8")).hexdigest()


def _json_dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _json_load(raw, default):
    if not raw:
        return default
    if isinstance(raw, (list, dict)):
        return raw
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


def _in_clause(values) -> str:
    return ",".join(["%s"] * len(values))


# --------------------------------------------------------------------------- #
# 原始观察
# --------------------------------------------------------------------------- #


def record_observation(
    conn,
    *,
    user_id: int,
    domain_id: int,
    kind: str,
    content: str,
    dedup_key: str,
    thread_id: int | None = None,
    ask_id: int | None = None,
    answer_excerpt: str | None = None,
    category_hint: str | None = None,
) -> int | None:
    """写入一条观察；dedup_key 冲突时静默跳过（返回 None）。"""
    from app import system_sql

    sql = system_sql.insert_ignore_sql(
        getattr(conn, "driver", "mysql"),
        "sys_memory_observation",
        ["user_id", "domain_id", "thread_id", "ask_id", "kind", "content",
         "answer_excerpt", "category_hint", "dedup_key"],
        ["%s"] * 9,
    )
    with conn.cursor() as cur:
        cur.execute(
            sql,
            (
                int(user_id), int(domain_id),
                int(thread_id) if thread_id is not None else None,
                int(ask_id) if ask_id is not None else None,
                kind, (content or "")[:2000],
                (answer_excerpt or None) and str(answer_excerpt)[:2000],
                category_hint, dedup_key,
            ),
        )
        inserted = cur.rowcount > 0
        obs_id = cur.lastrowid if inserted else None
    conn.commit()
    return int(obs_id) if obs_id else None


def update_observation_excerpt(conn, *, ask_id: int, excerpt: str | None) -> int:
    text = (excerpt or "").strip()
    if not text:
        return 0
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_memory_observation SET answer_excerpt = %s "
            "WHERE ask_id = %s AND kind = %s "
            "AND (answer_excerpt IS NULL OR answer_excerpt = '')",
            (text[:2000], int(ask_id), c.KIND_QUESTION),
        )
        changed = cur.rowcount
    conn.commit()
    return int(changed or 0)


def pending_observation_groups(conn, *, limit: int) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT user_id, domain_id, COUNT(*) AS pending, MIN(id) AS first_id "
            "FROM sys_memory_observation WHERE status = %s "
            "GROUP BY user_id, domain_id ORDER BY first_id LIMIT %s",
            (c.OBS_PENDING, int(limit)),
        )
        return cur.fetchall() or []


def pending_observations(
    conn,
    *,
    user_id: int,
    domain_id: int,
    limit: int,
) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, user_id, domain_id, thread_id, ask_id, kind, content, "
            "answer_excerpt, category_hint, created_at "
            "FROM sys_memory_observation "
            "WHERE status = %s AND user_id = %s AND domain_id = %s "
            "ORDER BY id LIMIT %s",
            (c.OBS_PENDING, int(user_id), int(domain_id), int(limit)),
        )
        return cur.fetchall() or []


def claim_observations(conn, ids, *, run_id: int) -> list[dict]:
    if not ids:
        return []
    placeholders = _in_clause(ids)
    with conn.cursor() as cur:
        cur.execute(
            f"UPDATE sys_memory_observation SET status = %s, run_id = %s, "
            f"attempts = attempts + 1 "
            f"WHERE id IN ({placeholders}) AND status = %s",
            (c.OBS_PROCESSING, int(run_id), *[int(i) for i in ids], c.OBS_PENDING),
        )
        cur.execute(
            f"SELECT id, user_id, domain_id, thread_id, ask_id, kind, content, "
            f"answer_excerpt, category_hint, attempts FROM sys_memory_observation "
            f"WHERE id IN ({placeholders}) AND run_id = %s AND status = %s",
            (*[int(i) for i in ids], int(run_id), c.OBS_PROCESSING),
        )
        rows = cur.fetchall() or []
    conn.commit()
    return rows


def mark_observations(
    conn, ids, *, status: str, error: str | None = None
) -> None:
    if not ids:
        return
    placeholders = _in_clause(ids)
    with conn.cursor() as cur:
        cur.execute(
            f"UPDATE sys_memory_observation SET status = %s, last_error = %s, "
            f"processed_at = NOW() WHERE id IN ({placeholders})",
            (status, (error or None) and str(error)[:500], *[int(i) for i in ids]),
        )
    conn.commit()


def requeue_orphan_observations(conn) -> int:
    """把「processing 但所属运行已不在运行」的观察退回 pending（进程中断回收）。"""
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_memory_observation SET status = %s, run_id = NULL "
            "WHERE status = %s AND (run_id IS NULL OR NOT EXISTS ("
            "SELECT 1 FROM sys_memory_run r "
            "WHERE r.id = sys_memory_observation.run_id AND r.status = %s))",
            (c.OBS_PENDING, c.OBS_PROCESSING, c.RUN_RUNNING),
        )
        changed = cur.rowcount
    conn.commit()
    return int(changed or 0)


def prune_observations(conn, *, days: int) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "DELETE FROM sys_memory_observation "
            "WHERE status IN (%s, %s, %s) "
            "AND updated_at < DATE_SUB(NOW(), INTERVAL %s DAY)",
            (c.OBS_DONE, c.OBS_SKIPPED, c.OBS_FAILED, int(days)),
        )
        deleted = cur.rowcount
    conn.commit()
    return int(deleted or 0)


# --------------------------------------------------------------------------- #
# 用户业务层
# --------------------------------------------------------------------------- #


def get_user_memory(
    conn,
    *,
    user_id: int | None = None,
    domain_id: int | None = None,
    memory_key: str | None = None,
    memory_id: int | None = None,
) -> dict | None:
    sql = (
        "SELECT id, user_id, domain_id, memory_key, title, content, category, "
        "confidence, source, relation, global_memory_id, global_content_hash, "
        "consolidatable, status, archived_reason, version, content_hash, "
        "consolidated_hash, consolidated_at, evidence_count, evidence_json, "
        "created_at, updated_at FROM sys_memory_user WHERE 1=1"
    )
    params: list = []
    if memory_id is not None:
        sql += " AND id = %s"
        params.append(int(memory_id))
    if user_id is not None:
        sql += " AND user_id = %s"
        params.append(int(user_id))
    if domain_id is not None:
        sql += " AND domain_id = %s"
        params.append(int(domain_id))
    if memory_key is not None:
        sql += " AND memory_key = %s"
        params.append(memory_key)
    with conn.cursor() as cur:
        cur.execute(sql + " LIMIT 1", tuple(params))
        return cur.fetchone()


def list_user_memories(
    conn,
    *,
    user_id: int | None = None,
    domain_id: int | None = None,
    status: str | None = None,
    keyword: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[dict], int]:
    where = "1=1"
    params: list = []
    if user_id is not None:
        where += " AND m.user_id = %s"
        params.append(int(user_id))
    if domain_id is not None:
        where += " AND m.domain_id = %s"
        params.append(int(domain_id))
    if status:
        where += " AND m.status = %s"
        params.append(status)
    if keyword:
        where += " AND (m.title LIKE %s OR m.content LIKE %s OR m.memory_key LIKE %s)"
        like = f"%{keyword}%"
        params.extend([like, like, like])

    with conn.cursor() as cur:
        cur.execute(
            f"SELECT COUNT(*) AS n FROM sys_memory_user m WHERE {where}",
            tuple(params),
        )
        total = int((cur.fetchone() or {}).get("n") or 0)
        cur.execute(
            f"SELECT m.id, m.user_id, m.domain_id, m.memory_key, m.title, "
            f"m.content, m.category, m.confidence, m.source, m.relation, "
            f"m.global_memory_id, m.consolidatable, m.status, m.archived_reason, "
            f"m.version, m.evidence_count, m.created_at, m.updated_at, "
            f"u.name AS user_name, d.domain_name "
            f"FROM sys_memory_user m "
            f"LEFT JOIN sys_user u ON u.id = m.user_id "
            f"LEFT JOIN sys_data_domain d ON d.id = m.domain_id "
            f"WHERE {where} ORDER BY m.updated_at DESC, m.id DESC LIMIT %s OFFSET %s",
            (*params, int(limit), int(offset)),
        )
        rows = cur.fetchall() or []
    return rows, total


def list_active_user_memories(
    conn, *, domain_id: int, limit: int
) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, user_id, domain_id, memory_key, title, content, category, "
            "confidence, source, relation, global_memory_id, content_hash, "
            "consolidated_hash FROM sys_memory_user "
            "WHERE domain_id = %s AND status = %s AND consolidatable = 1 "
            "ORDER BY updated_at DESC, id DESC LIMIT %s",
            (int(domain_id), c.STATUS_ACTIVE, int(limit)),
        )
        return cur.fetchall() or []


def list_dirty_domains(conn, *, limit: int) -> list[int]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT DISTINCT domain_id FROM sys_memory_user "
            "WHERE status = %s AND consolidatable = 1 "
            "AND (consolidated_hash IS NULL OR consolidated_hash <> content_hash) "
            "ORDER BY domain_id LIMIT %s",
            (c.STATUS_ACTIVE, int(limit)),
        )
        rows = cur.fetchall() or []
    return [int(row["domain_id"]) for row in rows]


def count_active_user_memories(conn, *, user_id: int, domain_id: int) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) AS n FROM sys_memory_user "
            "WHERE user_id = %s AND domain_id = %s AND status = %s",
            (int(user_id), int(domain_id), c.STATUS_ACTIVE),
        )
        return int((cur.fetchone() or {}).get("n") or 0)


def upsert_auto_memory(
    conn,
    *,
    user_id: int,
    domain_id: int,
    memory_key: str,
    title: str,
    content: str,
    category: str,
    confidence: float | None,
    evidence_ids: list[int],
    source: str,
    max_entries: int,
) -> dict | None:
    """自动提炼落库；用户手工/纠正过的条目不被普通提炼覆盖。"""
    existing = get_user_memory(
        conn, user_id=user_id, domain_id=domain_id, memory_key=memory_key
    )
    digest = content_hash(content)
    evidence_json = _json_dump([int(i) for i in evidence_ids])
    if existing:
        if existing["status"] == c.STATUS_ARCHIVED:
            # 用户删除的条目不再从原始观察重建；管理员归档的也不自动复活。
            return None
        if existing["source"] == c.SOURCE_USER and source != c.SOURCE_USER:
            return existing
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE sys_memory_user SET title = %s, content = %s, "
                "category = %s, confidence = %s, source = %s, status = %s, "
                "version = version + 1, content_hash = %s, "
                "consolidated_hash = NULL, consolidated_at = NULL, "
                "evidence_count = %s, evidence_json = %s "
                "WHERE id = %s AND user_id = %s",
                (
                    title, content, category, confidence,
                    c.SOURCE_USER if source == c.SOURCE_USER else c.SOURCE_AUTO,
                    c.STATUS_ACTIVE, digest,
                    len(evidence_ids), evidence_json,
                    int(existing["id"]), int(user_id),
                ),
            )
        conn.commit()
        return get_user_memory(conn, memory_id=int(existing["id"]), user_id=user_id)

    if count_active_user_memories(
        conn, user_id=user_id, domain_id=domain_id
    ) >= max_entries:
        return None
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO sys_memory_user "
            "(user_id, domain_id, memory_key, title, content, category, "
            " confidence, source, relation, consolidatable, status, version, "
            " content_hash, evidence_count, evidence_json) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 1, %s, %s, %s)",
            (
                int(user_id), int(domain_id), memory_key, title, content, category,
                confidence, source, c.RELATION_LOCAL,
                1 if c.is_consolidatable(category) else 0,
                c.STATUS_ACTIVE, digest, len(evidence_ids), evidence_json,
            ),
        )
        memory_id = cur.lastrowid
    conn.commit()
    return get_user_memory(conn, memory_id=int(memory_id), user_id=user_id)


def create_or_update_user_memory(
    conn,
    *,
    user_id: int,
    domain_id: int,
    memory_key: str,
    title: str,
    content: str,
    category: str,
    max_entries: int,
) -> dict:
    """用户手工新增/编辑：已是 user 来源的最高优先级。"""
    existing = get_user_memory(
        conn, user_id=user_id, domain_id=domain_id, memory_key=memory_key
    )
    digest = content_hash(content)
    consolidatable = 1 if c.is_consolidatable(category) else 0
    if existing:
        if existing["status"] == c.STATUS_ARCHIVED:
            if existing["archived_reason"] == c.ARCHIVE_ADMIN_ARCHIVED:
                raise MemoryConflict("该记忆已被管理员归档，不能恢复")
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE sys_memory_user SET title = %s, content = %s, "
                    "category = %s, confidence = NULL, source = %s, status = %s, "
                    "archived_reason = NULL, consolidatable = %s, "
                    "version = version + 1, content_hash = %s, "
                    "consolidated_hash = NULL, consolidated_at = NULL "
                    "WHERE id = %s AND user_id = %s",
                    (
                        title, content, category, c.SOURCE_USER, c.STATUS_ACTIVE,
                        consolidatable, digest, int(existing["id"]), int(user_id),
                    ),
                )
        else:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE sys_memory_user SET title = %s, content = %s, "
                    "category = %s, confidence = NULL, source = %s, "
                    "consolidatable = %s, version = version + 1, content_hash = %s, "
                    "consolidated_hash = NULL, consolidated_at = NULL "
                    "WHERE id = %s AND user_id = %s",
                    (
                        title, content, category, c.SOURCE_USER, consolidatable,
                        digest, int(existing["id"]), int(user_id),
                    ),
                )
        conn.commit()
        return get_user_memory(conn, memory_id=int(existing["id"]), user_id=user_id)

    if count_active_user_memories(
        conn, user_id=user_id, domain_id=domain_id
    ) >= max_entries:
        raise MemoryConflict("业务记忆数量已达上限，请先删除不再需要的条目")
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO sys_memory_user "
            "(user_id, domain_id, memory_key, title, content, category, "
            " confidence, source, relation, consolidatable, status, version, "
            " content_hash, evidence_count) "
            "VALUES (%s, %s, %s, %s, %s, %s, NULL, %s, %s, %s, %s, 1, %s, 1)",
            (
                int(user_id), int(domain_id), memory_key, title, content, category,
                c.SOURCE_USER, c.RELATION_LOCAL, consolidatable,
                c.STATUS_ACTIVE, digest,
            ),
        )
        memory_id = cur.lastrowid
    conn.commit()
    return get_user_memory(conn, memory_id=int(memory_id), user_id=user_id)


def archive_user_memory(
    conn, *, memory_id: int, reason: str, user_id: int | None = None
) -> bool:
    sql = (
        "UPDATE sys_memory_user SET status = %s, archived_reason = %s, "
        "version = version + 1, consolidated_hash = NULL "
        "WHERE id = %s"
    )
    params: list = [c.STATUS_ARCHIVED, reason, int(memory_id)]
    if user_id is not None:
        sql += " AND user_id = %s"
        params.append(int(user_id))
    with conn.cursor() as cur:
        cur.execute(sql, tuple(params))
        changed = cur.rowcount
    conn.commit()
    return bool(changed)


def reset_member_links(conn, memory_ids) -> None:
    """汇总前清空这批成员的旧来源链，避免支持人数被历史关系虚增。"""
    if not memory_ids:
        return
    placeholders = _in_clause(memory_ids)
    ids = [int(i) for i in memory_ids]
    with conn.cursor() as cur:
        cur.execute(
            f"UPDATE sys_memory_user SET relation = %s, global_memory_id = NULL, "
            f"global_content_hash = NULL WHERE id IN ({placeholders})",
            (c.RELATION_LOCAL, *ids),
        )
        cur.execute(
            f"DELETE FROM sys_memory_link "
            f"WHERE user_memory_id IN ({placeholders})",
            tuple(ids),
        )
    conn.commit()


def valid_domain_users(conn, *, domain_id: int, user_ids) -> set[int]:
    """这些用户里，当前仍启用且仍有该数据域权限的集合。"""
    if not user_ids:
        return set()
    placeholders = _in_clause(user_ids)
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT DISTINCT p.user_id FROM sys_user_domain_perm p "
            f"JOIN sys_user u ON u.id = p.user_id "
            f"WHERE p.domain_id = %s AND p.status = 1 AND u.status = 1 "
            f"AND p.user_id IN ({placeholders})",
            (int(domain_id), *[int(i) for i in user_ids]),
        )
        rows = cur.fetchall() or []
    return {int(row["user_id"]) for row in rows}


def set_user_memory_relation(
    conn,
    *,
    memory_id: int,
    relation: str,
    global_memory_id: int | None,
    global_content_hash: str | None,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_memory_user SET relation = %s, global_memory_id = %s, "
            "global_content_hash = %s, consolidated_hash = content_hash, "
            "consolidated_at = NOW() WHERE id = %s",
            (relation, global_memory_id, global_content_hash, int(memory_id)),
        )
    conn.commit()


def mark_user_memory_consolidated(conn, *, memory_id: int, relation: str) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_memory_user SET relation = %s, global_memory_id = NULL, "
            "global_content_hash = NULL, consolidated_hash = content_hash, "
            "consolidated_at = NOW() WHERE id = %s",
            (relation, int(memory_id)),
        )
    conn.commit()


# --------------------------------------------------------------------------- #
# 全局业务层
# --------------------------------------------------------------------------- #


def get_global(conn, global_id: int) -> dict | None:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, domain_id, memory_key, title, content, category, status, "
            "source, origin, admin_locked, supporting_user_count, confidence, "
            "activation_reason, version, content_hash, reviewed_by, reviewed_at, "
            "activated_at, archived_reason, created_at, updated_at "
            "FROM sys_memory_global WHERE id = %s",
            (int(global_id),),
        )
        return cur.fetchone()


def get_global_by_key(conn, *, domain_id: int, memory_key: str) -> dict | None:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, domain_id, memory_key, title, content, category, status, "
            "source, origin, admin_locked, supporting_user_count, confidence, "
            "activation_reason, version, content_hash, reviewed_by, reviewed_at, "
            "activated_at, archived_reason, created_at, updated_at "
            "FROM sys_memory_global WHERE domain_id = %s AND memory_key = %s",
            (int(domain_id), memory_key),
        )
        return cur.fetchone()


def list_globals(
    conn,
    *,
    domain_id: int | None = None,
    status: str | None = None,
    keyword: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[dict], int]:
    where = "1=1"
    params: list = []
    if domain_id is not None:
        where += " AND g.domain_id = %s"
        params.append(int(domain_id))
    if status:
        where += " AND g.status = %s"
        params.append(status)
    if keyword:
        where += " AND (g.title LIKE %s OR g.content LIKE %s OR g.memory_key LIKE %s)"
        like = f"%{keyword}%"
        params.extend([like, like, like])
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT COUNT(*) AS n FROM sys_memory_global g WHERE {where}",
            tuple(params),
        )
        total = int((cur.fetchone() or {}).get("n") or 0)
        cur.execute(
            f"SELECT g.id, g.domain_id, g.memory_key, g.title, g.content, "
            f"g.category, g.status, g.source, g.origin, g.admin_locked, "
            f"g.supporting_user_count, g.confidence, g.activation_reason, "
            f"g.version, g.reviewed_by, g.reviewed_at, g.activated_at, "
            f"g.created_at, g.updated_at, d.domain_name "
            f"FROM sys_memory_global g "
            f"LEFT JOIN sys_data_domain d ON d.id = g.domain_id "
            f"WHERE {where} ORDER BY g.updated_at DESC, g.id DESC "
            f"LIMIT %s OFFSET %s",
            (*params, int(limit), int(offset)),
        )
        rows = cur.fetchall() or []
    return rows, total


def list_globals_for_domain(
    conn, *, domain_id: int, include_archived: bool = False
) -> list[dict]:
    sql = (
        "SELECT id, domain_id, memory_key, title, content, category, status, "
        "source, origin, admin_locked, supporting_user_count, confidence, "
        "activation_reason, version, content_hash FROM sys_memory_global "
        "WHERE domain_id = %s"
    )
    params: list = [int(domain_id)]
    if not include_archived:
        sql += " AND status IN (%s, %s)"
        params.extend([c.STATUS_CANDIDATE, c.STATUS_ACTIVE])
    sql += " ORDER BY id"
    with conn.cursor() as cur:
        cur.execute(sql, tuple(params))
        return cur.fetchall() or []


def create_global(
    conn,
    *,
    domain_id: int,
    memory_key: str,
    title: str,
    content: str,
    category: str,
    status: str,
    source: str,
    confidence: float | None,
    supporting_user_count: int,
    activation_reason: str | None,
    admin_id: int | None = None,
) -> dict:
    digest = content_hash(content)
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO sys_memory_global "
            "(domain_id, memory_key, title, content, category, status, source, "
            " origin, admin_locked, supporting_user_count, confidence, "
            " activation_reason, version, content_hash, reviewed_by, reviewed_at, "
            " activated_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 1, %s, "
            "%s, CASE WHEN %s IS NULL THEN NULL ELSE NOW() END, "
            "CASE WHEN %s = %s THEN NOW() ELSE NULL END)",
            (
                int(domain_id), memory_key, title, content, category, status,
                source, c.SOURCE_ADMIN if source == c.SOURCE_ADMIN else c.SOURCE_CONSOLIDATED,
                1 if source == c.SOURCE_ADMIN else 0,
                int(supporting_user_count), confidence, activation_reason, digest,
                admin_id, admin_id, status, c.STATUS_ACTIVE,
            ),
        )
        global_id = cur.lastrowid
    conn.commit()
    return get_global(conn, int(global_id))


def update_global_auto(
    conn,
    *,
    global_id: int,
    title: str,
    content: str,
    category: str,
    confidence: float | None,
    supporting_user_count: int,
    status: str,
    activation_reason: str | None,
) -> bool:
    """自动汇总更新；管理员锁定/维护的行永不覆盖。"""
    digest = content_hash(content)
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_memory_global SET title = %s, content = %s, category = %s, "
            "confidence = %s, supporting_user_count = %s, status = %s, "
            "activation_reason = %s, archived_reason = NULL, "
            "version = version + 1, content_hash = %s, "
            "activated_at = CASE WHEN %s = %s THEN COALESCE(activated_at, NOW()) "
            "ELSE activated_at END "
            "WHERE id = %s AND admin_locked = 0 AND source <> %s",
            (
                title, content, category, confidence, int(supporting_user_count),
                status, activation_reason, digest, status, c.STATUS_ACTIVE,
                int(global_id), c.SOURCE_ADMIN,
            ),
        )
        changed = cur.rowcount
    conn.commit()
    return bool(changed)


def set_global_support(
    conn, *, global_id: int, supporting_user_count: int
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_memory_global SET supporting_user_count = %s "
            "WHERE id = %s AND admin_locked = 0",
            (int(supporting_user_count), int(global_id)),
        )
    conn.commit()


def auto_archive_global(conn, *, global_id: int, reason: str) -> bool:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_memory_global SET status = %s, archived_reason = %s "
            "WHERE id = %s AND admin_locked = 0 AND status = %s",
            (c.STATUS_ARCHIVED, reason, int(global_id), c.STATUS_CANDIDATE),
        )
        changed = cur.rowcount
    conn.commit()
    return bool(changed)


def admin_create_global(
    conn,
    *,
    admin_id: int,
    domain_id: int,
    memory_key: str,
    title: str,
    content: str,
    category: str,
    status: str,
) -> dict:
    return create_global(
        conn,
        domain_id=domain_id,
        memory_key=memory_key,
        title=title,
        content=content,
        category=category,
        status=status,
        source=c.SOURCE_ADMIN,
        confidence=None,
        supporting_user_count=0,
        activation_reason=c.ACTIVATION_ADMIN if status == c.STATUS_ACTIVE else None,
        admin_id=int(admin_id),
    )


def admin_update_global(
    conn,
    *,
    admin_id: int,
    global_id: int,
    title: str,
    content: str,
    category: str,
) -> dict | None:
    digest = content_hash(content)
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_memory_global SET title = %s, content = %s, category = %s, "
            "source = %s, admin_locked = 1, reviewed_by = %s, reviewed_at = NOW(), "
            "version = version + 1, content_hash = %s WHERE id = %s",
            (title, content, category, c.SOURCE_ADMIN, int(admin_id), digest,
             int(global_id)),
        )
        changed = cur.rowcount
    if not changed:
        conn.rollback()
        return None
    # 管理员改口径后，关联用户下次汇总要重新比对。
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_memory_user SET consolidated_hash = NULL "
            "WHERE id IN (SELECT user_memory_id FROM sys_memory_link "
            "WHERE global_memory_id = %s)",
            (int(global_id),),
        )
    conn.commit()
    return get_global(conn, int(global_id))


def admin_set_global_status(
    conn,
    *,
    admin_id: int,
    global_id: int,
    status: str,
    reason: str | None = None,
) -> dict | None:
    with conn.cursor() as cur:
        if status == c.STATUS_ACTIVE:
            cur.execute(
                "UPDATE sys_memory_global SET status = %s, source = %s, "
                "admin_locked = 1, reviewed_by = %s, reviewed_at = NOW(), "
                "activation_reason = %s, activated_at = COALESCE(activated_at, NOW()), "
                "archived_reason = NULL WHERE id = %s",
                (c.STATUS_ACTIVE, c.SOURCE_ADMIN, int(admin_id),
                 c.ACTIVATION_ADMIN, int(global_id)),
            )
        else:
            cur.execute(
                "UPDATE sys_memory_global SET status = %s, source = %s, "
                "admin_locked = 1, reviewed_by = %s, reviewed_at = NOW(), "
                "archived_reason = %s WHERE id = %s",
                (c.STATUS_ARCHIVED, c.SOURCE_ADMIN, int(admin_id),
                 (reason or "")[:200] or None, int(global_id)),
            )
        changed = cur.rowcount
    if not changed:
        conn.rollback()
        return None
    if status == c.STATUS_ARCHIVED:
        _reset_global_links(conn, int(global_id))
    conn.commit()
    return get_global(conn, int(global_id))


def _reset_global_links(conn, global_id: int) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_memory_user SET relation = %s, global_memory_id = NULL, "
            "global_content_hash = NULL, consolidated_hash = NULL "
            "WHERE id IN (SELECT user_memory_id FROM sys_memory_link "
            "WHERE global_memory_id = %s)",
            (c.RELATION_LOCAL, int(global_id)),
        )
        cur.execute(
            "DELETE FROM sys_memory_link WHERE global_memory_id = %s",
            (int(global_id),),
        )


# --------------------------------------------------------------------------- #
# 来源链与支持人数
# --------------------------------------------------------------------------- #


def link_user_memory(
    conn, *, global_id: int, user_memory_id: int, user_id: int
) -> None:
    from app import system_sql

    sql = system_sql.insert_ignore_sql(
        getattr(conn, "driver", "mysql"),
        "sys_memory_link",
        ["global_memory_id", "user_memory_id", "user_id"],
        ["%s", "%s", "%s"],
    )
    with conn.cursor() as cur:
        cur.execute(
            sql,
            (int(global_id), int(user_memory_id), int(user_id)),
        )
    conn.commit()


def clear_links_for_global(conn, *, global_id: int) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "DELETE FROM sys_memory_link WHERE global_memory_id = %s",
            (int(global_id),),
        )
    conn.commit()


def recompute_support(
    conn, *, global_id: int, domain_id: int
) -> tuple[int, int]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT COUNT(DISTINCT l.user_id) AS n FROM sys_memory_link l "
            "JOIN sys_memory_user m ON m.id = l.user_memory_id "
            "JOIN sys_user u ON u.id = l.user_id "
            "JOIN sys_user_domain_perm p ON p.user_id = l.user_id "
            " AND p.domain_id = %s "
            "WHERE l.global_memory_id = %s AND m.status = %s "
            "AND u.status = 1 AND p.status = 1",
            (int(domain_id), int(global_id), c.STATUS_ACTIVE),
        )
        total = int((cur.fetchone() or {}).get("n") or 0)
        cur.execute(
            "SELECT COUNT(DISTINCT l.user_id) AS n FROM sys_memory_link l "
            "JOIN sys_memory_user m ON m.id = l.user_memory_id "
            "JOIN sys_user u ON u.id = l.user_id "
            "JOIN sys_user_domain_perm p ON p.user_id = l.user_id "
            " AND p.domain_id = %s "
            "WHERE l.global_memory_id = %s AND m.status = %s "
            "AND m.source = %s AND u.status = 1 AND p.status = 1",
            (int(domain_id), int(global_id), c.STATUS_ACTIVE, c.SOURCE_USER),
        )
        explicit = int((cur.fetchone() or {}).get("n") or 0)
    return total, explicit


def load_injection_rows(
    conn, *, user_id: int, domain_id: int
) -> tuple[list[dict], list[dict]]:
    """运行时的用户记忆 + 未被用户覆盖的全局记忆。"""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, memory_key, title, content, category, source, relation, "
            "global_memory_id FROM sys_memory_user "
            "WHERE user_id = %s AND domain_id = %s AND status = %s "
            "ORDER BY updated_at DESC, id DESC",
            (int(user_id), int(domain_id), c.STATUS_ACTIVE),
        )
        user_rows = cur.fetchall() or []
        cur.execute(
            "SELECT g.id, g.memory_key, g.title, g.content, g.category, "
            "g.supporting_user_count FROM sys_memory_global g "
            "WHERE g.domain_id = %s AND g.status = %s "
            "AND NOT EXISTS (SELECT 1 FROM sys_memory_user m "
            "  JOIN sys_memory_link l ON l.user_memory_id = m.id "
            "  WHERE m.user_id = %s AND m.domain_id = %s AND m.status = %s "
            "  AND l.global_memory_id = g.id) "
            "ORDER BY g.supporting_user_count DESC, g.id",
            (int(domain_id), c.STATUS_ACTIVE, int(user_id), int(domain_id),
             c.STATUS_ACTIVE),
        )
        global_rows = cur.fetchall() or []
    return user_rows, global_rows


# --------------------------------------------------------------------------- #
# 整理运行与租约
# --------------------------------------------------------------------------- #


def create_run(
    conn,
    *,
    run_type: str,
    triggered_by: int | None = None,
    scope_domain_id: int | None = None,
    scope_user_id: int | None = None,
    status: str = c.RUN_PENDING,
) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO sys_memory_run "
            "(run_type, triggered_by, scope_domain_id, scope_user_id, status) "
            "VALUES (%s, %s, %s, %s, %s)",
            (run_type, triggered_by, scope_domain_id, scope_user_id, status),
        )
        run_id = cur.lastrowid
    conn.commit()
    return int(run_id)


def mark_run_running(conn, *, run_id: int) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_memory_run SET status = %s, started_at = NOW(), "
            "heartbeat_at = NOW() WHERE id = %s",
            (c.RUN_RUNNING, int(run_id)),
        )
    conn.commit()


def heartbeat_run(conn, *, run_id: int) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_memory_run SET heartbeat_at = NOW() WHERE id = %s",
            (int(run_id),),
        )
    conn.commit()


def finish_run(
    conn,
    *,
    run_id: int,
    status: str,
    stats: dict | None = None,
    error: str | None = None,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_memory_run SET status = %s, stats_json = %s, "
            "error_message = %s, finished_at = NOW(), heartbeat_at = NOW() "
            "WHERE id = %s",
            (
                status, _json_dump(stats or {}),
                (error or None) and str(error)[:500], int(run_id),
            ),
        )
    conn.commit()


def fail_stale_runs(conn, *, stale_seconds: int) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_memory_run SET status = %s, "
            "error_message = %s, finished_at = NOW() "
            "WHERE status = %s AND (heartbeat_at IS NULL OR "
            "heartbeat_at < DATE_SUB(NOW(), INTERVAL %s SECOND))",
            (c.RUN_FAILED, "整理进程中断，已自动结束", c.RUN_RUNNING,
             int(stale_seconds)),
        )
        changed = cur.rowcount
    conn.commit()
    return int(changed or 0)


def list_runs(conn, *, limit: int = 20) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, run_type, triggered_by, scope_domain_id, scope_user_id, "
            "status, stats_json, error_message, started_at, heartbeat_at, "
            "finished_at, created_at FROM sys_memory_run "
            "ORDER BY id DESC LIMIT %s",
            (int(limit),),
        )
        return cur.fetchall() or []


def acquire_lease(conn, *, owner: str, seconds: int) -> bool:
    from app import system_sql

    sql = system_sql.insert_ignore_sql(
        getattr(conn, "driver", "mysql"),
        "sys_memory_lease",
        ["lock_name", "owner", "lease_until"],
        ["%s", "%s", "DATE_ADD(NOW(), INTERVAL %s SECOND)"],
    )
    with conn.cursor() as cur:
        cur.execute(
            sql,
            (LOCK_NAME, owner, int(seconds)),
        )
        inserted = cur.rowcount > 0
        if not inserted:
            # 只在自己持有或租约过期时续租；不能抢占他人有效租约。
            cur.execute(
                "UPDATE sys_memory_lease SET owner = %s, "
                "lease_until = DATE_ADD(NOW(), INTERVAL %s SECOND) "
                "WHERE lock_name = %s AND (lease_until < NOW() OR owner = %s)",
                (owner, int(seconds), LOCK_NAME, owner),
            )
    conn.commit()
    if inserted:
        return True
    # rowcount 在「值未变化」时可能为 0，以租约归属为准确认。
    return lease_owner(conn) == owner


def renew_lease(conn, *, owner: str, seconds: int) -> bool:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_memory_lease SET lease_until = "
            "DATE_ADD(NOW(), INTERVAL %s SECOND) "
            "WHERE lock_name = %s AND owner = %s",
            (int(seconds), LOCK_NAME, owner),
        )
        changed = cur.rowcount
    conn.commit()
    return bool(changed)


def release_lease(conn, *, owner: str) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "DELETE FROM sys_memory_lease WHERE lock_name = %s AND owner = %s",
            (LOCK_NAME, owner),
        )
    conn.commit()


def lease_owner(conn) -> str | None:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT owner FROM sys_memory_lease "
            "WHERE lock_name = %s AND lease_until >= NOW()",
            (LOCK_NAME,),
        )
        row = cur.fetchone()
    return row.get("owner") if row else None


def run_events(conn, *, run_id: int) -> dict | None:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, run_type, status, stats_json, error_message, "
            "started_at, finished_at FROM sys_memory_run WHERE id = %s",
            (int(run_id),),
        )
        return cur.fetchone()
