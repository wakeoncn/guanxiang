"""图表规格 → 真实数据（代码派生，模型不抄数）。

模型只提交 `type/title/source_step/x/series[{name,column}]`；标签与数值
全部从该次 `run_query` 的 `columns/rows` 读取。这样即使模型口算/抄数出错，
图表也不可能被带偏（实验里曾出现 205.4 万 vs 249.71 万）。
"""

from __future__ import annotations

from app.web_agent.tools import QueryStep

CHART_TYPES = {"line", "bar", "hbar", "pie"}
MAX_CHARTS = 3
MIN_POINTS = 2
MAX_POINTS = 20
MAX_SERIES = 4


def _to_float(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def build_chart(
    queries: list[QueryStep],
    args: dict,
    *,
    existing: int = 0,
) -> tuple[dict | None, str | None]:
    """返回 (chart, None) 或 (None, 中文错误原因)。"""
    if existing >= MAX_CHARTS:
        return None, f"本次分析已达 {MAX_CHARTS} 张图表上限，请用已有图表呈现"

    chart_type = str(args.get("type") or "").strip()
    if chart_type not in CHART_TYPES:
        return None, "图表类型必须是 line/bar/hbar/pie 之一"
    title = str(args.get("title") or "").strip()
    if not title:
        return None, "图表标题不能为空（标题要自带洞察）"

    try:
        source_step = int(args.get("source_step"))
    except (TypeError, ValueError):
        return None, "source_step 必须是整数（第几次 run_query，从 1 起）"
    step = next((q for q in queries if q.index == source_step), None)
    if step is None:
        available = [q.index for q in queries]
        return None, (
            f"source_step={source_step} 不存在；可用步骤：{available or '无'}"
        )
    if step.error:
        return None, f"第 {source_step} 次查询执行失败，不能用它画图：{step.error}"

    x = str(args.get("x") or "").strip()
    if x not in step.columns:
        return None, (
            f"x 列「{x}」不在第 {source_step} 次查询结果中；"
            f"可用列：{'、'.join(step.columns) or '无'}"
        )

    raw_series = args.get("series")
    if not isinstance(raw_series, list) or not raw_series:
        return None, "series 不能为空"
    if len(raw_series) > MAX_SERIES:
        return None, f"最多 {MAX_SERIES} 个系列"
    if chart_type == "pie" and len(raw_series) > 1:
        return None, "饼图只支持一个系列（占比构成）"

    series_specs: list[tuple[str, str]] = []
    for index, item in enumerate(raw_series):
        if not isinstance(item, dict):
            return None, "series 的每一项必须是 {name, column}"
        column = str(item.get("column") or "").strip()
        if column not in step.columns:
            return None, (
                f"系列列「{column}」不在第 {source_step} 次查询结果中；"
                f"可用列：{'、'.join(step.columns) or '无'}"
            )
        name = str(item.get("name") or "").strip() or f"系列{index + 1}"
        series_specs.append((name, column))

    rows = step.rows[:MAX_POINTS]
    labels = ["" if row.get(x) is None else str(row.get(x)) for row in rows]
    values: list[dict] = []
    for name, column in series_specs:
        numbers: list[float] = []
        for row in rows:
            value = _to_float(row.get(column))
            if value is None:
                return None, (
                    f"列「{column}」存在不是数值的内容（如 {row.get(column)!r}），无法画图"
                )
            numbers.append(value)
        values.append({"name": name, "values": numbers})

    if len(labels) < MIN_POINTS:
        return None, f"至少需要 {MIN_POINTS} 个数据点才能画图"

    warnings: list[str] = []
    if len(step.rows) > MAX_POINTS:
        warnings.append(f"数据点超过 {MAX_POINTS} 个，已截断为前 {MAX_POINTS} 个")

    chart = {
        "id": f"ch{existing + 1}",
        "type": chart_type,
        "title": title,
        "subtitle": str(args.get("subtitle") or "").strip(),
        "unit": str(args.get("unit") or "").strip(),
        "insight": str(args.get("insight") or "").strip(),
        "source_step": source_step,
        "labels": labels,
        "series": values,
        "point_count": len(labels),
        "warnings": warnings,
    }
    return chart, None
