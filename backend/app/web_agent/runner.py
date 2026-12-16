"""Web 分析循环（移植实验 `p1_agent.py` / `p2_agent_charts.py`）。

一轮提问 = 一次原生 tool_calls 循环：
  系统提示（目录 + 历史 + 纪律） → LLM 决策 → 执行工具 → 结果回填 → …
  直到模型给出**不带 tool_calls** 的文本（= 最终结论）。

工程底线（都有测试锁住）：
  - 步数 / 时长 / SQL 次数三重预算，剩余 ≤2 步强制收尾；
  - 422 把服务端 detail + 常见原因原样回喂，否则模型会重复同一个错；
  - 无结论、LLM 不可用、权限失败都能转成中文 `AgentError`，不留 running；
  - 数字回查与图表缺失只产 warning，绝不改数、不阻断报告。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field

from app.llm import LLMClient, LLMError
from app.web_agent import compaction, depths, prompts
from app.web_agent.tools import (
    TOOL_SPECS,
    DomainScope,
    ToolExecutor,
    catalog_text,
    catalog_texts,
)
from app.web_agent.validate import check_numbers, extract_key_facts

MAX_STEPS = depths.DEFAULT_MAX_STEPS
# 无进展预算：每拿到一次模型回复就续期。模型只要持续输出，总时长不设上限。
DEADLINE_SECONDS = 240
LLM_MAX_TOKENS = 8192
# 单次调用的**空闲**超时：只要模型持续吐字就不会被掐断（见 app.llm）
LLM_TIMEOUT = 180


class AgentError(Exception):
    """分析失败（面向用户的中文短句；内部细节只进日志）。"""


@dataclass
class RunResult:
    answer_md: str
    charts: list[dict] = field(default_factory=list)
    steps: list[dict] = field(default_factory=list)
    context: dict = field(default_factory=dict)
    warnings: list[dict] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_ms: int = 0


def _payload(text: str) -> dict:
    try:
        value = json.loads(text or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _budget_reminder(remaining: int, charts: int) -> str:
    chart_note = (
        f"你已经提交了 {charts} 张图表。"
        if charts
        else "注意：还没有提交任何图表，请先调用 render_chart 再给结论。"
    )
    return (
        f"【系统提示】仅剩 {remaining} 步。请立即基于已有数据给出最终结论。"
        + chart_note
    )


def _step_record(step_no: int, name: str, args: dict, result) -> dict:
    payload = _payload(result.text)
    record: dict = {
        "step": step_no,
        "action": name,
        "ok": "error" not in payload,
    }
    if name == "run_query":
        record.update({
            "sql": str(args.get("sql") or ""),
            "purpose": str(args.get("purpose") or ""),
            "row_count": payload.get("row_count"),
            "cost_ms": payload.get("cost_ms"),
        })
        if payload.get("source_step"):
            record["source_step"] = payload["source_step"]
        if payload.get("domain_id"):
            record["domain_id"] = payload["domain_id"]
            record["domain_name"] = payload.get("domain_name") or ""
    elif name == "render_chart" and result.chart:
        record.update({
            "chart_id": result.chart.get("id"),
            "title": result.chart.get("title"),
        })
    if payload.get("error"):
        record["error"] = str(payload["error"])[:300]
    return record


def _collect_warnings(executor: ToolExecutor, answer: str) -> list[dict]:
    warnings: list[dict] = []
    seen: set[tuple[str, str]] = set()

    def add(code: str, message: str, **extra) -> None:
        marker = (code, message)
        if marker in seen:
            return
        seen.add(marker)
        warnings.append({"code": code, "message": message, **extra})

    for chart in executor.charts:
        for warning in chart.get("warnings") or []:
            add("CHART_TRUNCATED", warning)
    if executor.queries and not executor.charts:
        add("CHART_MISSING", "本次分析没有生成图表，建议补充图表呈现。")

    facts = extract_key_facts(executor.queries)
    for issue in check_numbers(answer, facts):
        add(
            issue["code"],
            f"{issue['note']}：{issue.get('column') or issue['key']} 期望 "
            f"{issue['expected']:g}",
            expected=issue["expected"],
            column=issue.get("column"),
            step=issue.get("step"),
        )
    return warnings


def run_analysis(
    llm: LLMClient,
    *,
    sys_conn,
    sales_conn,
    user_id: int,
    domain_id: int,
    ask_id: int,
    question: str,
    schema: dict,
    domains: list[DomainScope] | None = None,
    history: list[dict] | None = None,
    memory_block: str | None = None,
    max_steps: int = MAX_STEPS,
    max_sql_calls: int = depths.DEFAULT_MAX_SQL_CALLS,
    deadline_seconds: float = DEADLINE_SECONDS,
    on_step=None,
    on_event=None,
) -> RunResult:
    started = time.monotonic()
    deadline = started + float(deadline_seconds)
    executor = ToolExecutor(
        sys_conn=sys_conn,
        sales_conn=sales_conn,
        user_id=user_id,
        domain_id=domain_id,
        schema=schema,
        ask_id=ask_id,
        domains=domains,
        max_sql_calls=max_sql_calls,
    )
    multi_domain = bool(domains) and len(domains) > 1
    catalog = catalog_texts(domains) if multi_domain else catalog_text(schema)
    messages: list[dict] = [
        {
            "role": "system",
            "content": prompts.build_system_prompt(
                catalog,
                history,
                memory_block=memory_block,
                multi_domain=multi_domain,
                max_steps=max_steps,
                max_sql_calls=max_sql_calls,
            ),
        },
        {"role": "user", "content": question},
    ]

    prompt_tokens = 0
    completion_tokens = 0
    steps: list[dict] = []
    answer: str | None = None
    nudged = False

    for step_no in range(1, max_steps + 1):
        if time.monotonic() > deadline:
            raise AgentError("分析超时，请稍后重试")

        remaining = max_steps - step_no
        if remaining <= 2:
            messages.append({
                "role": "user",
                "content": _budget_reminder(remaining, len(executor.charts)),
            })

        draft: list[str] = []

        def _on_text(delta: str) -> None:
            draft.append(delta)
            if on_event is not None:
                # 前端按「全量替换」渲染，断线重连不会把两次尝试拼在一起
                on_event({"type": "text", "text": "".join(draft)})

        def _on_reset() -> None:
            had_draft = bool(draft)
            draft.clear()
            if had_draft and on_event is not None:
                on_event({"type": "text", "text": ""})

        # 长档位会累积大量工具结果：先压缩旧结果，再交给模型。
        compaction.compact_messages(messages)

        try:
            reply = llm.complete(
                messages,
                tools=TOOL_SPECS,
                temperature=0,
                max_tokens=LLM_MAX_TOKENS,
                timeout=LLM_TIMEOUT,
                stream=True,
                on_text=_on_text,
                on_reset=_on_reset,
            )
        except LLMError as e:
            raise AgentError(str(e)) from e

        # 有进展就续期：只有长时间没有任何产出才算超时
        deadline = time.monotonic() + float(deadline_seconds)
        prompt_tokens += int(reply.prompt_tokens or 0)
        completion_tokens += int(reply.completion_tokens or 0)

        if not reply.tool_calls:
            text = (reply.text or "").strip()
            if text:
                answer = text
                if on_event is not None:
                    # 收尾再发一次完整文本，确保即使没有增量回调也有最终值
                    on_event({"type": "text", "text": text})
                break
            _on_reset()
            if nudged:
                raise AgentError("模型没有给出结论，请重新提问")
            nudged = True
            messages.append({
                "role": "user",
                "content": "请基于已有查询结果直接给出最终结论；不要只回复寒暄。",
            })
            continue

        # 带 tool_calls 的文本只是「过程说明」，不是结论：转成 note 并清掉草稿
        preamble = (reply.text or "").strip()
        if preamble and on_event is not None:
            on_event({"type": "note", "text": preamble})
        _on_reset()

        messages.append({
            "role": "assistant",
            "content": reply.text or "",
            "tool_calls": reply.tool_calls,
        })
        for call in reply.tool_calls:
            name = str(call.get("name") or "")
            arguments = call.get("arguments") or {}
            result = executor.execute(name, arguments)
            messages.append({
                "role": "tool",
                "tool_call_id": str(call.get("id") or ""),
                "content": result.text,
            })
            steps.append(_step_record(step_no, name, arguments, result))
            if on_event is not None:
                on_event({"type": "step", "step": steps[-1], "index": len(steps) - 1})
            if on_step is not None:
                on_step()
            payload = _payload(result.text)
            if payload.get("fatal"):
                raise AgentError(str(payload.get("error") or "分析无法继续"))

    if answer is None:
        raise AgentError("分析步数已达上限，未得到结论")

    warnings = _collect_warnings(executor, answer)
    context = {
        "question": question,
        "answer_md": answer[:1500],
        "queries": [
            {
                "sql": step.sql[:500],
                "purpose": step.purpose,
                "row_count": len(step.rows),
                "domain_id": step.domain_id,
                "domain_name": step.domain_name,
            }
            for step in executor.queries[-5:]
        ],
    }
    return RunResult(
        answer_md=answer,
        charts=list(executor.charts),
        steps=steps,
        context=context,
        warnings=warnings,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        cost_ms=int((time.monotonic() - started) * 1000),
    )
