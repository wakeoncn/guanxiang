"""按数据域汇总用户业务记忆为全局业务记忆。

阈值、支持人数、状态与管理员锁定一律由**服务端**判定；模型只负责
「哪些条目语义相同、属于哪个动作」。candidate 不参与注入。
"""

from __future__ import annotations

from dataclasses import dataclass, field

import config
from app import llm

from . import constants as c
from . import parse, prompts, store

_CHALLENGE_KEY_CHARS = 48


@dataclass
class ConsolidateResult:
    ok: bool
    groups: list[dict] = field(default_factory=list)
    ungrouped: list[int] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    failure: str | None = None
    stats: dict = field(default_factory=dict)


def consolidate_domain(
    conn,
    *,
    domain_id: int,
    members: list[dict] | None = None,
    globals_: list[dict] | None = None,
    client=None,
    min_users: int | None = None,
    min_explicit: int | None = None,
    min_confidence: float | None = None,
    allow_active_replace: bool | None = None,
    max_members: int | None = None,
    max_tokens: int = 2000,
    timeout: float = 120,
) -> ConsolidateResult:
    if members is None:
        members = store.list_active_user_memories(
            conn,
            domain_id=int(domain_id),
            limit=int(config.MEMORY_CONSOLIDATE_BATCH),
        )
    if not members:
        return ConsolidateResult(
            ok=True,
            stats=_empty_stats(),
        )
    if globals_ is None:
        globals_ = store.list_globals_for_domain(conn, domain_id=int(domain_id))

    client = client or llm.default_client(conn)
    messages = prompts.build_consolidate_messages(members, globals_)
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
        return ConsolidateResult(
            ok=False,
            failure=str(exc)[:200] or "大模型调用失败",
            stats=_empty_stats(),
        )

    groups, ungrouped, warnings = parse.parse_consolidation(
        reply.text,
        member_ids={int(row["id"]) for row in members},
        global_ids={int(row["id"]) for row in globals_},
        max_group_size=int(max_members or config.MEMORY_CONSOLIDATE_BATCH),
        max_content_chars=int(config.MEMORY_MAX_ENTRY_CHARS),
    )
    stats = apply_groups(
        conn,
        domain_id=int(domain_id),
        members=members,
        globals_=globals_,
        groups=groups,
        ungrouped=ungrouped,
        min_users=(
            config.MEMORY_PROMOTE_MIN_USERS if min_users is None else min_users
        ),
        min_explicit=(
            config.MEMORY_PROMOTE_MIN_EXPLICIT_USERS
            if min_explicit is None else min_explicit
        ),
        min_confidence=(
            config.MEMORY_PROMOTE_MIN_CONFIDENCE
            if min_confidence is None else min_confidence
        ),
        allow_active_replace=(
            config.MEMORY_ALLOW_ACTIVE_REPLACE
            if allow_active_replace is None else allow_active_replace
        ),
    )
    return ConsolidateResult(
        ok=True, groups=groups, ungrouped=ungrouped, warnings=warnings, stats=stats
    )


def _empty_stats() -> dict:
    return {
        "groups": 0,
        "aligned": 0,
        "override": 0,
        "local": 0,
        "global_created": 0,
        "global_updated": 0,
        "candidate_archived": 0,
    }


def _eligible(
    *,
    valid_users: int,
    explicit_users: int,
    confidence: float | None,
    min_users: int,
    min_explicit: int,
    min_confidence: float,
) -> bool:
    return (
        valid_users >= min_users
        and explicit_users >= min_explicit
        and (confidence or 0) >= min_confidence
    )


def _challenge_key(key: str, global_id: int) -> str:
    base = (key or "m")[:_CHALLENGE_KEY_CHARS].rstrip("_")
    return f"{base}_alt_{int(global_id)}"


def apply_groups(
    conn,
    *,
    domain_id: int,
    members: list[dict],
    globals_: list[dict],
    groups: list[dict],
    ungrouped: list[int],
    min_users: int,
    min_explicit: int,
    min_confidence: float,
    allow_active_replace: bool,
) -> dict:
    stats = _empty_stats()
    members_by_id = {int(row["id"]): row for row in members}
    globals_by_id = {int(row["id"]): row for row in globals_}
    old_support = {
        int(row["id"]): int(row.get("supporting_user_count") or 0)
        for row in globals_
    }
    valid_users = store.valid_domain_users(
        conn,
        domain_id=int(domain_id),
        user_ids=[int(row["user_id"]) for row in members],
    )

    # 本轮重新判定，先清掉旧链；未分组的成员最后统一标记 local。
    store.reset_member_links(conn, [int(row["id"]) for row in members])
    touched: set[int] = set()
    # 挑战者没有来源链，支持人数由本轮成员直接给出，不能按链接重算。
    challengers: dict[int, int] = {}

    for group in groups:
        data = [members_by_id[i] for i in group["member_ids"] if i in members_by_id]
        if not data:
            continue
        group_users = {int(row["user_id"]) for row in data}
        eligible_users = group_users & valid_users
        explicit_users = {
            int(row["user_id"]) for row in data
            if row["source"] == c.SOURCE_USER
        } & valid_users
        confidence = group.get("confidence")

        if group["action"] in {c.ACTION_MATCH, c.ACTION_OVERRIDE}:
            global_row = globals_by_id.get(int(group["global_id"]))
            if global_row is None:
                stats["local"] += len(data)
                for member in data:
                    store.mark_user_memory_consolidated(
                        conn, memory_id=int(member["id"]),
                        relation=c.RELATION_LOCAL,
                    )
                continue
            _attach_members(
                conn,
                global_row=global_row,
                members=data,
                action=group["action"],
                stats=stats,
            )
            touched.add(int(global_row["id"]))
            continue

        # action == new
        existing = store.get_global_by_key(
            conn, domain_id=int(domain_id), memory_key=group["key"]
        )
        promote = _eligible(
            valid_users=len(eligible_users),
            explicit_users=len(explicit_users),
            confidence=confidence,
            min_users=min_users,
            min_explicit=min_explicit,
            min_confidence=min_confidence,
        )
        target_status = c.STATUS_ACTIVE if promote else c.STATUS_CANDIDATE
        reason = c.ACTIVATION_THRESHOLD if promote else None
        payload = dict(
            title=group["title"] or group["key"],
            content=group["content"] or "",
            category=group["category"] or c.CATEGORY_DEFINITION,
            confidence=confidence,
            supporting_user_count=len(eligible_users),
            status=target_status,
            activation_reason=reason,
        )

        if existing is None:
            global_row = store.create_global(
                conn,
                domain_id=int(domain_id),
                memory_key=group["key"],
                source=c.SOURCE_CONSOLIDATED,
                **payload,
            )
            stats["global_created"] += 1
        elif existing["admin_locked"] or existing["source"] == c.SOURCE_ADMIN:
            # 管理员维护的条目永不自动改写；成员保留个人版本。
            global_row = existing
            stats["override"] += len(data)
            for member in data:
                _link(
                    conn, global_row=global_row, member=member,
                    relation=c.RELATION_OVERRIDE,
                    global_hash=existing["content_hash"],
                )
            touched.add(int(global_row["id"]))
            continue
        elif existing["status"] == c.STATUS_ARCHIVED:
            # 已归档（例如支持人数跌破阈值）可重新升为候选；管理员归档的已在上支排除。
            store.update_global_auto(
                conn, global_id=int(existing["id"]), **payload
            )
            global_row = store.get_global(conn, int(existing["id"])) or existing
            stats["global_updated"] += 1
        elif existing["status"] == c.STATUS_ACTIVE:
            if existing["content_hash"] == store.content_hash(payload["content"]):
                global_row = existing
            elif allow_active_replace:
                store.update_global_auto(
                    conn, global_id=int(existing["id"]), **payload
                )
                global_row = store.get_global(conn, int(existing["id"])) or existing
                stats["global_updated"] += 1
            else:
                # 已有 active 不自动替换：只落一条候选挑战者，等管理员决定。
                challenge_key = _challenge_key(
                    group["key"], int(existing["id"])
                )
                challenger = store.get_global_by_key(
                    conn, domain_id=int(domain_id), memory_key=challenge_key
                )
                if challenger is None:
                    challenger = store.create_global(
                        conn, domain_id=int(domain_id),
                        memory_key=challenge_key,
                        source=c.SOURCE_CONSOLIDATED,
                        **{**payload, "status": c.STATUS_CANDIDATE,
                           "activation_reason": None},
                    )
                    stats["global_created"] += 1
                elif not challenger["admin_locked"]:
                    store.update_global_auto(
                        conn, global_id=int(challenger["id"]),
                        **{**payload, "status": c.STATUS_CANDIDATE,
                           "activation_reason": None},
                    )
                    stats["global_updated"] += 1
                challengers[int(challenger["id"])] = len(eligible_users)
                # 成员在个人层保留自己的口径，关系标记为与 active 不同。
                stats["override"] += len(data)
                for member in data:
                    _link(
                        conn, global_row=existing, member=member,
                        relation=c.RELATION_OVERRIDE,
                        global_hash=existing["content_hash"],
                    )
                touched.add(int(existing["id"]))
                continue
        else:  # candidate
            store.update_global_auto(
                conn, global_id=int(existing["id"]), **payload
            )
            global_row = store.get_global(conn, int(existing["id"])) or existing
            stats["global_updated"] += 1

        for member in data:
            _link(
                conn, global_row=global_row, member=member,
                relation=c.RELATION_ALIGNED,
                global_hash=global_row["content_hash"],
            )
        touched.add(int(global_row["id"]))

    for memory_id in ungrouped:
        if memory_id in members_by_id:
            store.mark_user_memory_consolidated(
                conn, memory_id=int(memory_id), relation=c.RELATION_LOCAL
            )
            stats["local"] += 1

    # 支持人数按当前有效用户重算；候选跌破阈值才归档（新候选不受影响）。
    for global_id in list(touched) + [
        int(row["id"]) for row in globals_
        if int(row["id"]) not in touched
    ]:
        total, _ = store.recompute_support(
            conn, global_id=global_id, domain_id=int(domain_id)
        )
        store.set_global_support(
            conn, global_id=global_id, supporting_user_count=total
        )
        row = globals_by_id.get(global_id) or store.get_global(conn, global_id)
        if (
            row
            and row["status"] == c.STATUS_CANDIDATE
            and not row.get("admin_locked")
            and old_support.get(global_id, 0) >= min_users
            and total < min_users
        ):
            if store.auto_archive_global(
                conn, global_id=global_id, reason="支持人数不足"
            ):
                stats["candidate_archived"] += 1

    for global_id, support in challengers.items():
        store.set_global_support(
            conn, global_id=global_id, supporting_user_count=support
        )

    stats["groups"] = len(groups)
    return stats


def _attach_members(
    conn,
    *,
    global_row: dict,
    members: list[dict],
    action: str,
    stats: dict,
) -> None:
    for member in members:
        if action == "match" and member["content_hash"] == global_row["content_hash"]:
            relation = c.RELATION_ALIGNED
        else:
            relation = c.RELATION_OVERRIDE
        _link(
            conn, global_row=global_row, member=member, relation=relation,
            global_hash=global_row["content_hash"],
        )
        stats["aligned" if relation == c.RELATION_ALIGNED else "override"] += 1


def _link(
    conn,
    *,
    global_row: dict,
    member: dict,
    relation: str,
    global_hash: str | None,
) -> None:
    store.link_user_memory(
        conn,
        global_id=int(global_row["id"]),
        user_memory_id=int(member["id"]),
        user_id=int(member["user_id"]),
    )
    store.set_user_memory_relation(
        conn,
        memory_id=int(member["id"]),
        relation=relation,
        global_memory_id=int(global_row["id"]),
        global_content_hash=global_hash,
    )
