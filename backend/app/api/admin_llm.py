"""大模型配置管理接口（管理端「安全与审计 → 大模型」）。

角色：数据管理员与系统管理员（`INGEST_ROLES`）——大模型驱动的是数据接入
（上传识别、元数据提取），它属于数据侧的配置，与数据源同一档权限。

四条规矩：

1. **请求与响应里都没有密钥**：只登记 `secret_ref`（环境变量名），由 code
   派生；接口只回 configured / not_configured。页面上没有密钥输入框。
2. **只能启用一个**：`POST /{id}/activate` 先清后置，全局唯一。
3. **启用中的不能删**：先启用另一个，再删旧的——否则一次误删就会让所有
   AI 能力悄悄停摆，而界面上只是少了一行。
4. **每条写操作都审计**，但只记编码/名称/检测结论，不记地址以外的敏感值
   （地址本身不是凭据，且排障必须看得到）。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.admin.audit import (
    ACTION_LLM_ACTIVATE,
    ACTION_LLM_CREATE,
    ACTION_LLM_DELETE,
    ACTION_LLM_TEST,
    ACTION_LLM_UPDATE,
    record_admin_op,
)
from app.authz import INGEST_ROLES, require_roles
from app.deps import get_sys_conn
from app.errors import error_response
from app import llm_config

router = APIRouter(prefix="/api/admin/llm-configs", tags=["admin-llm"])

_manage = require_roles(*INGEST_ROLES)


def get_client_factory():
    """连通测试用的客户端工厂；返回 None = 按登记行真造一个客户端。

    做成依赖是为了让测试替换掉它：用例不该真的去打一个外部大模型
    （既慢又依赖跑测试那台机器的网络）。
    """
    return None


class LlmConfigCreateRequest(BaseModel):
    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=llm_config.MAX_NAME_LEN)
    provider: str = "openai"
    base_url: str = Field(min_length=1, max_length=llm_config.MAX_URL_LEN)
    model: str = Field(min_length=1, max_length=llm_config.MAX_MODEL_LEN)
    remark: str | None = None


class LlmConfigUpdateRequest(BaseModel):
    name: str | None = None
    provider: str | None = None
    base_url: str | None = None
    model: str | None = None
    remark: str | None = None


@router.get("")
def list_configs(admin: dict = Depends(_manage), sys_conn=Depends(get_sys_conn)):
    """配置清单（启用中的排最前）。"""
    return llm_config.list_configs(sys_conn)


@router.post("")
def create_config(
    req: LlmConfigCreateRequest,
    admin: dict = Depends(_manage),
    sys_conn=Depends(get_sys_conn),
):
    """登记一个配置（登记 ≠ 启用）。请求体里**没有密钥字段**。"""
    item = llm_config.create_config(
        sys_conn,
        code=req.code,
        name=req.name,
        provider=req.provider,
        base_url=req.base_url,
        model=req.model,
        remark=req.remark,
    )
    record_admin_op(
        sys_conn,
        admin_id=admin["admin_id"],
        admin_role=admin["role"],
        action=ACTION_LLM_CREATE,
        target=item["code"],
        detail={"code": item["code"], "name": item["name"],
                "provider": item["provider"], "model": item["model"]},
    )
    return item


@router.put("/{cfg_id}")
def update_config(
    cfg_id: int,
    req: LlmConfigUpdateRequest,
    admin: dict = Depends(_manage),
    sys_conn=Depends(get_sys_conn),
):
    """改配置。code 与 secret_ref 不可改（换了 code 就换了密钥变量名）。"""
    payload = req.model_dump(exclude_unset=True)
    item = llm_config.update_config(sys_conn, cfg_id, payload)
    record_admin_op(
        sys_conn,
        admin_id=admin["admin_id"],
        admin_role=admin["role"],
        action=ACTION_LLM_UPDATE,
        target=item["code"],
        detail={"fields": sorted(payload)},
    )
    return item


@router.post("/{cfg_id}/activate")
def activate(
    cfg_id: int,
    admin: dict = Depends(_manage),
    sys_conn=Depends(get_sys_conn),
):
    """启用这一条：全局只能有一个，旧的自动让位。"""
    previous = llm_config.default_config(sys_conn)
    item = llm_config.activate(sys_conn, cfg_id)
    record_admin_op(
        sys_conn,
        admin_id=admin["admin_id"],
        admin_role=admin["role"],
        action=ACTION_LLM_ACTIVATE,
        target=item["code"],
        detail={"code": item["code"], "previous": (previous or {}).get("code")},
    )
    return item


@router.post("/{cfg_id}/test")
def test_connection(
    cfg_id: int,
    admin: dict = Depends(_manage),
    sys_conn=Depends(get_sys_conn),
    client_factory=Depends(get_client_factory),
):
    """真调一次最轻的请求，结论落 last_check_*；调不通是正常返回值。"""
    result = llm_config.test_and_record(sys_conn, cfg_id, client_factory=client_factory)
    record_admin_op(
        sys_conn,
        admin_id=admin["admin_id"],
        admin_role=admin["role"],
        action=ACTION_LLM_TEST,
        target=result["config"]["code"],
        detail={"ok": result["ok"]},
        status=1 if result["ok"] else 0,
    )
    return result


@router.delete("/{cfg_id}")
def delete_config(
    cfg_id: int,
    admin: dict = Depends(_manage),
    sys_conn=Depends(get_sys_conn),
):
    """删除未启用的配置（启用中的拒绝，见模块说明第 3 条）。"""
    row = llm_config.get_config(sys_conn, cfg_id)
    llm_config.delete_config(sys_conn, cfg_id)
    record_admin_op(
        sys_conn,
        admin_id=admin["admin_id"],
        admin_role=admin["role"],
        action=ACTION_LLM_DELETE,
        target=row["code"],
        detail={"code": row["code"]},
    )
    return {"deleted": True, "id": int(cfg_id)}


def register_error_handlers(app) -> None:
    """配置错误 → HTTP：状态与中文提示由服务层给出。"""

    @app.exception_handler(llm_config.LLMConfigError)
    async def _llm_config_error(request, exc: llm_config.LLMConfigError):  # noqa: ANN001
        return error_response(request, exc.status, exc.detail)
