"""上传入库接口（P4）。

  POST /api/upload                    —— S0–S5 预检（不写业务库），返回报告 + upload_no
  POST /api/upload/confirm            —— S6–S7 人工确认后写入（带 BATCH_ID）
  POST /api/upload/{batch_no}/rollback —— 按批次回滚

端点保持薄：S0 校验（扩展名/大小）+ 文件落盘在本层，S2–S9 业务在 app.upload.pipeline。
"""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import tempfile
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile

from app.admin.audit import (
    ACTION_UPLOAD_CONFIRM,
    ACTION_UPLOAD_DELETE,
    ACTION_UPLOAD_PREVIEW,
    ACTION_UPLOAD_ROLLBACK,
    record_admin_op,
)
from app.authz import INGEST_ROLES, require_roles
from app.deps import get_llm, get_sales_conn, get_sys_conn
from app.ratelimit import rate_limit
from app.schemas import UploadConfirmRequest
from app.upload.parser import UnsupportedFileError, ParseFailedError
from app.upload.pipeline import (
    BatchColumnMissingError,
    BatchNotFoundError,
    DuplicateDataError,
    DuplicateFileError,
    IdentifyFailedError,
    ImportBusyError,
    ImportLockUnavailableError,
    RollbackGuardError,
    UploadNotFoundError,
    UpsertKeyMissingError,
    confirm,
    delete_batch,
    get_upload,
    list_batches,
    preview,
    rollback,
)

router = APIRouter(prefix="/api/upload", tags=["upload"])

# 上传/确认/回滚：每 IP 30 次/分钟（写业务库，从严）
_upload_rate_limit = rate_limit(30, 60)

MAX_FILE_SIZE = 100 * 1024 * 1024  # 100MB
ALLOWED_EXTS = {".xlsx", ".xls", ".csv"}

STAGING_DIR = Path(os.getenv(
    "UPLOAD_STAGING_DIR", str(Path(tempfile.gettempdir()) / "guanxiang_upload")
))


def sanitize_filename(name: str) -> str:
    """文件名净化：去路径、仅保留安全字符，防路径穿越。"""
    base = Path(name or "").name
    cleaned = re.sub(r"[^\w.\-一-鿿]", "_", base)
    return cleaned or "upload.csv"


def _staged_path(upload_no: str, filename: str) -> Path:
    return STAGING_DIR / f"{upload_no}{Path(filename).suffix}"


def _check_ext_size(filename: str, size: int | None) -> None:
    suffix = Path(filename).suffix.lower()
    if suffix not in ALLOWED_EXTS:
        raise HTTPException(status_code=415, detail="仅支持 .xlsx / .xls / .csv")
    if size is not None and size > MAX_FILE_SIZE:
        raise HTTPException(status_code=413, detail="文件超过 100MB 上限")


def _save_staged(data: bytes, filename: str) -> tuple[Path, str]:
    STAGING_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STAGING_DIR / f"tmp_{secrets.token_hex(8)}{Path(filename).suffix}"
    tmp.write_bytes(data)
    return tmp, hashlib.sha256(data).hexdigest()


def _require_writable_source(sales_conn) -> None:
    """在入口处说清「这个源不能写」，别让写入在半路报驱动错误。"""
    kind = getattr(sales_conn, "driver", "mysql") or "mysql"
    if kind == "sqlite":
        raise HTTPException(
            status_code=409,
            detail="当前查询源是只读的 SQLite 演示数据源，不支持上传落库；"
            "请切换到可写的数据库查询源后再上传",
        )
    source = getattr(sales_conn, "source_row", None) or {}
    if source.get("supports_upload") is False:
        raise HTTPException(
            status_code=409,
            detail="当前数据源类型不支持上传落库，请更换查询源",
        )
    if int(source.get("read_only") or 0) == 1:
        raise HTTPException(
            status_code=409,
            detail="该数据源登记为只读，不能执行上传落库；"
            "请在「数据接入 → 数据源」取消只读后再试",
        )


@router.post("")
def upload_file(
    file: UploadFile = File(...),
    _rate=Depends(_upload_rate_limit),
    admin: dict = Depends(require_roles(*INGEST_ROLES)),
    sys_conn=Depends(get_sys_conn),
    sales_conn=Depends(get_sales_conn),
    llm=Depends(get_llm),
):
    _require_writable_source(sales_conn)
    filename = sanitize_filename(file.filename)
    _check_ext_size(filename, file.size)

    data = file.file.read()
    tmp_path, file_sha = _save_staged(data, filename)
    report = preview(
        tmp_path, filename, len(data), file_sha,
        sys_conn=sys_conn, sales_conn=sales_conn, admin_id=admin["admin_id"], llm=llm,
    )
    tmp_path.rename(_staged_path(report["upload_no"], filename))
    # 预检也留痕：确认/回滚都有记录，唯独预检没有的话，
    # 「这个文件是谁什么时候传的、识别成了哪张表」在审计里就断了半截
    record_admin_op(
        sys_conn,
        admin_id=admin["admin_id"], admin_role=admin["role"],
        action=ACTION_UPLOAD_PREVIEW, target=report["upload_no"],
        detail={
            "file_name": filename,
            "target_table": report.get("target_table"),
            "total_rows": report.get("quality", {}).get("total_rows"),
            "error_count": report.get("quality", {}).get("error_count"),
            "dup_hint_rows": report.get("duplicate", {}).get("hit_count"),
            "needs_confirm": report.get("needs_confirm"),
        },
    )
    return report


@router.post("/confirm")
def confirm_upload(
    req: UploadConfirmRequest,
    _rate=Depends(_upload_rate_limit),
    admin: dict = Depends(require_roles(*INGEST_ROLES)),
    sys_conn=Depends(get_sys_conn),
    sales_conn=Depends(get_sales_conn),
    llm=Depends(get_llm),
):
    _require_writable_source(sales_conn)
    upload = get_upload(sys_conn, req.upload_no)
    staged = _staged_path(req.upload_no, upload["file_name"])
    if not staged.exists():
        raise HTTPException(status_code=410, detail="暂存文件已过期或不存在，请重新上传")
    result = confirm(
        req.upload_no, staged,
        sys_conn=sys_conn, sales_conn=sales_conn, admin_id=admin["admin_id"], llm=llm,
    )
    record_admin_op(
        sys_conn,
        admin_id=admin["admin_id"], admin_role=admin["role"],
        action=ACTION_UPLOAD_CONFIRM, target=req.upload_no,
        detail={
            "batch_no": result.get("batch_no"),
            "target_table": result.get("target_table"),
            "mode": result.get("mode"),
            "success_rows": result.get("success_rows"),
            "inserted_rows": result.get("inserted_rows"),
            "updated_rows": result.get("updated_rows"),
        },
    )
    return result


@router.post("/{batch_no}/rollback")
def rollback_batch(
    batch_no: str,
    _rate=Depends(_upload_rate_limit),
    admin: dict = Depends(require_roles(*INGEST_ROLES)),
    sys_conn=Depends(get_sys_conn),
    sales_conn=Depends(get_sales_conn),
):
    _require_writable_source(sales_conn)
    result = rollback(
        batch_no,
        sys_conn=sys_conn, sales_conn=sales_conn, admin_id=admin["admin_id"],
    )
    record_admin_op(
        sys_conn,
        admin_id=admin["admin_id"], admin_role=admin["role"],
        action=ACTION_UPLOAD_ROLLBACK, target=batch_no,
        detail={"rolled_back_rows": result.get("rolled_back_rows")},
    )
    return result


@router.get("/batches")
def list_upload_batches(
    admin: dict = Depends(require_roles(*INGEST_ROLES)),
    sys_conn=Depends(get_sys_conn),
):
    return {"items": list_batches(sys_conn)}


@router.delete("/batches/{batch_no}")
def remove_upload_batch(
    batch_no: str,
    _rate=Depends(_upload_rate_limit),
    admin: dict = Depends(require_roles(*INGEST_ROLES)),
    sys_conn=Depends(get_sys_conn),
):
    result = delete_batch(sys_conn, batch_no)
    record_admin_op(
        sys_conn,
        admin_id=admin["admin_id"], admin_role=admin["role"],
        action=ACTION_UPLOAD_DELETE, target=batch_no,
    )
    return result


# 异常 → HTTP 语义（薄层映射，内部细节不外泄）
def register_error_handlers(app) -> None:
    from app.errors import error_response

    mapping = {
        UnsupportedFileError: 415,
        ParseFailedError: 422,
        IdentifyFailedError: 422,
        UploadNotFoundError: 404,
        BatchNotFoundError: 404,
        RollbackGuardError: 409,
        BatchColumnMissingError: 409,
        DuplicateDataError: 409,
        DuplicateFileError: 409,
        ImportBusyError: 409,
        ImportLockUnavailableError: 409,
        UpsertKeyMissingError: 409,
    }

    for exc_type, status in mapping.items():

        @app.exception_handler(exc_type)
        async def _handler(request, exc, status=status):  # noqa: B023 —— 默认参捕获 status
            return error_response(request, status, str(exc))
