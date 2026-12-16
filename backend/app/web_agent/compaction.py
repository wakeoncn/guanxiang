"""长分析的消息上下文压缩。

`最高 200` 档会累积大量工具结果；原样回填会把模型上下文撑爆。这里**不删除
消息**，只把较早的 `role="tool"` 结果就地改写成紧凑摘要：

  - 保留最近若干条结果与最新一轮（最后一次 assistant `tool_calls` 之后）的
    全部工具结果，模型始终能看到刚查到的明细；
  - 旧结果保留行数、列名、域名、图表 id、错误等小字段，`rows` 明细丢弃；
  - 相同 SQL 重跑会命中 `ToolExecutor` 的缓存，模型仍可从保留的 assistant
    `tool_calls` 重放查询；
  - 不改 `tool_call_id` / assistant `tool_calls`，保持工具配对合法；幂等。
"""

from __future__ import annotations

import json

SOFT_LIMIT_CHARS = 100_000
HARD_LIMIT_CHARS = 220_000
KEEP_RECENT_TOOL_RESULTS = 8
COMPACTED_TOOL_CHARS = 240
COMPACTED_NOTE = "旧步骤结果已压缩；相同 SQL 重新执行会复用缓存结果。"
_MINIMAL = '{"compacted": true}'


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, dict):
                value = block.get("text")
                if isinstance(value, str):
                    parts.append(value)
        return "".join(parts)
    return ""


def _total_chars(messages: list[dict]) -> int:
    return sum(len(_text(message.get("content"))) for message in messages)


def _is_compacted(text: str) -> bool:
    try:
        payload = json.loads(text)
    except (TypeError, ValueError):
        return False
    return isinstance(payload, dict) and payload.get("compacted") is True


def _compact_text(text: str) -> str:
    try:
        payload = json.loads(text)
    except (TypeError, ValueError):
        payload = None

    if not isinstance(payload, dict):
        return json.dumps(
            {"compacted": True, "note": COMPACTED_NOTE}, ensure_ascii=False
        )

    kept: dict = {"compacted": True}
    for key in (
        "source_step", "row_count", "domain_id", "domain_name",
        "chart_id", "type", "points", "fatal",
    ):
        value = payload.get(key)
        if value not in (None, "", []):
            kept[key] = value

    if payload.get("error"):
        kept["error"] = str(payload["error"])[:200]
    if payload.get("columns"):
        kept["columns"] = list(payload["columns"])[:12]
    if payload.get("series"):
        kept["series"] = list(payload["series"])[:5]
    kept["note"] = COMPACTED_NOTE

    text = json.dumps(kept, ensure_ascii=False, default=str)
    if len(text) > COMPACTED_TOOL_CHARS:
        kept.pop("columns", None)
        kept.pop("series", None)
        text = json.dumps(kept, ensure_ascii=False, default=str)
    if len(text) > COMPACTED_TOOL_CHARS:
        text = text[: COMPACTED_TOOL_CHARS - 1] + "…"
    return text


def _protected_indices(messages: list[dict]) -> set[int]:
    tool_indices = [
        index for index, message in enumerate(messages)
        if message.get("role") == "tool"
    ]
    protected = set(tool_indices[-KEEP_RECENT_TOOL_RESULTS:])

    # 最新一轮：最后一次带 tool_calls 的 assistant 之后的所有工具结果。
    last_call = -1
    for index, message in enumerate(messages):
        if message.get("role") == "assistant" and message.get("tool_calls"):
            last_call = index
    if last_call >= 0:
        protected.update(index for index in tool_indices if index > last_call)
    return protected


def compact_messages(messages: list[dict]) -> int:
    """压缩旧工具结果；返回被改写的消息条数（幂等，第二次通常为 0）。"""
    if _total_chars(messages) <= SOFT_LIMIT_CHARS:
        return 0

    protected = _protected_indices(messages)
    changed = 0
    for index, message in enumerate(messages):
        if message.get("role") != "tool" or index in protected:
            continue
        text = _text(message.get("content"))
        if not text or _is_compacted(text):
            continue
        message["content"] = _compact_text(text)
        changed += 1

    if _total_chars(messages) <= HARD_LIMIT_CHARS:
        return changed

    # 仍超硬阈值：把最旧的已压缩结果进一步缩成最小标记，最新结果保持完整。
    for index, message in enumerate(messages):
        if _total_chars(messages) <= HARD_LIMIT_CHARS:
            break
        if message.get("role") != "tool" or index in protected:
            continue
        text = _text(message.get("content"))
        if text == _MINIMAL:
            continue
        message["content"] = _MINIMAL
        changed += 1
    return changed
