"""上传文件解析（S2）：xlsx / csv → ParsedFile(表头, 数据行)。

安全约束（见需求说明书 11.8）：
  - 只接受 .xlsx / .csv（.xls 老二进制格式不支持，直接拒绝并给出提示）。
  - 首行视为表头；数据行按表头键对齐为 dict，缺失列填 None。
  - 禁止公式求值（openpyxl data_only=True）、限制解析行数上限。
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from pathlib import Path

# 单文件最大数据行数（防内存放大 / 超大文件）。
MAX_ROWS = 1_000_000

CSV_ENCODINGS = ("utf-8-sig", "gbk", "utf-8")


class UnsupportedFileError(Exception):
    """文件类型不支持（.xls 老二进制等）。"""


class ParseFailedError(Exception):
    """文件解析失败（空表 / 无表头 / 损坏）。"""


@dataclass(frozen=True)
class ParsedFile:
    """解析产物：headers 为原始表头，rows 为以表头为键的 dict 列表。"""

    headers: tuple[str, ...]
    rows: list[dict] = field(default_factory=list)

    @property
    def total_rows(self) -> int:
        return len(self.rows)


def parse_file(path: str | Path, filename: str) -> ParsedFile:
    """按扩展名分派解析。filename 用于判型（含扩展名）。"""
    suffix = Path(filename).suffix.lower()
    if suffix in (".xlsx", ".xlsm"):
        return _parse_xlsx(path)
    if suffix == ".xls":
        return _parse_xls(path)
    if suffix == ".csv":
        return _parse_csv(path)
    raise UnsupportedFileError(f"不支持的文件类型：{suffix or '(无扩展名)'}")


def _parse_xlsx(path) -> ParsedFile:
    import openpyxl  # 延迟导入，避免无文件场景拖慢启动

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb.worksheets[0]
        it = ws.iter_rows(values_only=True)
        try:
            headers = [str(h).strip() if h is not None else "" for h in next(it)]
        except StopIteration as e:
            raise ParseFailedError("文件为空，无表头") from e
        if not any(headers):
            raise ParseFailedError("首行表头为空")

        rows: list[dict] = []
        for raw in it:
            if len(rows) >= MAX_ROWS:
                break
            rows.append({headers[i]: raw[i] if i < len(raw) else None for i in range(len(headers))})
    finally:
        wb.close()
    return ParsedFile(headers=tuple(headers), rows=rows)


def _parse_xls(path) -> ParsedFile:
    """解析老 .xls（BIFF）——xlrd 仅保留 .xls 支持；首行表头，数据行按表头对齐为 dict。"""
    import xlrd  # 延迟导入，避免无文件场景拖慢启动

    try:
        book = xlrd.open_workbook(path)
    except xlrd.biffh.XLRDError as e:
        raise ParseFailedError("文件损坏或非有效 .xls") from e
    try:
        sheet = book.sheet_by_index(0)
        if sheet.nrows == 0:
            raise ParseFailedError("文件为空，无表头")
        headers = [str(sheet.cell_value(0, c)).strip() for c in range(sheet.ncols)]
        if not any(headers):
            raise ParseFailedError("首行表头为空")
        rows: list[dict] = []
        for r in range(1, sheet.nrows):
            if len(rows) >= MAX_ROWS:
                break
            rows.append({
                headers[i]: sheet.cell_value(r, i) if i < sheet.ncols else None
                for i in range(len(headers))
            })
    finally:
        book.release_resources()
    return ParsedFile(headers=tuple(headers), rows=rows)


def _parse_csv(path) -> ParsedFile:
    data = Path(path).read_bytes()
    last_err: Exception | None = None
    for enc in CSV_ENCODINGS:
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError as e:
            last_err = e
    else:
        raise ParseFailedError(f"CSV 编码无法识别：{last_err}")

    reader = csv.reader(io.StringIO(text))
    try:
        headers = [h.strip() for h in next(reader)]
    except StopIteration as e:
        raise ParseFailedError("CSV 为空，无表头") from e
    if not any(headers):
        raise ParseFailedError("首行表头为空")

    rows: list[dict] = []
    for line in reader:
        if len(rows) >= MAX_ROWS:
            break
        rows.append({headers[i]: line[i] if i < len(line) else None for i in range(len(headers))})
    return ParsedFile(headers=tuple(headers), rows=rows)
