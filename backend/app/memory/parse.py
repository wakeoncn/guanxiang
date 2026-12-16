"""业务记忆的信任边界：模型输出与用户输入的统一清洗/校验。

模型输出与记忆正文一律当作不可信数据：
- 只接受明确的 JSON 结构，字段逐项校验；
- 长度截断、控制字符清理、HTML 尖括号转全角；
- 夹带指令 / SQL / 脚本的条目直接丢弃；
- 不猜测不认识的结构，不把错误当成"模型大概想说"。
"""

from __future__ import annotations

import hashlib
import json
import re

from app import llm

from . import constants as c

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_MULTI_SPACE = re.compile(r"[ \t]+")
_MULTI_NEWLINE = re.compile(r"\n{3,}")


def sanitize_memory_text(value, *, max_chars: int) -> str:
    """清洗一段可能来自模型/用户的文本；返回空串表示不可用。"""
    if value is None or isinstance(value, (list, dict)):
        return ""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL.sub("", text)
    text = _MULTI_SPACE.sub(" ", text)
    text = _MULTI_NEWLINE.sub("\n\n", text)
    # 记忆只以纯文本渲染；转全角避免下游把它当 HTML。
    text = text.replace("<", "＜").replace(">", "＞")
    text = text.strip()
    if len(text) > max_chars:
        text = text[:max_chars].rstrip()
    return text


def contains_unsafe(text: str) -> bool:
    lowered = (text or "").lower()
    return any(marker in lowered for marker in c.UNSAFE_MARKERS)


def normalize_key(value) -> str | None:
    """把模型给的 key 规整为 ASCII snake_case；不合法返回 None。"""
    text = str(value or "").strip().lower()
    text = re.sub(r"[\s\-]+", "_", text)
    text = re.sub(r"[^a-z0-9_]", "", text)
    text = re.sub(r"_+", "_", text).strip("_")
    if not text:
        return None
    if not text[0].isalpha():
        text = "m_" + text
    text = text[: c.MAX_KEY_CHARS].rstrip("_")
    return text if c.MEMORY_KEY_PATTERN.match(text) else None


def derive_key(title: str, category: str) -> str:
    """人工新增未给 key 时，按标题+类别派生稳定 key。"""
    digest = hashlib.sha1(
        f"{title.strip()}|{category}".encode("utf-8")
    ).hexdigest()[:12]
    return f"m_{digest}"


def _load_json(raw) -> dict | list | None:
    if isinstance(raw, (dict, list)):
        return raw
    try:
        data = json.loads(llm.strip_fence(str(raw or "")))
    except (json.JSONDecodeError, TypeError, ValueError):
        return None
    return data if isinstance(data, (dict, list)) else None


def _as_int(value) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _id_list(value, allowed: set[int]) -> list[int]:
    if not isinstance(value, (list, tuple)):
        return []
    out: list[int] = []
    for item in value:
        number = _as_int(item)
        if number is not None and number in allowed and number not in out:
            out.append(number)
    return out


def _category(value) -> str | None:
    text = str(value or "").strip().lower()
    return text if text in c.ALL_CATEGORIES else None


def parse_distillation(
    raw,
    *,
    observation_ids: set[int],
    max_entries: int = c.MAX_ENTRIES_PER_DISTILL,
    max_content_chars: int = 500,
    min_confidence: float = c.MIN_DISTILL_CONFIDENCE,
) -> tuple[list[dict], list[str]]:
    """解析提炼输出，返回 (可用条目, 中文告警)。告警不含记忆正文。"""
    warnings: list[str] = []
    payload = _load_json(raw)
    if payload is None:
        return [], ["模型输出不是合法 JSON，本轮不生成记忆"]

    if isinstance(payload, dict):
        items = payload.get("memories")
        if items is None:
            items = []
        if not isinstance(items, (list, tuple)):
            return [], ["模型输出的 memories 不是列表"]
    else:
        items = payload

    accepted: dict[str, dict] = {}
    for index, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            warnings.append(f"第 {index} 条记忆不是对象，已忽略")
            continue

        key = normalize_key(item.get("key"))
        if not key:
            warnings.append(f"第 {index} 条记忆的 key 不合法，已忽略")
            continue

        title = sanitize_memory_text(item.get("title"), max_chars=c.MAX_TITLE_CHARS)
        content = sanitize_memory_text(item.get("content"), max_chars=max_content_chars)
        if not title or not content:
            warnings.append(f"第 {index} 条记忆缺少标题或正文，已忽略")
            continue
        if (
            contains_unsafe(str(item.get("title") or ""))
            or contains_unsafe(str(item.get("content") or ""))
            or contains_unsafe(title)
            or contains_unsafe(content)
        ):
            warnings.append(f"第 {index} 条记忆包含指令或脚本片段，已忽略")
            continue

        category = _category(item.get("category"))
        if category is None:
            warnings.append(f"第 {index} 条记忆的类别不在允许范围，已忽略")
            continue

        confidence = llm.parse_confidence(item.get("confidence"))
        if confidence is None or confidence < min_confidence:
            warnings.append(f"第 {index} 条记忆置信度不足，已忽略")
            continue

        evidence = _id_list(item.get("evidence_ids"), observation_ids)
        if not evidence:
            warnings.append(f"第 {index} 条记忆没有有效证据 id，已忽略")
            continue

        entry = {
            "key": key,
            "title": title,
            "content": content,
            "category": category,
            "confidence": confidence,
            "evidence_ids": evidence,
        }
        previous = accepted.get(key)
        if previous is None or confidence > previous["confidence"]:
            accepted[key] = entry
        if len(accepted) > max_entries:
            # 先保留，最后统一裁剪；告警说明发生了截断。
            warnings.append(f"单次提炼超过 {max_entries} 条，超出部分已忽略")

    entries = sorted(accepted.values(), key=lambda item: item["key"])
    if len(entries) > max_entries:
        entries = entries[:max_entries]
    return entries, warnings


def parse_consolidation(
    raw,
    *,
    member_ids: set[int],
    global_ids: set[int],
    max_group_size: int = 80,
    max_content_chars: int = 500,
) -> tuple[list[dict], list[int], list[str]]:
    """解析汇总输出，返回 (分组, 未分组 id, 告警)。

    成员必须恰好出现一次；不合法分组整体作废，其成员回到未分组。
    """
    warnings: list[str] = []
    payload = _load_json(raw)
    if payload is None:
        return [], sorted(member_ids), ["模型输出不是合法 JSON，本轮不汇总"]

    if isinstance(payload, dict):
        raw_groups = payload.get("groups")
        raw_ungrouped = payload.get("ungrouped")
        if raw_groups is None:
            raw_groups = []
        if not isinstance(raw_groups, (list, tuple)):
            return [], sorted(member_ids), ["模型输出的 groups 不是列表"]
    else:
        raw_groups = payload
        raw_ungrouped = []

    groups: list[dict] = []
    assigned: set[int] = set()

    for index, item in enumerate(raw_groups, start=1):
        if not isinstance(item, dict):
            warnings.append(f"第 {index} 组不是对象，已忽略")
            continue

        members = _id_list(item.get("member_ids"), member_ids)
        if not members:
            warnings.append(f"第 {index} 组没有有效成员，已忽略")
            continue
        if len(members) > max_group_size:
            warnings.append(f"第 {index} 组成员过多，已忽略")
            continue
        if assigned.intersection(members):
            warnings.append(f"第 {index} 组与其他组重复，已忽略")
            continue

        action = str(item.get("action") or "").strip().lower()
        if action not in {"new", "match", "override"}:
            warnings.append(f"第 {index} 组动作不合法，已忽略")
            continue

        global_id = _as_int(item.get("global_id"))
        key = normalize_key(item.get("key"))
        title = sanitize_memory_text(item.get("title"), max_chars=c.MAX_TITLE_CHARS)
        content = sanitize_memory_text(item.get("content"), max_chars=max_content_chars)
        category = _category(item.get("category"))
        confidence = llm.parse_confidence(item.get("confidence"))

        if action in {"match", "override"}:
            if global_id not in global_ids:
                warnings.append(f"第 {index} 组引用了不存在的全局记忆，已忽略")
                continue
            if not key:
                key = None
            group = {
                "action": action,
                "member_ids": members,
                "global_id": global_id,
                "key": key,
                "title": title or None,
                "content": None,
                "category": category,
                "confidence": confidence,
            }
        else:
            if not key or not title or not content or category is None:
                warnings.append(f"第 {index} 组缺少新建全局记忆所需字段，已忽略")
                continue
            if (
                contains_unsafe(str(item.get("title") or ""))
                or contains_unsafe(str(item.get("content") or ""))
                or contains_unsafe(title)
                or contains_unsafe(content)
            ):
                warnings.append(f"第 {index} 组包含指令或脚本片段，已忽略")
                continue
            group = {
                "action": "new",
                "member_ids": members,
                "global_id": None,
                "key": key,
                "title": title,
                "content": content,
                "category": category,
                "confidence": confidence,
            }

        groups.append(group)
        assigned.update(members)

    ungrouped: set[int] = set()
    if isinstance(raw_ungrouped, (list, tuple)):
        for item in raw_ungrouped:
            number = _as_int(item)
            if number is not None and number in member_ids and number not in assigned:
                ungrouped.add(number)
    ungrouped.update(member_ids - assigned)

    return groups, sorted(ungrouped), warnings
