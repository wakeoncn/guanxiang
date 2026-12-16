"""数据源管理接口（G3-1，管理端「数据接入」页）。

角色：数据管理员与系统管理员（`INGEST_ROLES`）——数据接入本来就是数据管理员
的本职工作。业务管理员看不到这一页：登记一个库连接属于基础设施动作。

审计只记「登记了哪个编码/名称、改了哪些字段」，**不记主机与账号**：
审计表会被导出与检索，而主机+账号已经是一半的连接串了（约束 14）。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.admin.audit import (
    ACTION_DATASOURCE_CREATE,
    ACTION_DATASOURCE_DEFAULT,
    ACTION_DATASOURCE_STATUS,
    ACTION_DATASOURCE_TEST,
    ACTION_DATASOURCE_UPDATE,
    record_admin_op,
)
from app.authz import INGEST_ROLES, require_roles
from app.datasource import registry
from app.deps import get_sys_conn
from app.errors import error_response

router = APIRouter(prefix="/api/admin/datasources", tags=["admin-datasource"])

_ingest = require_roles(*INGEST_ROLES)


def get_opener():
    """连通测试用的建连函数；返回 None = 用真实驱动。

    做成依赖是为了让测试替换掉它：用例不该真的去连一个不存在的主机
    （会白等一个 TCP 超时，还依赖跑测试那台机器的网络策略）。
    """
    return None


class DatasourceCreateRequest(BaseModel):
    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=registry.MAX_NAME_LEN)
    # sqlite 只需要 db_name（文件路径）；其余驱动还需 host/db_user
    driver: str = registry.DEFAULT_DRIVER
    host: str | None = Field(default=None, max_length=registry.MAX_HOST_LEN)
    port: int | None = Field(default=None, ge=1, le=65535)
    db_user: str | None = Field(default=None, max_length=registry.MAX_IDENT_LEN)
    db_name: str = Field(min_length=1, max_length=registry.MAX_PATH_LEN)
    charset: str | None = None
    # 驱动扩展参数：PostgreSQL schema/sslmode、Oracle mode、SQL Server instance
    params: dict | None = None
    # 只写字段：AES-GCM 加密后落库，绝不回显
    password: str | None = Field(default=None, max_length=1024)
    domain_id: int | None = None
    read_only: int = 1
    remark: str | None = None


class DatasourceUpdateRequest(BaseModel):
    name: str | None = None
    host: str | None = None
    port: int | None = Field(default=None, ge=1, le=65535)
    db_user: str | None = None
    db_name: str | None = Field(default=None, max_length=registry.MAX_PATH_LEN)
    driver: str | None = None
    charset: str | None = None
    params: dict | None = None
    # 不传=保持；空串/null=清除已保存密码；非空=覆盖
    password: str | None = Field(default=None, max_length=1024)
    domain_id: int | None = None
    read_only: int | None = None
    remark: str | None = None


class DatasourceStatusRequest(BaseModel):
    status: int


@router.get("")
def list_datasources(admin: dict = Depends(_ingest), sys_conn=Depends(get_sys_conn)):
    """数据源清单（含停用项）。"""
    return registry.list_datasources(sys_conn)


@router.post("")
def create_datasource(
    req: DatasourceCreateRequest,
    admin: dict = Depends(_ingest),
    sys_conn=Depends(get_sys_conn),
):
    """注册数据源。密码可选：界面传入即加密落库，不传则回落环境变量。"""
    item = registry.create_datasource(
        sys_conn,
        code=req.code,
        name=req.name,
        driver=req.driver,
        host=req.host,
        port=req.port,
        db_user=req.db_user,
        db_name=req.db_name,
        charset=req.charset,
        params=req.params,
        password=req.password,
        domain_id=req.domain_id,
        read_only=req.read_only,
        remark=req.remark,
    )
    record_admin_op(
        sys_conn,
        admin_id=admin["admin_id"],
        admin_role=admin["role"],
        action=ACTION_DATASOURCE_CREATE,
        target=item["code"],
        detail={
            "code": item["code"],
            "name": item["name"],
            "driver": item["driver"],
        },
    )
    return item


@router.put("/{ds_id}")
def update_datasource(
    ds_id: int,
    req: DatasourceUpdateRequest,
    admin: dict = Depends(_ingest),
    sys_conn=Depends(get_sys_conn),
):
    """改数据源。只提交要改的字段；`secret_ref` 不在可改范围内（由 code 派生）。"""
    payload = req.model_dump(exclude_unset=True)
    item = registry.update_datasource(sys_conn, ds_id, payload)
    record_admin_op(
        sys_conn,
        admin_id=admin["admin_id"],
        admin_role=admin["role"],
        action=ACTION_DATASOURCE_UPDATE,
        target=item["code"],
        detail={"fields": sorted(payload)},
    )
    return item


@router.post("/{ds_id}/status")
def set_status(
    ds_id: int,
    req: DatasourceStatusRequest,
    admin: dict = Depends(_ingest),
    sys_conn=Depends(get_sys_conn),
):
    """启用 / 停用（停用不删行：提案与审计都引用着这个 id）。"""
    item = registry.set_datasource_status(sys_conn, ds_id, req.status)
    record_admin_op(
        sys_conn,
        admin_id=admin["admin_id"],
        admin_role=admin["role"],
        action=ACTION_DATASOURCE_STATUS,
        target=item["code"],
        detail={"status": item["status"]},
    )
    return item


@router.post("/{ds_id}/default")
def set_default(
    ds_id: int,
    admin: dict = Depends(_ingest),
    sys_conn=Depends(get_sys_conn),
):
    """设为平台查询源：问数、上传、权限预览此后都连这一个库。

    全局唯一（设新的会自动清掉旧的）：多个查询源并存时，「刚才查的是哪个库」
    就成了一件没人说得清的事。
    """
    previous = registry.default_source(sys_conn)
    item = registry.set_default(sys_conn, ds_id)
    record_admin_op(
        sys_conn,
        admin_id=admin["admin_id"],
        admin_role=admin["role"],
        action=ACTION_DATASOURCE_DEFAULT,
        target=item["code"],
        detail={
            "code": item["code"],
            "db_name": item["db_name"],
            "previous": (previous or {}).get("code"),
        },
    )
    return item


@router.post("/{ds_id}/test")
def test_connection(
    ds_id: int,
    admin: dict = Depends(_ingest),
    sys_conn=Depends(get_sys_conn),
    opener=Depends(get_opener),
):
    """连通测试：真连一次并跑 SELECT 1，结论落 last_check_*。

    连不上是**正常返回值**（`ok: false` + 中文原因），不是 5xx：网络不通、
    密码没配都是排查过程的一部分，把它变成报错反而看不到结论。
    """
    result = registry.test_and_record(sys_conn, ds_id, opener=opener)
    record_admin_op(
        sys_conn,
        admin_id=admin["admin_id"],
        admin_role=admin["role"],
        action=ACTION_DATASOURCE_TEST,
        target=result["datasource"]["code"],
        detail={"ok": result["ok"]},
        status=1 if result["ok"] else 0,
    )
    return result


def register_error_handlers(app) -> None:
    """数据源错误 → HTTP：状态与中文提示由服务层给出。"""

    @app.exception_handler(registry.DatasourceError)
    async def _datasource_error(request, exc: registry.DatasourceError):  # noqa: ANN001
        return error_response(request, exc.status, exc.detail)
