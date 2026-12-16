"""Web 线程/任务存储。

两条硬约束：
  - **归属在 SQL 层兜底**：所有读/写都带 `user_id`，越权只会得到空结果，
    不依赖接口层先查一次再判断；
  - **状态流转原子化**：领取任务用 `UPDATE ... WHERE status = 'pending'`，
    不「先查再改」；心跳与超时回收也只在 running 上生效。

只存报告片段与图表/SQL 规格，不存完整 HTML、完整结果行、密钥或连接串。
"""

from __future__ import annotations

import json
from typing import Any

from app.web_agent import depths


def _dumps(value: Any) -> str | None:
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False)


def create_thread(
    conn,
    *,
    user_id: int,
    domain_id: int,
    title: str,
    domain_ids: list[int] | None = None,
    depth: str = depths.DEFAULT_DEPTH,
) -> int:
    """建线程；`domain_id` 是主域，`domain_ids` 是完整的（去重保序）列表。

    `domain_ids` 为 None 时写 NULL，保持旧调用方的行为；否则把主域放在首位。
    `depth` 是线程默认思考深度，追问未显式改档时沿用。
    """
    ordered = _ordered_domain_ids(domain_id, domain_ids)
    raw = _dumps(ordered) if domain_ids is not None else None
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO sys_web_thread "
            "(user_id, domain_id, domain_ids_json, title, depth) "
            "VALUES (%s, %s, %s, %s, %s)",
            (int(user_id), int(domain_id), raw, title[:200], depth),
        )
        thread_id = cur.lastrowid
    conn.commit()
    return int(thread_id)


def thread_domain_ids(row: dict) -> list[int]:
    """线程覆盖的数据域：主域在首位，去重保序；NULL/非法 JSON 回退主域。"""
    primary = int(row.get("domain_id") or 0)
    ordered: list[int] = [primary] if primary > 0 else []
    raw = row.get("domain_ids_json")
    if raw:
        data = raw
        if not isinstance(data, (list, tuple)):
            try:
                data = json.loads(raw)
            except (TypeError, ValueError):
                data = []
        if isinstance(data, list):
            for item in data:
                try:
                    value = int(item)
                except (TypeError, ValueError):
                    continue
                if value > 0 and value not in ordered:
                    ordered.append(value)
    return ordered


def _ordered_domain_ids(primary: int, domain_ids: list[int] | None) -> list[int]:
    ordered: list[int] = [int(primary)]
    for value in domain_ids or []:
        item = int(value)
        if item not in ordered:
            ordered.append(item)
    return ordered


def thread_depth(row: dict, domain_count: int) -> str:
    """线程默认档；旧行/脏值回退到按域数自动取档。"""
    return depths.load_depth(row.get("depth"), domain_count=domain_count).key


def set_thread_depth(conn, *, thread_id: int, user_id: int, depth: str) -> bool:
    """追问显式改档时更新线程默认档；归属仍在 SQL 层兜底。"""
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_web_thread SET depth = %s WHERE id = %s AND user_id = %s",
            (depth, int(thread_id), int(user_id)),
        )
        changed = cur.rowcount
    conn.commit()
    return changed > 0


def get_thread(conn, *, thread_id: int, user_id: int) -> dict | None:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, user_id, domain_id, domain_ids_json, title, ask_count, "
            "depth, last_ask_at, created_at, updated_at FROM sys_web_thread "
            "WHERE id = %s AND user_id = %s",
            (int(thread_id), int(user_id)),
        )
        return cur.fetchone()


def list_threads(conn, *, user_id: int, limit: int = 50) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, domain_id, domain_ids_json, title, ask_count, depth, "
            "last_ask_at, created_at, updated_at FROM sys_web_thread WHERE user_id = %s "
            "ORDER BY updated_at DESC LIMIT %s",
            (int(user_id), int(limit)),
        )
        return cur.fetchall() or []


def delete_thread(conn, *, thread_id: int, user_id: int) -> bool:
    with conn.cursor() as cur:
        cur.execute(
            "DELETE FROM sys_web_ask WHERE thread_id = %s AND thread_id IN "
            "(SELECT id FROM sys_web_thread WHERE id = %s AND user_id = %s)",
            (int(thread_id), int(thread_id), int(user_id)),
        )
        cur.execute(
            "DELETE FROM sys_web_thread WHERE id = %s AND user_id = %s",
            (int(thread_id), int(user_id)),
        )
        deleted = cur.rowcount > 0
    conn.commit()
    return deleted


def create_ask(
    conn,
    *,
    thread_id: int,
    user_id: int,
    question: str,
    depth: str = depths.DEFAULT_DEPTH,
) -> dict:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT COALESCE(MAX(seq), 0) + 1 AS seq FROM sys_web_ask WHERE thread_id = %s",
            (int(thread_id),),
        )
        row = cur.fetchone() or {}
        seq = int(row.get("seq") or 1)
        cur.execute(
            "INSERT INTO sys_web_ask (thread_id, user_id, seq, question, depth) "
            "VALUES (%s, %s, %s, %s, %s)",
            (int(thread_id), int(user_id), seq, question[:2000], depth),
        )
        ask_id = cur.lastrowid
        cur.execute(
            "UPDATE sys_web_thread SET ask_count = ask_count + 1, last_ask_at = NOW() "
            "WHERE id = %s AND user_id = %s",
            (int(thread_id), int(user_id)),
        )
    conn.commit()
    return {"id": int(ask_id), "seq": seq}


def get_ask(conn, *, ask_id: int, user_id: int) -> dict | None:
    """任务元数据（不含 report_fragment：报告单独按需取）。"""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, thread_id, user_id, seq, question, depth, status, stage, answer_md, "
            "charts_json, steps_json, warnings_json, error_message, report_ready, "
            "cost_ms, prompt_tokens, completion_tokens, created_at, started_at, finished_at "
            "FROM sys_web_ask WHERE id = %s AND user_id = %s",
            (int(ask_id), int(user_id)),
        )
        return cur.fetchone()


def get_ask_report(conn, *, ask_id: int, user_id: int) -> dict | None:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, user_id, question, status, report_fragment, report_ready, "
            "created_at, finished_at FROM sys_web_ask "
            "WHERE id = %s AND user_id = %s AND report_ready = 1",
            (int(ask_id), int(user_id)),
        )
        return cur.fetchone()


def list_asks(conn, *, thread_id: int, user_id: int) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT a.id, a.seq, a.question, a.depth, a.status, a.stage, a.report_ready, "
            "a.created_at, a.finished_at FROM sys_web_ask a "
            "JOIN sys_web_thread t ON t.id = a.thread_id "
            "WHERE a.thread_id = %s AND t.user_id = %s ORDER BY a.seq",
            (int(thread_id), int(user_id)),
        )
        return cur.fetchall() or []


def has_active_ask(conn, *, thread_id: int) -> bool:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) AS n FROM sys_web_ask "
            "WHERE thread_id = %s AND status IN ('pending', 'running')",
            (int(thread_id),),
        )
        row = cur.fetchone() or {}
    return int(row.get("n") or 0) > 0


def claim_ask(conn, *, ask_id: int) -> bool:
    """原子领取：只有 pending 能被改成 running；重复领取返回 False。"""
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_web_ask SET status = 'running', stage = 'planning', "
            "started_at = COALESCE(started_at, NOW()), heartbeat_at = NOW() "
            "WHERE id = %s AND status = 'pending'",
            (int(ask_id),),
        )
        claimed = cur.rowcount == 1
    conn.commit()
    return claimed


def update_stage(conn, *, ask_id: int, stage: str) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_web_ask SET stage = %s, heartbeat_at = NOW() "
            "WHERE id = %s AND status = 'running'",
            (stage, int(ask_id)),
        )
    conn.commit()


def update_progress(
    conn,
    *,
    ask_id: int,
    steps: list[dict] | None = None,
    answer_md: str | None = None,
    stage: str | None = None,
) -> None:
    """把运行中的步骤与半成品结论落库（前端断线重连后的兜底快照）。

    只更新 running：任务已被判失败/完成时，迟到的进度不能把它拉回半成品。
    """
    sets = ["heartbeat_at = NOW()"]
    params: list[Any] = []
    if steps is not None:
        sets.append("steps_json = %s")
        params.append(_dumps(steps))
    if answer_md is not None:
        sets.append("answer_md = %s")
        params.append(answer_md[:65535])
    if stage is not None:
        sets.append("stage = %s")
        params.append(stage)
    params.append(int(ask_id))
    with conn.cursor() as cur:
        cur.execute(
            f"UPDATE sys_web_ask SET {', '.join(sets)} "
            "WHERE id = %s AND status = 'running'",
            tuple(params),
        )
    conn.commit()


def reset_failed_ask(conn, *, ask_id: int, user_id: int) -> bool:
    """手动重试：failed → pending，清掉上一轮的全部产物。

    原子条件同时锁住「failed」与「本人」，避免并发点击重复入队或越权重跑。
    """
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_web_ask SET status = 'pending', stage = NULL, "
            "answer_md = NULL, charts_json = NULL, steps_json = NULL, "
            "context_json = NULL, report_fragment = NULL, warnings_json = NULL, "
            "error_message = NULL, report_ready = 0, cost_ms = NULL, "
            "prompt_tokens = NULL, completion_tokens = NULL, "
            "started_at = NULL, heartbeat_at = NULL, finished_at = NULL "
            "WHERE id = %s AND user_id = %s AND status = 'failed'",
            (int(ask_id), int(user_id)),
        )
        reset = cur.rowcount == 1
    conn.commit()
    return reset


def reset_for_layout(conn, *, ask_id: int, user_id: int) -> bool:
    """只重做版式：done + 简化版式告警 → running/reporting。

    分析结果（结论、图表、步骤）原样保留，只重跑第二次大模型调用。
    """
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_web_ask SET status = 'running', stage = 'reporting', "
            "report_ready = 0, error_message = NULL, heartbeat_at = NOW() "
            "WHERE id = %s AND user_id = %s AND status = 'done' "
            "AND warnings_json LIKE %s",
            (int(ask_id), int(user_id), "%LAYOUT_FALLBACK%"),
        )
        reset = cur.rowcount == 1
    conn.commit()
    return reset


def update_report(
    conn, *, ask_id: int, fragment: str, warnings: list[dict] | None
) -> None:
    """版式重跑完成：只换片段与告警，不动结论与图表。"""
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_web_ask SET status = 'done', stage = 'done', "
            "report_fragment = %s, warnings_json = %s, report_ready = 1, "
            "finished_at = NOW(), heartbeat_at = NOW() WHERE id = %s",
            (fragment, _dumps(warnings), int(ask_id)),
        )
    conn.commit()


def heartbeat(conn, *, ask_id: int) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_web_ask SET heartbeat_at = NOW() "
            "WHERE id = %s AND status = 'running'",
            (int(ask_id),),
        )
    conn.commit()


def finish_ask(
    conn,
    *,
    ask_id: int,
    answer_md: str,
    charts: list[dict] | None,
    steps: list[dict] | None,
    context: list[dict] | None,
    report_fragment: str,
    warnings: list[str] | None,
    cost_ms: int,
    prompt_tokens: int,
    completion_tokens: int,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_web_ask SET status = 'done', stage = 'done', "
            "answer_md = %s, charts_json = %s, steps_json = %s, context_json = %s, "
            "report_fragment = %s, warnings_json = %s, report_ready = 1, "
            "cost_ms = %s, prompt_tokens = %s, completion_tokens = %s, "
            "finished_at = NOW(), heartbeat_at = NOW() WHERE id = %s",
            (
                answer_md,
                _dumps(charts),
                _dumps(steps),
                _dumps(context),
                report_fragment,
                _dumps(warnings),
                int(cost_ms),
                int(prompt_tokens),
                int(completion_tokens),
                int(ask_id),
            ),
        )
    conn.commit()


def fail_ask(
    conn,
    *,
    ask_id: int,
    message: str,
    answer_md: str | None = None,
    charts: list[dict] | None = None,
    steps: list[dict] | None = None,
    warnings: list[str] | None = None,
    cost_ms: int | None = None,
    prompt_tokens: int | None = None,
    completion_tokens: int | None = None,
) -> None:
    """失败也要落 finished_at；error_message 只存面向用户的中文短句。"""
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_web_ask SET status = 'failed', stage = 'failed', "
            "error_message = %s, answer_md = %s, charts_json = %s, steps_json = %s, "
            "warnings_json = %s, cost_ms = %s, prompt_tokens = %s, completion_tokens = %s, "
            "finished_at = NOW(), heartbeat_at = NOW() WHERE id = %s",
            (
                (message or "分析失败，请稍后重试")[:500],
                answer_md,
                _dumps(charts),
                _dumps(steps),
                _dumps(warnings),
                cost_ms,
                prompt_tokens,
                completion_tokens,
                int(ask_id),
            ),
        )
    conn.commit()


def fail_stale(conn, *, stale_seconds: int = 600) -> int:
    """回收没有心跳的 pending/running（进程崩溃、重启、线程池耗尽）。"""
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_web_ask SET status = 'failed', stage = 'failed', "
            "error_message = '任务超时，请重新提问', finished_at = NOW() "
            "WHERE status IN ('pending', 'running') "
            "AND COALESCE(heartbeat_at, created_at) < "
            "DATE_SUB(NOW(), INTERVAL %s SECOND)",
            (int(stale_seconds),),
        )
        recovered = cur.rowcount
    conn.commit()
    return int(recovered or 0)


def count_active_asks(conn, *, user_id: int | None = None) -> int:
    sql = "SELECT COUNT(*) AS n FROM sys_web_ask WHERE status IN ('pending', 'running')"
    params: tuple = ()
    if user_id is not None:
        sql += " AND user_id = %s"
        params = (int(user_id),)
    with conn.cursor() as cur:
        cur.execute(sql, params)
        row = cur.fetchone() or {}
    return int(row.get("n") or 0)


def count_today_asks(conn, *, user_id: int) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) AS n FROM sys_web_ask "
            "WHERE user_id = %s AND created_at >= CURDATE()",
            (int(user_id),),
        )
        row = cur.fetchone() or {}
    return int(row.get("n") or 0)
