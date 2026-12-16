"""查询审计日志（P7）。

sys_audit_log 记录每次问数：user_id / question / sql_text / result_rows / cost_ms。
审计写入必须 fail-safe：即使审计失败也不影响问数主流程（只记日志并吞掉异常）。
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def record_query(
    conn,
    *,
    user_id: int,
    question: str,
    sql_text: str | None = None,
    result_rows: int = 0,
    cost_ms: int = 0,
    session_id: int | None = None,
    api_key_id: int | None = None,
) -> bool:
    """向 sys_audit_log 写入一条查询审计记录；失败仅记日志并返回 False，不向上抛。"""
    sql = (
        "INSERT INTO sys_audit_log"
        " (user_id, api_key_id, session_id, question, sql_text, result_rows, cost_ms)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s)"
    )
    try:
        with conn.cursor() as cur:
            cur.execute(
                sql,
                (
                    user_id, api_key_id, session_id, question, sql_text,
                    result_rows, cost_ms,
                ),
            )
        conn.commit()
        return True
    except Exception:  # noqa: BLE001 —— 审计失败不影响主流程
        logger.exception("写入查询审计日志失败")
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
        return False
