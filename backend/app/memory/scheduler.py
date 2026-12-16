"""业务记忆整理调度：租约互斥、预算、失败重试与运行记录。

整理任务跑在 FastAPI 进程内：后台 `asyncio` 循环用 `asyncio.to_thread` 调用
同步函数，每次运行自开独立连接。多进程部署靠 `sys_memory_lease` 互斥，
手动触发与定时触发共用同一把租约。日志只写 id/计数/异常类型，不写记忆正文。
"""

from __future__ import annotations

import asyncio
import logging
import os
import socket
import uuid

import config
from app.db import connect_sys

from . import constants as c
from . import consolidate, distill, store
from .errors import MemoryConflict, MemoryDisabled

logger = logging.getLogger(__name__)

_task: asyncio.Task | None = None


def _owner() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"


def _empty_stats() -> dict:
    return {
        "distill": {
            "users": 0,
            "created": 0,
            "updated": 0,
            "skipped": 0,
            "requeued": 0,
            "failed": 0,
        },
        "consolidate": {
            "domains": 0,
            "failed": 0,
        },
        "llm_calls": 0,
    }


def _add_stats(target: dict, extra: dict) -> None:
    """把提炼/汇总的计数并入运行统计（只累加数值，忽略正文类字段）。"""
    for key, value in (extra or {}).items():
        if isinstance(value, dict):
            _add_stats(target.setdefault(key, {}), value)
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            target[key] = target.get(key, 0) + value


def _touch(conn, *, run_id: int, owner: str) -> None:
    """处理完一组后刷新心跳并续租；租约丢失说明别的进程接手，立即停止。"""
    store.heartbeat_run(conn, run_id=run_id)
    if not store.renew_lease(conn, owner=owner, seconds=config.MEMORY_LEASE_SECONDS):
        raise MemoryConflict("整理任务租约已失效")


def _distill_phase(
    conn,
    *,
    run_id: int,
    owner: str,
    client,
    stats: dict,
    domain_id: int | None,
    user_id: int | None,
    calls: int,
) -> tuple[int, bool, int]:
    """处理待提炼的用户/域分组，返回 (调用次数, 是否因预算中断, 失败数)。"""
    failures = 0
    budget = int(config.MEMORY_MAX_CALLS_PER_RUN)
    groups = store.pending_observation_groups(
        conn, limit=int(config.MEMORY_MAX_USERS_PER_RUN)
    )
    for group in groups:
        group_domain = int(group["domain_id"])
        group_user = int(group["user_id"])
        if domain_id is not None and group_domain != int(domain_id):
            continue
        if user_id is not None and group_user != int(user_id):
            continue
        if calls >= budget:
            return calls, True, failures

        rows = store.pending_observations(
            conn,
            user_id=group_user,
            domain_id=group_domain,
            limit=int(config.MEMORY_DISTILL_BATCH),
        )
        if not rows:
            continue
        claimed = store.claim_observations(
            conn, [row["id"] for row in rows], run_id=run_id
        )
        if not claimed:
            continue

        calls += 1
        result = distill.distill_user(
            conn,
            user_id=group_user,
            domain_id=group_domain,
            observations=claimed,
            client=client,
        )
        _touch(conn, run_id=run_id, owner=owner)

        ids = [int(row["id"]) for row in claimed]
        if result.ok:
            store.mark_observations(conn, ids, status=c.OBS_DONE)
            stats["distill"]["users"] += 1
            _add_stats(stats["distill"], result.stats)
            continue

        failures += 1
        exhausted = [
            int(row["id"])
            for row in claimed
            if int(row.get("attempts") or 0) >= int(config.MEMORY_MAX_ATTEMPTS)
        ]
        retriable = [i for i in ids if i not in exhausted]
        if retriable:
            store.mark_observations(conn, retriable, status=c.OBS_PENDING)
        if exhausted:
            store.mark_observations(
                conn, exhausted, status=c.OBS_FAILED, error=result.failure
            )
        stats["distill"]["requeued"] += len(retriable)
        stats["distill"]["failed"] += len(exhausted)
        logger.warning(
            "业务记忆提炼失败：user=%s domain=%s（不记录正文）",
            group_user, group_domain,
        )
    return calls, False, failures


def _consolidate_phase(
    conn,
    *,
    run_id: int,
    owner: str,
    client,
    stats: dict,
    domain_id: int | None,
    calls: int,
) -> tuple[int, bool, int]:
    """处理脏数据域，返回 (调用次数, 是否因预算中断, 失败数)。"""
    failures = 0
    budget = int(config.MEMORY_MAX_CALLS_PER_RUN)
    domains = store.list_dirty_domains(
        conn, limit=int(config.MEMORY_MAX_USERS_PER_RUN)
    )
    for dirty in domains:
        if domain_id is not None and int(dirty) != int(domain_id):
            continue
        if calls >= budget:
            return calls, True, failures

        calls += 1
        result = consolidate.consolidate_domain(
            conn, domain_id=int(dirty), client=client
        )
        _touch(conn, run_id=run_id, owner=owner)
        if result.ok:
            stats["consolidate"]["domains"] += 1
            _add_stats(stats["consolidate"], result.stats)
            continue
        failures += 1
        stats["consolidate"]["failed"] += 1
        logger.warning("业务记忆汇总失败：domain=%s（不记录正文）", dirty)
    return calls, False, failures


def run_once(
    *,
    trigger: str = c.RUN_SCHEDULER,
    triggered_by: int | None = None,
    domain_id: int | None = None,
    user_id: int | None = None,
    conn_factory=connect_sys,
    client=None,
) -> dict:
    """执行一轮整理；租约被占时抛 `MemoryConflict`（409），未启用抛 503。"""
    if not config.MEMORY_ENABLED:
        raise MemoryDisabled("业务记忆功能未启用")

    conn = conn_factory()
    owner = _owner()
    run_id: int | None = None
    stats = _empty_stats()
    status = c.RUN_SUCCEEDED
    error: str | None = None
    calls = 0
    try:
        if not store.acquire_lease(
            conn, owner=owner, seconds=int(config.MEMORY_LEASE_SECONDS)
        ):
            raise MemoryConflict("已有整理任务在运行，请稍后再试")
        run_id = store.create_run(
            conn,
            run_type=trigger,
            triggered_by=triggered_by,
            scope_domain_id=domain_id,
            scope_user_id=user_id,
        )
        store.mark_run_running(conn, run_id=run_id)

        calls, budget_hit, distill_failures = _distill_phase(
            conn,
            run_id=run_id,
            owner=owner,
            client=client,
            stats=stats,
            domain_id=domain_id,
            user_id=user_id,
            calls=calls,
        )
        budget_hit_consolidate = False
        failures_consolidate = 0
        if not budget_hit:
            calls, budget_hit_consolidate, failures_consolidate = (
                _consolidate_phase(
                    conn,
                    run_id=run_id,
                    owner=owner,
                    client=client,
                    stats=stats,
                    domain_id=domain_id,
                    calls=calls,
                )
            )
        stats["llm_calls"] = calls

        if budget_hit or budget_hit_consolidate:
            status = c.RUN_PARTIAL
            stats["partial_reason"] = "budget"
        elif distill_failures or failures_consolidate:
            status = c.RUN_PARTIAL
            stats["partial_reason"] = "llm"
        return {"run_id": run_id, "status": status, "stats": stats}
    except Exception as exc:  # noqa: BLE001 —— 记录后继续抛给调用方
        status = c.RUN_FAILED
        error = f"{type(exc).__name__}: {str(exc)[:200]}"
        logger.warning("业务记忆整理异常：run=%s %s", run_id, type(exc).__name__)
        raise
    finally:
        try:
            if run_id is not None:
                store.finish_run(
                    conn, run_id=run_id, status=status, stats=stats, error=error
                )
        finally:
            try:
                store.release_lease(conn, owner=owner)
            finally:
                conn.close()


def recover(*, conn_factory=connect_sys) -> dict:
    """启动回收：中断的运行标记失败、孤儿观察退回 pending、过期观察清理。"""
    conn = conn_factory()
    try:
        stale = store.fail_stale_runs(
            conn, stale_seconds=int(config.MEMORY_LEASE_SECONDS)
        )
        requeued = store.requeue_orphan_observations(conn)
        pruned = store.prune_observations(
            conn, days=int(config.MEMORY_OBSERVATION_RETENTION_DAYS)
        )
    finally:
        conn.close()
    if stale or requeued or pruned:
        logger.warning(
            "业务记忆启动回收：运行 %s、观察 %s、清理 %s", stale, requeued, pruned
        )
    return {
        "stale_runs": stale,
        "requeued_observations": requeued,
        "pruned_observations": pruned,
    }


def _tick() -> None:
    try:
        run_once()
    except MemoryConflict:
        logger.info("业务记忆整理：已有任务在运行，跳过本轮")
    except MemoryDisabled:
        return
    except Exception as exc:  # noqa: BLE001 —— 单轮失败不能终止循环
        logger.warning("业务记忆整理失败：%s", type(exc).__name__)


async def _loop(startup_delay: float, interval: float) -> None:
    if startup_delay > 0:
        await asyncio.sleep(startup_delay)
    try:
        await asyncio.to_thread(recover)
    except Exception as exc:  # noqa: BLE001 —— 表/库未就绪时跳过回收
        logger.info("业务记忆启动回收跳过：%s", type(exc).__name__)
    while True:
        await asyncio.to_thread(_tick)
        await asyncio.sleep(interval)


def start() -> asyncio.Task | None:
    """启动后台整理循环；未启用或已在运行时返回现有任务。"""
    global _task
    if not config.MEMORY_ENABLED or not config.MEMORY_SCHEDULER_ENABLED:
        return None
    if _task is not None and not _task.done():
        return _task
    _task = asyncio.create_task(
        _loop(
            float(config.MEMORY_STARTUP_DELAY_SECONDS),
            float(config.MEMORY_INTERVAL_SECONDS),
        ),
        name="memory-scheduler",
    )
    return _task


async def stop(task: asyncio.Task | None = None) -> None:
    global _task
    target = task or _task
    _task = None
    if target is None or target.done():
        return
    target.cancel()
    try:
        await target
    except asyncio.CancelledError:
        pass
    except Exception:  # noqa: BLE001
        logger.warning("业务记忆整理循环退出异常", exc_info=True)
