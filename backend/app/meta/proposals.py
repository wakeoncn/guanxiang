"""元数据提案的读写（G3-2b）。

这一层管「提案本身」，不管「提案生效」——生效在 apply.py。分开的理由很实际：
编辑与驳回只碰 `sys_meta_proposal` 一张表，而生效会改语义层（表元数据/字段/
指标/同义词/表关系）并可能建表。把两者混在一个模块里，读代码的人很难确认
「到底哪一步才会让 AI 的结果影响问数」。

**未审批的提案对问数链路零影响**：本模块只写 sys_meta_proposal。
"""

from __future__ import annotations

import json
import logging

import pymysql

from app.meta import (
    KIND_TABLE_SEMANTICS,
    LOW_CONFIDENCE_THRESHOLD,
    STATUS_APPROVED,
    STATUS_PENDING,
    STATUS_REJECTED,
    MetaConflictError,
    MetaNotFoundError,
    kind_name,
    status_name,
)

logger = logging.getLogger(__name__)

MAX_LIST = 200
MAX_REJECT_REASON = 500

# 对外可见的列。payload / edited_payload 落库是 JSON 文本，读出来还原成对象。
_COLUMNS = (
    "id, job_id, kind, datasource_id, domain_id, target_table, payload,"
    " edited_payload, confidence, low_confidence, status, reject_reason,"
    " reviewed_by, reviewed_at, applied_at, created_at, updated_at"
)


def _loads(raw) -> dict:
    """payload 落库是 JSON 文本；解析失败不抛（读不出来是显示问题，不是 500）。"""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, (str, bytes, bytearray)) and raw:
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            return {"raw": str(raw)}
        return data if isinstance(data, dict) else {"raw": data}
    return {}


def effective_payload(row: dict) -> dict:
    """生效时该用哪一份：管理员编辑过就用编辑版。

    人的判断高于模型——这是本模块唯一一条「谁说了算」的规则，
    所以它只写一次，apply 与界面都从这里取。
    """
    edited = row.get("edited_payload")
    if edited:
        return _loads(edited)
    return _loads(row.get("payload"))


def to_public(row: dict) -> dict:
    """行 → 接口结构（补中文名、还原 JSON、标出「人改过」）。"""
    item = dict(row)
    item["payload"] = _loads(item.get("payload"))
    item["edited_payload"] = _loads(item.get("edited_payload")) if item.get("edited_payload") else None
    item["edited"] = bool(row.get("edited_payload"))
    item["kind_name"] = kind_name(item.get("kind"))
    item["status_name"] = status_name(item.get("status"))
    item["low_confidence"] = int(item.get("low_confidence") or 0)
    item["confidence"] = None if item.get("confidence") is None else float(item["confidence"])
    return item


def _fetch(conn, proposal_id: int) -> dict:
    sql = f"SELECT {_COLUMNS} FROM sys_meta_proposal WHERE id = %s"
    with conn.cursor() as cur:
        cur.execute(sql, (int(proposal_id),))
        row = cur.fetchone()
    if not row:
        raise MetaNotFoundError("提案不存在")
    return dict(row)


def get_proposal(conn, proposal_id: int) -> dict:
    return to_public(_fetch(conn, proposal_id))


def list_proposals(
    conn,
    *,
    status: str | None = None,
    kind: str | None = None,
    datasource_id: int | None = None,
    job_id: int | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict:
    """提案清单。默认按「待审批优先、新的在前」排——这一页是待办，不是档案。"""
    clauses: list[str] = []
    params: list = []
    if status:
        clauses.append("status = %s")
        params.append(str(status))
    if kind:
        clauses.append("kind = %s")
        params.append(str(kind))
    if datasource_id is not None:
        clauses.append("datasource_id = %s")
        params.append(int(datasource_id))
    if job_id is not None:
        clauses.append("job_id = %s")
        params.append(int(job_id))
    where = "".join(f" AND {c}" for c in clauses)

    try:
        size = max(1, min(int(limit), MAX_LIST))
    except (TypeError, ValueError):
        size = 50
    try:
        skip = max(0, int(offset))
    except (TypeError, ValueError):
        skip = 0

    sql = (
        f"SELECT {_COLUMNS} FROM sys_meta_proposal WHERE 1 = 1{where}"
        " ORDER BY (status = 'pending') DESC, id DESC LIMIT %s OFFSET %s"
    )
    with conn.cursor() as cur:
        cur.execute(sql, [*params, size, skip])
        rows = cur.fetchall() or []
    count_sql = f"SELECT COUNT(*) AS total FROM sys_meta_proposal WHERE 1 = 1{where}"
    with conn.cursor() as cur:
        cur.execute(count_sql, params)
        total_row = cur.fetchone()
    total = 0
    if total_row:
        total = int(total_row.get("total") or 0)
    return {
        "items": [to_public(dict(r)) for r in rows],
        "total": total,
        "limit": size,
        "offset": skip,
    }


def create_proposal(
    conn,
    *,
    kind: str,
    target_table: str,
    payload: dict,
    job_id: int | None = None,
    datasource_id: int | None = None,
    domain_id: int | None = None,
    confidence: float | None = None,
) -> dict | None:
    """落一条 pending 提案。

    同一任务对同一张表同一种提案已存在 → 返回 None（**跳过，不是报错**）：
    重复跑一次提取任务是很正常的操作，不该因此堆出一串一模一样的待办。
    唯一键与这里的预检是两道：预检挡常规路径，唯一键挡并发。
    """
    low = 1 if (confidence is not None and confidence < LOW_CONFIDENCE_THRESHOLD) else 0
    sql = (
        "INSERT INTO sys_meta_proposal"
        " (job_id, kind, datasource_id, domain_id, target_table, payload,"
        "  confidence, low_confidence, status)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
    )
    params = (
        job_id, kind, datasource_id, domain_id, str(target_table),
        json.dumps(payload, ensure_ascii=False, default=str),
        confidence, low, STATUS_PENDING,
    )
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            new_id = cur.lastrowid
        conn.commit()
    except pymysql.err.IntegrityError:
        conn.rollback()
        logger.info("提案已存在，跳过：kind=%s table=%s", kind, target_table)
        return None
    return get_proposal(conn, int(new_id))


def edit_proposal(conn, proposal_id: int, payload: dict) -> dict:
    """管理员改提案。只在 pending 时可改——已采纳的提案改了不会生效，
    允许改只会让人以为改动生效了。"""
    row = _fetch(conn, proposal_id)
    if row.get("status") != STATUS_PENDING:
        raise MetaConflictError(
            f"提案已是「{status_name(row.get('status'))}」，不能再修改"
            "（要改请驳回后重新提取）"
        )
    if not isinstance(payload, dict) or not payload:
        raise MetaConflictError("提案内容不能为空")
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_meta_proposal SET edited_payload = %s WHERE id = %s",
            (json.dumps(payload, ensure_ascii=False, default=str), int(proposal_id)),
        )
    conn.commit()
    return get_proposal(conn, proposal_id)


def reject_proposal(conn, proposal_id: int, *, reviewer_id: int, reason: str) -> dict:
    """驳回。理由必填：三个月后回头看「为什么没要这张表」，只有理由能回答。"""
    row = _fetch(conn, proposal_id)
    if row.get("status") != STATUS_PENDING:
        raise MetaConflictError(f"提案已是「{status_name(row.get('status'))}」，不能重复处理")
    text = (reason or "").strip()
    if not text:
        raise MetaConflictError("驳回必须写明理由")
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_meta_proposal"
            " SET status = %s, reject_reason = %s, reviewed_by = %s, reviewed_at = NOW()"
            " WHERE id = %s",
            (STATUS_REJECTED, text[:MAX_REJECT_REASON], int(reviewer_id), int(proposal_id)),
        )
    conn.commit()
    return get_proposal(conn, proposal_id)


def count_by_status(conn, *, datasource_id: int | None = None) -> dict:
    """按状态计数（工作台与页面角标用）。"""
    sql = "SELECT status, COUNT(*) AS n FROM sys_meta_proposal"
    params: list = []
    if datasource_id is not None:
        sql += " WHERE datasource_id = %s"
        params.append(int(datasource_id))
    sql += " GROUP BY status"
    with conn.cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall() or []
    counts = {STATUS_PENDING: 0, STATUS_APPROVED: 0, STATUS_REJECTED: 0}
    for row in rows:
        counts[str(row.get("status"))] = int(row.get("n") or 0)
    return counts


def mark_approved(conn, proposal_id: int, *, reviewer_id: int) -> None:
    """把提案置为已采纳并记生效时间。由 apply.py 在生效成功后调用（同事务）。"""
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_meta_proposal"
            " SET status = %s, reviewed_by = %s, reviewed_at = NOW(), applied_at = NOW()"
            " WHERE id = %s",
            (STATUS_APPROVED, int(reviewer_id), int(proposal_id)),
        )


__all__ = [
    "KIND_TABLE_SEMANTICS",
    "count_by_status",
    "create_proposal",
    "edit_proposal",
    "effective_payload",
    "get_proposal",
    "list_proposals",
    "mark_approved",
    "reject_proposal",
    "to_public",
]
