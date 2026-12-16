"""按用户/数据域提炼业务记忆。

一次调用只处理一个 `(user_id, domain_id)`：素材、既有记忆、模型输入都不跨用户，
避免把别人的口径混进当前用户的记忆层。模型输出仍要过 `parse` 的信任边界。
"""

from __future__ import annotations

from dataclasses import dataclass, field

import config
from app import llm

from . import constants as c
from . import parse, prompts, store


@dataclass
class DistillResult:
    ok: bool
    entries: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    failure: str | None = None
    stats: dict = field(default_factory=dict)


def distill_user(
    conn,
    *,
    user_id: int,
    domain_id: int,
    observations: list[dict] | None = None,
    existing: list[dict] | None = None,
    client=None,
    max_entries: int | None = None,
    store_max_entries: int | None = None,
    max_content_chars: int | None = None,
    min_confidence: float | None = None,
    max_tokens: int = 1600,
    timeout: float = 120,
) -> DistillResult:
    """读取（或接收）一批观察，调用模型提炼并落库。

    不修改观察状态：成功/失败由调度器统一标记，重试逻辑也只在一个地方。
    """
    if observations is None:
        observations = store.pending_observations(
            conn,
            user_id=int(user_id),
            domain_id=int(domain_id),
            limit=int(config.MEMORY_DISTILL_BATCH),
        )
    if not observations:
        return DistillResult(ok=True, stats={"created": 0, "updated": 0, "skipped": 0})

    if existing is None:
        existing, _ = store.list_user_memories(
            conn, user_id=int(user_id), domain_id=int(domain_id),
            status=c.STATUS_ACTIVE, limit=config.MEMORY_MAX_USER_ENTRIES,
        )

    client = client or llm.default_client(conn)
    messages = prompts.build_distill_messages(observations, existing)
    try:
        reply = client.complete(
            messages,
            temperature=0,
            max_tokens=int(max_tokens),
            timeout=float(timeout),
            stream=False,
            retries=0,
        )
    except llm.LLMError as exc:
        return DistillResult(
            ok=False,
            failure=str(exc)[:200] or "大模型调用失败",
            stats={"created": 0, "updated": 0, "skipped": 0},
        )

    entries, warnings = parse.parse_distillation(
        reply.text,
        observation_ids={int(row["id"]) for row in observations},
        max_entries=int(max_entries or c.MAX_ENTRIES_PER_DISTILL),
        max_content_chars=int(max_content_chars or config.MEMORY_MAX_ENTRY_CHARS),
        min_confidence=(
            c.MIN_DISTILL_CONFIDENCE if min_confidence is None else min_confidence
        ),
    )
    stats = apply_distillation(
        conn,
        user_id=int(user_id),
        domain_id=int(domain_id),
        observations=observations,
        entries=entries,
        max_entries=int(store_max_entries or config.MEMORY_MAX_USER_ENTRIES),
    )
    return DistillResult(ok=True, entries=entries, warnings=warnings, stats=stats)


def apply_distillation(
    conn,
    *,
    user_id: int,
    domain_id: int,
    observations: list[dict],
    entries: list[dict],
    max_entries: int,
) -> dict:
    """把已校验的条目写入用户业务层。

    证据里只要有一条是用户显式纠正，整条记忆就标记为 `source='user'`；
    这种行之后不会被普通自动提炼覆盖。
    """
    kinds = {int(row["id"]): row.get("kind") for row in observations}
    created = updated = skipped = 0
    for entry in entries:
        evidence = [int(i) for i in entry.get("evidence_ids") or []]
        source = (
            c.SOURCE_USER
            if any(kinds.get(i) == c.KIND_CORRECTION for i in evidence)
            else c.SOURCE_AUTO
        )
        before = store.get_user_memory(
            conn, user_id=int(user_id), domain_id=int(domain_id),
            memory_key=entry["key"],
        )
        row = store.upsert_auto_memory(
            conn,
            user_id=int(user_id),
            domain_id=int(domain_id),
            memory_key=entry["key"],
            title=entry["title"],
            content=entry["content"],
            category=entry["category"],
            confidence=entry.get("confidence"),
            evidence_ids=evidence,
            source=source,
            max_entries=int(max_entries),
        )
        if row is None:
            skipped += 1
        elif before is None:
            created += 1
        else:
            updated += 1
    return {"created": created, "updated": updated, "skipped": skipped}
