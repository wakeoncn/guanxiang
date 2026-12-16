"""数字回查（软校验）。

移植自实验 `p2_agent_charts.py` 的 `extract_key_facts` / `check_numbers`：
从**单行**查询结果抽取汇总值，检查最终答案里是否出现对应数字。

刻意保持「软」：
  - 只提示，不改数、不阻断；
  - 答案里一个数字都没有时不做判断（可能是「无数据」类回答）；
  - 正确的加法（只给合计不给分项）也可能提示——实验已证明无法可靠区分，
    宁可多提示一句，也不让代码去猜。
"""

from __future__ import annotations

import re
from typing import Any

from app.web_agent.tools import QueryStep

NUMBER_RE = re.compile(r"-?\d+(?:,\d{3})*(?:\.\d+)?")
# 答案常以「万/亿」表述，而查询返回元；按常见量级换算后再比对
SCALES = (1.0, 1e4, 1e8, 1e-4, 1e-8)
TOLERANCE = 0.02
MIN_ABS = 1.0


def _to_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def extract_key_facts(queries: list[QueryStep]) -> list[dict]:
    """单行结果里的数值 = 可用于核对的汇总值（多行明细不做硬核对）。"""
    facts: list[dict] = []
    seen: set[tuple[int, str, float]] = set()
    for step in queries:
        if step.error or len(step.rows) != 1:
            continue
        for column, value in (step.rows[0] or {}).items():
            number = _to_float(value)
            if number is None or abs(number) <= 0.01:
                continue
            marker = (step.index, str(column), number)
            if marker in seen:
                continue
            seen.add(marker)
            facts.append({
                "key": f"step{step.index}.{column}",
                "column": str(column),
                "step": step.index,
                "value": number,
            })
    return facts


def check_numbers(
    answer: str,
    facts: list[dict],
    *,
    tol: float = TOLERANCE,
) -> list[dict]:
    """返回未能在答案中对上的关键数字（只含提示信息，不含改数动作）。"""
    if not answer:
        return []
    candidates = [
        float(match.group(0).replace(",", ""))
        for match in NUMBER_RE.finditer(answer)
    ]
    if not candidates:
        # 定性回答（如「无可见数据」）没有数字可核，不制造噪音
        return []

    issues: list[dict] = []
    for fact in facts:
        value = float(fact["value"])
        if abs(value) <= MIN_ABS:
            continue
        allowed = max(abs(value) * tol, 0.05)
        hit = any(
            abs(candidate * scale - value) <= allowed
            for candidate in candidates
            for scale in SCALES
        )
        if hit:
            continue
        issues.append({
            "code": "NUMBER_CHECK",
            "key": fact["key"],
            "column": fact.get("column"),
            "step": fact.get("step"),
            "expected": value,
            "note": "答案中未见该值，可能被心算/抄写替代，请核对",
        })
    return issues
