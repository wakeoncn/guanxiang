"""分析循环的工具定义与执行。

工具只有四个（移植自实验 `p1_agent.py` / `p2_agent_charts.py`）：

  list_tables     域内表清单          —— 先看有什么
  describe_table  列/注释/示例值       —— 写 SQL 前核对，禁止臆造字段
  run_query       单条只读 SELECT      —— **唯一**执行入口，走 run_analysis_query
  render_chart    分析中提交图表规格   —— 数值由代码从真实结果行读取

执行层不新增 SQL 执行器：权限、表/列白名单、维度注入、超时、行数上限、
审计全部由 `run_analysis_query` 继承。这里只负责「把结果变成模型能读的
小份预览」，完整结果留在内存供图表与数字核对。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.analysis.service import (
    AnalysisIdentityError,
    AnalysisPermissionError,
    AnalysisSqlError,
    run_analysis_query,
)
from app.errors import mysql_error_hint, sanitize
from app.query.validator import extract_tables, parse

logger = logging.getLogger(__name__)

PREVIEW_ROWS = 50
MAX_CELL_CHARS = 200
MAX_TOOL_RESULT_CHARS = 12000
MAX_SQL_CHARS = 20000
MAX_SQL_CALLS = 18
MAX_SAME_SQL_FAILURES = 3

SQL_ERROR_HINT = (
    "SQL 未通过校验。常见原因：表名/列名不在白名单、用了 SELECT *、写了 UNION、"
    "跨库表名、非 SELECT 语句。请调 describe_table 核对字段后重写。"
)

DENIED_MESSAGE = (
    "当前账号在该数据域没有可见数据（权限范围为空）。"
    "只能说明「无可见数据」，不能编造任何数字或趋势。"
)

TOOL_SPECS: list[dict] = [
    {
        "name": "list_tables",
        "description": (
            "列出数据域内可用的表及其业务含义。目录可能包含多个数据域时，"
            "按域分组返回。不确定有哪些表时先调用。"
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "describe_table",
        "description": (
            "查看某张表的字段、中文注释、示例值。写 SQL 前必须调用，不要臆造字段名。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "table": {"type": "string", "description": "表名（来自 list_tables）"},
            },
            "required": ["table"],
        },
    },
    {
        "name": "run_query",
        "description": (
            "执行一条只读 SELECT（可用 CTE）。表名/列名必须来自目录或 describe_table。"
            "一条 SQL 只能查询一个数据域的表；需要多个域时请分别调用，再合并结论。"
            "结果超过 1000 行会截断，统计类查询请自行聚合，明细查询请自带 LIMIT。"
            "引用的数字必须是某次 run_query 的原始返回值，禁止心算或累加。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "sql": {"type": "string", "description": "单条 SELECT 语句"},
                "purpose": {"type": "string", "description": "一句话说明这次查询目的"},
            },
            "required": ["sql"],
        },
    },
    {
        "name": "render_chart",
        "description": (
            "在分析过程中提交一张图表规格。数值由平台从 source_step 指向的那次查询的"
            "真实结果行读取，你只给列名。每个有数据的分析至少 1 张、最多 3 张；"
            "标题要自带洞察，图与表互补。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "type": {
                    "type": "string",
                    "enum": ["line", "bar", "hbar", "pie"],
                    "description": "趋势 line / 分类 bar / 排名 hbar / 占比 pie",
                },
                "title": {"type": "string", "description": "图表标题（带结论，如「华东连续三月下滑」）"},
                "subtitle": {"type": "string", "description": "副标题（口径/期间），可空"},
                "unit": {"type": "string", "description": "数值单位，如 万元"},
                "insight": {"type": "string", "description": "一句话图注（读图要点）"},
                "source_step": {
                    "type": "integer",
                    "description": "数据来自第几次 run_query（从 1 起，对应返回的 source_step）",
                },
                "x": {"type": "string", "description": "横轴/分类列名"},
                "series": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string", "description": "图例名"},
                            "column": {"type": "string", "description": "数值列名"},
                        },
                        "required": ["name", "column"],
                    },
                    "description": "一个或多个数值系列",
                },
            },
            "required": ["type", "title", "source_step", "x", "series"],
        },
    },
]

TOOL_NAMES = {spec["name"] for spec in TOOL_SPECS}

MULTI_DOMAIN_RULE = (
    "一条 run_query 只能查询一个数据域的表，禁止跨域 JOIN；"
    "请按数据域分别查询，再在结论中合并。"
)


@dataclass(frozen=True)
class DomainScope:
    """一个数据域在本次分析里的三件东西：标识、目录、业务连接。"""

    domain_id: int
    schema: dict
    conn: Any

    @property
    def domain_name(self) -> str:
        return str((self.schema.get("domain") or {}).get("domain_name") or "")


@dataclass
class QueryStep:
    """一次真实执行的 run_query（完整结果只在进程内，供图表与数字核对）。"""

    index: int
    sql: str
    purpose: str
    columns: list[str] = field(default_factory=list)
    rows: list[dict] = field(default_factory=list)
    truncated: bool = False
    cost_ms: int = 0
    permission_scope: str = ""
    error: str | None = None
    domain_id: int = 0
    domain_name: str = ""

    def summary(self) -> dict:
        """落库用摘要：不含完整结果行。"""
        return {
            "source_step": self.index,
            "sql": self.sql,
            "purpose": self.purpose,
            "row_count": len(self.rows),
            "truncated": self.truncated,
            "cost_ms": self.cost_ms,
            "error": self.error,
            "domain_id": self.domain_id,
            "domain_name": self.domain_name,
        }


@dataclass
class ToolResult:
    text: str
    query: QueryStep | None = None
    chart: dict | None = None


def catalog_text(schema: dict) -> str:
    """紧凑目录：域/表/列/指标一次给全，让多数问题不必来回查结构。"""
    domain = schema.get("domain") or {}
    lines = [
        f"[数据域] {domain.get('domain_name') or ''}"
        f"（{domain.get('domain_code') or ''}）"
    ]
    for table in schema.get("tables") or []:
        name = table.get("table_name") or ""
        business = table.get("business_name") or ""
        extra = []
        if table.get("channel"):
            extra.append(f"渠道 {table['channel']}")
        if table.get("date_range"):
            extra.append(f"期间 {table['date_range']}")
        if table.get("entity_bearing"):
            extra.append("受行级权限约束")
        suffix = f"（{'；'.join(extra)}）" if extra else ""
        lines.append(f"[表] {name}｜{business}{suffix}")
        columns = table.get("columns") or []
        if columns:
            parts = []
            for column in columns:
                piece = column.get("column_name") or ""
                comment = column.get("column_comment")
                if comment:
                    piece += f"({comment})"
                sample = column.get("sample_values")
                if sample:
                    piece += f" 例:{str(sample)[:40]}"
                parts.append(piece)
            lines.append("  列：" + "、".join(parts))
    metrics = schema.get("metrics") or []
    if metrics:
        lines.append("[指标口径]")
        for metric in metrics:
            lines.append(
                f"- {metric.get('metric_name') or ''}：{metric.get('definition') or ''}"
            )
    disabled = schema.get("disabled_metrics") or []
    if disabled:
        lines.append("[停用指标] " + "、".join(str(x) for x in disabled))
    hint = schema.get("dialect_hint")
    if not hint and schema.get("dialect"):
        from app.datasource.dialect import dialect_hint

        hint = dialect_hint(schema.get("dialect"))
    if hint:
        lines.append(str(hint))
    return "\n".join(lines)


def catalog_texts(scopes: list[DomainScope]) -> str:
    """多域目录：每域一段独立目录，外加一条不可跨域查询的纪律。

    单域不走这里（`catalog_text` 的输出必须与改动前字节一致）。
    """
    parts = [catalog_text(scope.schema) for scope in scopes]
    parts.append(
        f"[多数据域] 共 {len(scopes)} 个数据域，上述各段相互独立；"
        + MULTI_DOMAIN_RULE
        + "按域陈述并标注域名，不同口径的数字不要直接相加。"
    )
    return "\n\n".join(parts)


def _clip_cell(value: Any) -> Any:
    if value is None or isinstance(value, (int, float, bool)):
        return value
    if isinstance(value, (datetime, date)):
        return value.isoformat(sep=" ") if isinstance(value, datetime) else value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    text = str(value)
    return text if len(text) <= MAX_CELL_CHARS else text[:MAX_CELL_CHARS] + "…"


def _preview(step: QueryStep) -> str:
    """序列化工具结果；超长时优先丢弃预览行，不截断 SQL/计数等关键信息。"""
    rows = [
        {column: _clip_cell(row.get(column)) for column in step.columns}
        for row in step.rows[:PREVIEW_ROWS]
    ]
    payload: dict = {
        "source_step": step.index,
        "columns": step.columns,
        "row_count": len(step.rows),
        "truncated": step.truncated,
        "cost_ms": step.cost_ms,
        "rows": rows,
    }
    if step.domain_id:
        payload["domain_id"] = step.domain_id
        payload["domain_name"] = step.domain_name
    if len(step.rows) > len(rows):
        payload["note"] = f"仅回传前 {len(rows)} 行；完整结果已留在平台，可直接用于图表与核对。"
    text = json.dumps(payload, ensure_ascii=False, default=str)
    while len(text) > MAX_TOOL_RESULT_CHARS and payload["rows"]:
        payload["rows"] = payload["rows"][: max(1, len(payload["rows"]) // 2)]
        if len(payload["rows"]) == 1 and len(text) > MAX_TOOL_RESULT_CHARS:
            payload["rows"] = []
        payload["note"] = "结果过大，预览行已进一步减少；统计请用 SQL 聚合。"
        text = json.dumps(payload, ensure_ascii=False, default=str)
    return text


class ToolExecutor:
    """一次提问对应的工具执行器（不跨任务复用）。"""

    def __init__(
        self,
        *,
        sys_conn,
        sales_conn,
        user_id: int,
        domain_id: int,
        schema: dict,
        ask_id: int,
        domains: list[DomainScope] | None = None,
        max_sql_calls: int = MAX_SQL_CALLS,
    ) -> None:
        self.sys_conn = sys_conn
        self.sales_conn = sales_conn
        self.user_id = int(user_id)
        self.domain_id = int(domain_id)
        self.schema = schema
        self.ask_id = int(ask_id)
        self.max_sql_calls = int(max_sql_calls)
        # 主域（domain_id/schema/sales_conn）始终保留，旧调用方与单域行为不变。
        self.domains = list(domains) if domains else [
            DomainScope(domain_id=self.domain_id, schema=schema, conn=sales_conn)
        ]
        self._primary = self.domains[0]
        self.queries: list[QueryStep] = []
        self.charts: list[dict] = []
        self._by_sql: dict[str, QueryStep] = {}
        self._failures: dict[str, int] = {}

    @property
    def sql_calls(self) -> int:
        return len(self.queries)

    @property
    def multi_domain(self) -> bool:
        return len(self.domains) > 1

    def execute(self, name: str, arguments: dict | None = None) -> ToolResult:
        args = arguments or {}
        if name == "list_tables":
            return self._list_tables()
        if name == "describe_table":
            return self._describe_table(args)
        if name == "run_query":
            return self._run_query(args)
        if name == "render_chart":
            return self._render_chart(args)
        return ToolResult(json.dumps(
            {"error": f"未知工具：{name}", "available": sorted(TOOL_NAMES)},
            ensure_ascii=False,
        ))

    # ---- 结构工具 ----

    def _list_tables(self) -> ToolResult:
        if not self.multi_domain:
            tables = [
                {
                    "table_name": table.get("table_name"),
                    "business_name": table.get("business_name"),
                }
                for table in self.schema.get("tables") or []
            ]
            return ToolResult(json.dumps({"tables": tables}, ensure_ascii=False))

        groups: list[dict] = []
        flat: list[dict] = []
        for scope in self.domains:
            tables = [
                {
                    "table_name": table.get("table_name"),
                    "business_name": table.get("business_name"),
                }
                for table in scope.schema.get("tables") or []
            ]
            groups.append({
                "domain_id": scope.domain_id,
                "domain_name": scope.domain_name,
                "tables": tables,
            })
            flat.extend({
                **table,
                "domain_id": scope.domain_id,
                "domain_name": scope.domain_name,
            } for table in tables)
        return ToolResult(json.dumps(
            {"domains": groups, "tables": flat}, ensure_ascii=False
        ))

    def _describe_table(self, args: dict) -> ToolResult:
        wanted = str(args.get("table") or "").strip()
        scope, table = self._find_table(wanted)
        if table is None:
            available = [
                t.get("table_name")
                for scope_ in self.domains
                for t in scope_.schema.get("tables") or []
            ]
            return ToolResult(json.dumps(
                {
                    "error": f"表不存在：{wanted}",
                    "available": available,
                },
                ensure_ascii=False,
            ))
        payload = {
            "table_name": table.get("table_name"),
            "business_name": table.get("business_name"),
            "columns": [
                {
                    "column_name": column.get("column_name"),
                    "column_comment": column.get("column_comment"),
                    "sample_values": str(column.get("sample_values") or "")[:80],
                }
                for column in table.get("columns") or []
            ],
        }
        if self.multi_domain:
            payload["domain_id"] = scope.domain_id
            payload["domain_name"] = scope.domain_name
        return ToolResult(json.dumps(payload, ensure_ascii=False))

    def _find_table(self, name: str) -> tuple[DomainScope, dict | None]:
        """表名在目录里全局唯一；同名（全局表）优先主域。"""
        for scope in self.domains:
            for table in scope.schema.get("tables") or []:
                if table.get("table_name") == name:
                    return scope, table
        return self._primary, None

    def _domains_with_table(self, name: str) -> list[DomainScope]:
        return [
            scope for scope in self.domains
            if any(
                table.get("table_name") == name
                for table in scope.schema.get("tables") or []
            )
        ]

    # ---- 查询工具 ----

    def _domain_for_sql(self, sql: str) -> tuple[DomainScope, str | None]:
        """多域时按 SQL 引用的表决定走哪个域；单域永远返回主域。"""
        if not self.multi_domain:
            return self._primary, None
        try:
            tables = extract_tables(parse(sql))
        except Exception:  # noqa: BLE001 —— 语法问题交给模型改写，不裸抛
            return self._primary, "SQL 无法解析：请检查语法后重写。"

        # 只让「只属于一个域」的表参与选域；全局表/未知表跟随已选中的域。
        specific = [
            owners[0]
            for name in sorted(tables)
            if len(owners := self._domains_with_table(name)) == 1
        ]
        if not specific:
            return self._primary, None
        target = specific[0]
        others = [s for s in specific if s.domain_id != target.domain_id]
        if others:
            names = "、".join(dict.fromkeys(
                s.domain_name or f"数据域 {s.domain_id}"
                for s in [target, *others]
            ))
            return self._primary, (
                f"{MULTI_DOMAIN_RULE}本次 SQL 涉及：{names}。"
            )
        return target, None

    def _route_failure(self, sql: str, detail: str) -> ToolResult:
        count = self._failures.get("route:" + sql, 0) + 1
        self._failures["route:" + sql] = count
        hint = MULTI_DOMAIN_RULE
        if count >= MAX_SAME_SQL_FAILURES:
            hint += "同一 SQL 已连续 3 次涉及多个数据域，请停止重试，按域分别查询后作答。"
        return ToolResult(json.dumps(
            {"error": detail, "hint": hint, "failure_count": count},
            ensure_ascii=False,
        ))

    def _run_query(self, args: dict) -> ToolResult:
        sql = str(args.get("sql") or "").strip()
        purpose = str(args.get("purpose") or "").strip()[:200]
        if not sql:
            return ToolResult(json.dumps({"error": "sql 为空"}, ensure_ascii=False))
        if len(sql) > MAX_SQL_CHARS:
            return ToolResult(json.dumps(
                {"error": f"SQL 过长（超过 {MAX_SQL_CHARS} 字符），请简化后重试"},
                ensure_ascii=False,
            ))
        scope, route_error = self._domain_for_sql(sql)
        if route_error:
            return self._route_failure(sql, route_error)
        if sql in self._by_sql:
            step = self._by_sql[sql]
            payload = json.loads(_preview(step))
            payload["reused"] = True
            payload["note"] = "相同 SQL 已执行过，直接复用结果（不重复审计）。"
            return ToolResult(json.dumps(payload, ensure_ascii=False), query=step)
        if self.sql_calls >= self.max_sql_calls:
            return ToolResult(json.dumps(
                {
                    "error": (
                        f"查询次数已达上限（{self.max_sql_calls} 次），"
                        "请基于已有结果给结论"
                    )
                },
                ensure_ascii=False,
            ))

        try:
            data = run_analysis_query(
                self.sys_conn,
                scope.conn,
                user_id=self.user_id,
                domain_id=scope.domain_id,
                sql=sql,
                purpose=f"web_ask:{self.ask_id}",
                is_admin=False,
                api_key_id=None,
            )
        except AnalysisSqlError as e:
            return self._sql_failure(sql, "；".join(e.errors))
        except (AnalysisPermissionError, AnalysisIdentityError) as e:
            return ToolResult(json.dumps(
                {"error": str(e) or "没有执行该查询的权限", "fatal": True},
                ensure_ascii=False,
            ))
        except Exception as e:  # noqa: BLE001 —— 任何执行异常都回给模型，不裸抛
            # 只给类型名（如 OperationalError）对用户毫无帮助；给出脱敏后的原因，
            # 完整栈留在服务端日志里供管理员定位。
            logger.exception("Web 查询执行失败：ask=%s", self.ask_id)
            reason = mysql_error_hint(e) or sanitize(str(e)).strip() or type(e).__name__
            return ToolResult(json.dumps(
                {"error": f"查询执行失败：{reason[:200]}", "fatal": True},
                ensure_ascii=False,
            ))

        step = QueryStep(
            index=len(self.queries) + 1,
            sql=sql,
            purpose=purpose,
            columns=list(data.get("columns") or []),
            rows=list(data.get("rows") or []),
            truncated=bool(data.get("truncated")),
            cost_ms=int(data.get("cost_ms") or 0),
            permission_scope=str(data.get("permission_scope") or ""),
            domain_id=scope.domain_id,
            domain_name=scope.domain_name,
        )
        self.queries.append(step)
        self._by_sql[sql] = step

        if step.permission_scope == "denied":
            payload = json.loads(_preview(step))
            payload.update({"denied": True, "message": DENIED_MESSAGE})
            return ToolResult(json.dumps(payload, ensure_ascii=False), query=step)
        return ToolResult(_preview(step), query=step)

    def _sql_failure(self, sql: str, detail: str) -> ToolResult:
        count = self._failures.get(sql, 0) + 1
        self._failures[sql] = count
        hint = SQL_ERROR_HINT
        if count >= MAX_SAME_SQL_FAILURES:
            hint += "同一 SQL 已连续失败 3 次，请停止重试，换思路或基于已有结果作答。"
        payload = {
            "error": detail or "SQL 未通过校验",
            "hint": hint,
            "failure_count": count,
        }
        return ToolResult(json.dumps(payload, ensure_ascii=False))

    # ---- 图表工具 ----

    def _render_chart(self, args: dict) -> ToolResult:
        # 延迟导入：图表派生依赖具体结果行，单独成模块（T9）
        from app.web_agent import charts

        chart, error = charts.build_chart(self.queries, args, existing=len(self.charts))
        if error:
            return ToolResult(json.dumps({"error": error}, ensure_ascii=False))
        self.charts.append(chart)
        return ToolResult(
            json.dumps(
                {
                    "chart_id": chart["id"],
                    "type": chart["type"],
                    "points": len(chart["labels"]),
                    "series": [series["name"] for series in chart["series"]],
                },
                ensure_ascii=False,
            ),
            chart=chart,
        )
