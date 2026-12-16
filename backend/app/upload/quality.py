"""上传质量预检（S4）与单元格值转换（S7 写入前）。

规则型、纯函数、无 IO。LLM 质量报告作为可选增强（pipeline 里以 llm 注入，
不传则跳过），核心校验始终为规则型，确保可测与稳定。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

ERROR_REQUIRED = "REQUIRED_MISSING"
ERROR_TYPE = "BAD_TYPE"
ERROR_ENUM = "INVALID_ENUM"


@dataclass(frozen=True)
class QualityIssue:
    """单条质量/类型问题（行号对齐 Excel 数据行，从 2 起）。"""

    row_no: int
    column: str | None
    code: str
    msg: str


@dataclass(frozen=True)
class QualityReport:
    total_rows: int
    issues: tuple[QualityIssue, ...] = ()
    summary: str = ""

    @property
    def error_count(self) -> int:
        return len(self.issues)


def transform_value(value, data_type: str | None, transform: str | None):
    """按列映射规则转换单元格值，返回 (ok, 转换后值, 错误文案)。"""
    if value is None or value == "":
        return True, None, None
    s = str(value).strip()
    if transform:
        if "trim" in transform:
            s = s.strip()
        if "uppercase" in transform:
            s = s.upper()
        # date: 转换占位——首版原样保留字符串，日期归一化待业务确认后补。
    if data_type == "int":
        try:
            return True, int(float(s)), None
        except (ValueError, TypeError):
            return False, None, "非整数"
    if data_type == "decimal":
        try:
            return True, Decimal(s), None
        except InvalidOperation:
            return False, None, "非数字"
    return True, s, None


def transform_rows(
    rows: list[dict],
    column_mapping: dict[str, str],
    column_types: dict[str, str],
    required_columns: tuple[str, ...],
) -> tuple[list[dict], list[QualityIssue]]:
    """整批行转换：返回 (可写入的业务行列表, 失败问题列表)。

    业务行以 db_col 为键、已转换；缺可选列填 None。失败行不进 good，逐条记录问题。
    """
    good: list[dict] = []
    issues: list[QualityIssue] = []
    for idx, row in enumerate(rows, start=2):
        db_row: dict[str, object] = {}
        failed = False
        for file_col, db_col in column_mapping.items():
            value = row.get(file_col)
            is_required = db_col in required_columns
            if is_required and (value is None or str(value).strip() == ""):
                issues.append(QualityIssue(idx, file_col, ERROR_REQUIRED, f"必填列 {file_col} 为空"))
                failed = True
                continue
            ok, converted, err = transform_value(value, column_types.get(db_col), None)
            if not ok:
                issues.append(QualityIssue(idx, file_col, ERROR_TYPE, err or "类型错误"))
                failed = True
                continue
            db_row[db_col] = converted
        if not failed:
            good.append(db_row)
    return good, issues


def check_quality(rows, column_mapping, column_types, required_columns) -> QualityReport:
    """规则型质量预检：必填缺失 + 类型错（供 S4 报告，不阻断）。"""
    _, issues = transform_rows(rows, column_mapping, column_types, required_columns)
    return QualityReport(
        total_rows=len(rows),
        issues=tuple(issues),
        summary=summarize_issues(len(rows), issues),
    )


def summarize_issues(total_rows: int, issues: list[QualityIssue]) -> str:
    """生成质量报告的自然语言摘要（规则型；LLM 可覆盖）。"""
    if not issues:
        return f"共 {total_rows} 行，未发现必填缺失或类型异常。"
    required = sum(1 for i in issues if i.code == ERROR_REQUIRED)
    type_err = sum(1 for i in issues if i.code == ERROR_TYPE)
    return f"共 {total_rows} 行，其中必填缺失 {required} 处、类型异常 {type_err} 处。"


def profile_columns(
    rows: list[dict],
    column_mapping: dict[str, str],
    column_types: dict[str, str],
    sample_limit: int = 5,
) -> list[dict]:
    """列级画像：空值率 / 类型 / 唯一值数 / 示例值（供预检报告展示）。"""
    total = len(rows)
    profiles: list[dict] = []
    for file_col, db_col in column_mapping.items():
        non_null = 0
        seen: set[str] = set()
        samples: list[str] = []
        for row in rows:
            v = row.get(file_col)
            if v is None or str(v).strip() == "":
                continue
            non_null += 1
            key = str(v)
            if key not in seen:
                seen.add(key)
                if len(samples) < sample_limit:
                    samples.append(key[:50])
        profiles.append({
            "file_column": file_col,
            "db_column": db_col,
            "data_type": column_types.get(db_col),
            "null_rate": round((total - non_null) / total, 4) if total else 0.0,
            "unique_count": len(seen),
            "samples": samples,
        })
    return profiles
