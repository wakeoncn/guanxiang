"""管理工作台聚合（G2-1）。

约束 6：**看板只用真实数据**——这里每个数字都是一条 COUNT/聚合 SQL 的结果，
没有常量、没有 mock、没有「示例数据」。空库就返回 0，前端据 0/空列表显示
「暂无数据」（而不是拿假数字填充）。

按角色裁剪待办：数据管理员看不到审批待办（它无权处理），
业务管理员看不到上传待办——避免工作台上堆着点不动的入口。
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta

from app.approval.service import enrich_applies
from app.authz import APPROVAL_ROLES, INGEST_ROLES

logger = logging.getLogger(__name__)

# 趋势窗口上限（防超长区间把库拖慢）与待办条数
MAX_TREND_DAYS = 90
TODO_LIMIT = 5


def _count(conn, sql: str, params=None) -> int:
    """单值计数（无数据 → 0，绝不返回 None 让前端显示成空）。"""
    with conn.cursor() as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
    if not row:
        return 0
    value = next(iter(row.values())) if isinstance(row, dict) else row[0]
    return int(value or 0)


def load_summary(conn) -> dict:
    """工作台指标卡：全部为实时聚合值。"""
    return {
        "users": _count(
            conn, "SELECT COUNT(*) AS c FROM sys_user WHERE status = 1"
        ),
        "domains": _count(
            conn, "SELECT COUNT(*) AS c FROM sys_data_domain WHERE status = 1"
        ),
        "tables": _count(
            conn, "SELECT COUNT(*) AS c FROM sys_table_meta WHERE enabled = 1"
        ),
        # 生效中的密钥：未吊销且未过期（过期即失效，不该算进「在用」）
        "api_keys": _count(
            conn,
            "SELECT COUNT(*) AS c FROM sys_api_key"
            " WHERE status = 1 AND (expires_at IS NULL OR expires_at > NOW())",
        ),
        "uploads_7d": _count(
            conn,
            "SELECT COUNT(*) AS c FROM sys_upload"
            " WHERE created_at >= DATE_SUB(NOW(), INTERVAL 7 DAY)",
        ),
        "queries_7d": _count(
            conn,
            "SELECT COUNT(*) AS c FROM sys_audit_log"
            " WHERE created_at >= DATE_SUB(NOW(), INTERVAL 7 DAY)",
        ),
        "pending_approvals": _count(
            conn, "SELECT COUNT(*) AS c FROM sys_apply WHERE status = 'pending'"
        ),
    }


def _as_date(value) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            logger.warning("审计趋势日期无法解析：%s", value)
    return None


def load_trend(conn, days: int = 7) -> dict:
    """近 N 日查询趋势（缺日补 0，保证图表日期轴连续）。"""
    span = max(1, min(int(days), MAX_TREND_DAYS))
    today = date.today()
    start = today - timedelta(days=span - 1)
    sql = (
        "SELECT DATE(created_at) AS d, COUNT(*) AS c FROM sys_audit_log"
        " WHERE created_at >= DATE_SUB(CURDATE(), INTERVAL %s DAY)"
        " GROUP BY DATE(created_at)"
    )
    with conn.cursor() as cur:
        cur.execute(sql, (span - 1,))
        rows = cur.fetchall()

    buckets: dict[date, int] = {}
    for row in rows:
        day = _as_date(row.get("d"))
        if day is None or day < start or day > today:
            # 窗口外的行（时钟/时区偏差）不污染趋势
            continue
        buckets[day] = buckets.get(day, 0) + int(row.get("c") or 0)

    return {
        "days": span,
        "points": [
            {
                "date": (start + timedelta(days=offset)).isoformat(),
                "count": buckets.get(start + timedelta(days=offset), 0),
            }
            for offset in range(span)
        ],
    }


def load_todos(conn, role: str | None) -> dict:
    """待办：待审批申请 / 待确认上传 / 失败上传（按角色裁剪）。"""
    todos = {"pending_approvals": [], "pending_uploads": [], "failed_uploads": []}

    if role in APPROVAL_ROLES:
        # 与审批中心用同一个 enrich_applies：工作台与收件箱对同一条申请
        # 必须显示同一个名字，两处各翻译一次必然漂移
        todos["pending_approvals"] = enrich_applies(
            conn,
            _fetch(
                conn,
                "SELECT id, apply_no, user_id, apply_type, target, apply_time"
                " FROM sys_apply WHERE status = 'pending' ORDER BY id DESC LIMIT %s",
                (TODO_LIMIT,),
            ),
        )

    if role in INGEST_ROLES:
        todos["pending_uploads"] = _fetch(
            conn,
            "SELECT id, upload_no, file_name, target_table, status, total_rows,"
            " fail_rows, created_at FROM sys_upload"
            " WHERE status = 'confirming' ORDER BY id DESC LIMIT %s",
            (TODO_LIMIT,),
        )
        todos["failed_uploads"] = _fetch(
            conn,
            "SELECT id, upload_no, file_name, target_table, status, total_rows,"
            " fail_rows, created_at FROM sys_upload"
            " WHERE status IN ('failed', 'partial') ORDER BY id DESC LIMIT %s",
            (TODO_LIMIT,),
        )
    return todos


def _fetch(conn, sql: str, params) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return list(cur.fetchall())
