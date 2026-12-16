"""请求/响应 Pydantic 模型（P3 / P8–P11）。"""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

# 分析查询允许的最大期间数（防超长占位符 SQL）
MAX_ANALYSIS_PERIODS = 36


class AskRequest(BaseModel):
    """问数请求体。"""

    question: str = Field(..., min_length=1, max_length=500, description="用户问题")
    year_months: list[tuple[int, int]] | None = Field(
        default=None, description="查询期间 [(year, month), ...]；缺省为当前月"
    )
    session_id: int | None = Field(
        default=None, description="会话 id；缺省时后端自动新建会话"
    )
    domain_id: int | None = Field(
        default=None, description="数据域 id；缺省时后端按用户权限自动选域"
    )


class SessionCreateRequest(BaseModel):
    """新建会话请求体（P8）。"""

    title: str | None = Field(default=None, max_length=200, description="会话标题；缺省取首条提问")


class SessionPatchRequest(BaseModel):
    """会话改名/归档请求体（P8）。"""

    title: str | None = Field(default=None, max_length=200, description="新标题")
    status: int | None = Field(default=None, ge=0, le=1, description="1活跃 0归档")


class DomainCreateRequest(BaseModel):
    """新建数据域请求体（P9）。"""

    domain_code: str = Field(..., min_length=1, max_length=64, description="域编码，如 sale")
    domain_name: str = Field(..., min_length=1, max_length=100, description="域名，如 销量数据域")
    description: str | None = Field(default=None, max_length=500, description="域说明")


class DomainPatchRequest(BaseModel):
    """数据域更新请求体（P9）。"""

    domain_name: str | None = Field(default=None, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    status: int | None = Field(default=None, ge=0, le=1, description="1启用 0停用")


class BusinessLayerUpsertRequest(BaseModel):
    """后台业务层条目创建/更新请求体（P9，字段白名单在 domain.service 校验）。"""

    fields: dict[str, Any] = Field(..., description="条目字段，键由资源类型白名单校验")


class UserTemplateCreateRequest(BaseModel):
    """个性化模板保存请求体（P10）。"""

    domain_id: int | None = Field(default=None, description="数据域 id；NULL=跨域通用")
    name: str = Field(..., min_length=1, max_length=100, description="模板名")
    prompt: str | None = Field(default=None, max_length=500, description="典型问法/提示词（语义匹配键）")
    intent: str = Field(..., min_length=1, max_length=64, description="意图类别")
    chart_type: str = Field(..., min_length=1, max_length=32, description="图表类型")
    chart_config: dict[str, Any] | None = Field(default=None, description="图表样式配置")


class UserTemplateUpdateRequest(BaseModel):
    """个性化模板更新请求体（按 id 更新，改名不新增行）。"""

    name: str = Field(..., min_length=1, max_length=100, description="模板名")
    prompt: str | None = Field(default=None, max_length=500, description="典型问法/提示词（语义匹配键）")
    intent: str = Field(..., min_length=1, max_length=64, description="意图类别")
    chart_type: str = Field(..., min_length=1, max_length=32, description="图表类型")
    chart_config: dict[str, Any] | None = Field(default=None, description="图表样式配置")


class TemplateSummarizeRequest(BaseModel):
    """模板总结请求体（P10）：由问题 + 会话历史 + 图表特征总结出提示词与意图。"""

    question: str = Field(..., min_length=1, max_length=500, description="触发该图表的用户问题")
    session_id: int | None = Field(default=None, description="会话 id；用于取多轮上下文")
    chart_type: str = Field(..., min_length=1, max_length=32, description="图表类型")
    columns: list[str] | None = Field(default=None, description="结果列名（用于提炼维度/指标特征）")
    chart_spec: dict | None = Field(default=None, description="图表结构 spec（x轴/分组/数值/增长率列）")


class UploadConfirmRequest(BaseModel):
    """上传确认请求体（S6 人工确认后触发 S7 写入）。"""

    upload_no: str = Field(..., min_length=1, max_length=64, description="预检返回的上传单号")


class ApplyRequest(BaseModel):
    """权限申请请求体（P5 / P13）。apply_type：identity身份 / category分类 / domain数据域。"""

    apply_type: str = Field(..., min_length=1, max_length=16, description="identity身份 / category分类 / domain数据域")
    target: str = Field(..., min_length=1, max_length=200, description="组织节点 id / 分类值 / 数据域 id")
    reason: str | None = Field(default=None, max_length=500, description="申请理由")


class ApplyItemRequest(BaseModel):
    """批量申请中的单条申请项（P13）。apply_type：identity身份 / category分类 / domain数据域。"""

    apply_type: str = Field(..., min_length=1, max_length=16, description="identity身份 / category分类 / domain数据域")
    target: str = Field(..., min_length=1, max_length=200, description="组织节点 id / 分类值 / 数据域 id")


class ApplyBatchRequest(BaseModel):
    """批量权限申请请求体（P13）：一次申请可同时选身份/分类/数据域中的任意项。"""

    items: list[ApplyItemRequest] = Field(..., min_length=1, max_length=3, description="申请项列表（至少一项）")
    reason: str | None = Field(default=None, max_length=500, description="申请理由")


class ApproveRequest(BaseModel):
    """权限审批请求体（P5）。action：approve通过 / reject驳回。"""

    apply_no: str = Field(..., min_length=1, max_length=64, description="申请单号")
    action: str = Field(..., min_length=1, max_length=16, description="approve通过 / reject驳回")
    comment: str | None = Field(default=None, max_length=500, description="审批意见")


class AnalysisQueryRequest(BaseModel):
    """分析查询请求体（数据库分析技能）。"""

    domain_id: int = Field(..., description="数据域 id")
    sql: str = Field(
        ..., min_length=1, max_length=8000, description="只读 SELECT，可用 WITH/CTE"
    )
    year_months: list[tuple[int, int]] | None = Field(
        default=None,
        max_length=MAX_ANALYSIS_PERIODS,
        description="权限期间 [(year, month), ...]；缺省=不限期间（按权限内全部年月）",
    )
    purpose: str | None = Field(default=None, max_length=200, description="分析目的（审计用）")

    @field_validator("year_months")
    @classmethod
    def _check_periods(
        cls, value: list[tuple[int, int]] | None
    ) -> list[tuple[int, int]] | None:
        if value is None:
            return value
        for year, month in value:
            if not (2000 <= year <= 2100) or not (1 <= month <= 12):
                raise ValueError("year_months 需为 (2000-2100, 1-12) 的合法年月")
        return value


class FilterCondition(BaseModel):
    """一个维度筛选条件：列 + 比较方式 + 值（值一律按字面量处理，不进 SQL 结构）。"""

    column: str = Field(..., min_length=1, max_length=128, description="列名（本域登记名）")
    op: Literal["eq", "in", "like", "gte", "lte"] = Field(
        default="eq",
        description="eq=等于 / in=属于 / like=包含 / gte=不小于 / lte=不大于",
    )
    values: list[str] = Field(
        default_factory=list,
        max_length=200,
        description="值列表；eq/like/gte/lte 取第一个，in 取全部",
    )


class FilterQueryRequest(BaseModel):
    """维度筛选式数据查询请求体：只给表/列/筛选值，SQL 由服务端生成。"""

    domain_id: int = Field(..., description="数据域 id")
    table: str = Field(..., min_length=1, max_length=128, description="表名（本域登记名）")
    columns: list[str] = Field(
        ..., min_length=1, max_length=50, description="要返回的列（本域登记名）"
    )
    filters: list[FilterCondition] = Field(
        default_factory=list, max_length=20, description="筛选条件（不同列之间为 AND）"
    )
    limit: int | None = Field(
        default=None, description="每页行数；缺省 20，上限 500（超出自动截断）"
    )
    offset: int = Field(
        default=0,
        ge=0,
        description="跳过的行数（翻页用）；缺省 0。深翻页按上限截断，本页不是导出通道",
    )
    year_months: list[tuple[int, int]] | None = Field(
        default=None,
        max_length=MAX_ANALYSIS_PERIODS,
        description="权限期间 [(year, month), ...]；缺省=不限期间",
    )
    purpose: str | None = Field(default=None, max_length=200, description="查询用途（审计用）")

    @field_validator("columns")
    @classmethod
    def _dedupe_columns(cls, value: list[str]) -> list[str]:
        # 重复列在 SELECT 里会撞列名，去重但保留用户给的顺序
        seen: list[str] = []
        for name in value:
            if name not in seen:
                seen.append(name)
        return seen

    @field_validator("year_months")
    @classmethod
    def _check_periods(
        cls, value: list[tuple[int, int]] | None
    ) -> list[tuple[int, int]] | None:
        if value is None:
            return value
        for year, month in value:
            if not (2000 <= year <= 2100) or not (1 <= month <= 12):
                raise ValueError("year_months 需为 (2000-2100, 1-12) 的合法年月")
        return value


class PermPreviewRequest(BaseModel):
    """权限可见范围预览请求体（管理端配规则前核对）。"""

    user_id: int = Field(..., gt=0, description="业务用户 id")
    domain_id: int = Field(..., gt=0, description="数据域 id")
    year_months: list[tuple[int, int]] | None = Field(
        default=None,
        max_length=MAX_ANALYSIS_PERIODS,
        description="预览期间 [(year, month), ...]；缺省=不限期间",
    )

    @field_validator("year_months")
    @classmethod
    def _check_periods(
        cls, value: list[tuple[int, int]] | None
    ) -> list[tuple[int, int]] | None:
        if value is None:
            return value
        for year, month in value:
            if not (2000 <= year <= 2100) or not (1 <= month <= 12):
                raise ValueError("year_months 需为 (2000-2100, 1-12) 的合法年月")
        return value


class PermDimensionCreateRequest(BaseModel):
    """注册权限维度（任意语义维度均可注册，无业务角色硬编码）。"""

    dimension_key: str = Field(..., max_length=64, description="维度键，如 region")
    dimension_name: str = Field(..., min_length=1, max_length=200, description="维度显示名")
    source_table: str = Field(..., max_length=128, description="取值来源表（业务库）")
    source_column: str = Field(..., max_length=128, description="取值来源列")
    domain_id: int | None = Field(default=None, gt=0, description="所属域；缺省=跨域通用")
    resolve_kind: str = Field(default="direct", max_length=16, description="direct | mapped")
    resolve_table: str | None = Field(default=None, max_length=128, description="mapped 解析表")
    resolve_column: str | None = Field(default=None, max_length=128, description="mapped 成员列")
    governed: bool = Field(default=False, description="是否强管控（无规则即拒绝）")


class PermDimensionUpdateRequest(BaseModel):
    """改配权限维度：只提交需要修改的字段。"""

    dimension_name: str | None = Field(default=None, min_length=1, max_length=200)
    domain_id: int | None = Field(default=None, gt=0, description="改为跨域传 null 并置 clear_domain")
    clear_domain: bool = Field(default=False, description="把归属域清空为跨域通用")
    resolve_kind: str | None = Field(default=None, max_length=16)
    resolve_table: str | None = Field(default=None, max_length=128)
    resolve_column: str | None = Field(default=None, max_length=128)
    governed: bool | None = Field(default=None, description="强管控开关")
    status: int | None = Field(default=None, ge=0, le=1, description="1启用 0停用")


class PermRuleItem(BaseModel):
    """一条维度值规则；values 为空且 allow_all 为假 = 清除该维度规则。"""

    dimension_key: str = Field(..., max_length=64)
    values: list[str] = Field(default_factory=list, description='值集合；["*"]=全量')
    allow_all: bool = Field(default=False, description="该维度全量（不收紧）")


class PermRulesSaveRequest(BaseModel):
    """覆盖式保存某用户在某域的规则（先删后插，单事务）。"""

    user_id: int = Field(..., gt=0)
    domain_id: int | None = Field(default=None, gt=0, description="缺省=全域通用规则")
    rules: list[PermRuleItem] = Field(..., max_length=200)


class ApiKeyCreateRequest(BaseModel):
    """API Key 签发请求体（AI 工具专用，权限随绑定用户）。"""

    user_id: int = Field(..., description="绑定的业务用户 id")
    name: str = Field(..., min_length=1, max_length=100, description="用途说明")
    expires_at: datetime | None = Field(
        default=None, description="过期时间；缺省=长期有效（到期后校验直接 401）"
    )
    domain_ids: list[int] | None = Field(
        default=None, max_length=50,
        description="限定的数据域 id；缺省=随绑定用户全部域（只能收窄，不能放宽）",
    )


class LoginRequest(BaseModel):
    """管理员登录请求体（用户名 + 明文口令；仅在传输中出现，不落库不落日志）。"""

    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=200)
