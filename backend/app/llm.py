"""LLM 客户端抽象。

上传识别、数据域语义选择与元数据提取依赖 LLMClient，具体实现可替换
（云端 OpenAI 兼容 / Anthropic 协议 / 测试假件）。
云端凭据一律从环境变量读取，不落库、不进代码。

用哪个端点由管理端登记在 `sys_llm_config`（可配多个，全局只启用一个）：
`default_client()` 只认 `is_default = 1` 的那一行，接口地址 / 模型名 /
密钥变量名来自登记行，密钥值仍只在构造客户端时从环境变量读入。

**AI 产出即提案**（约束 5）：本模块只负责「把 LLM 的话解析成结构化候选」，
一律不落库、不生效。生效要经过审批（app.meta.proposals / app.meta.apply）。
解析器对 LLM 输出一律不信任：键缺失、类型不对、列名臆造都在下游按白名单
交集过滤——LLM 的置信度不是权限，审批人的确认才是。
"""

from __future__ import annotations

import json
import logging
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Callable, Iterator, Protocol

logger = logging.getLogger(__name__)

# 空闲超时（秒）：只约束「两次数据块之间」的等待，不是整次调用的总时长。
# 流式接口持续吐字时，socket 每次读都有数据，调用可以一直进行下去；
# 只有真正断流（模型/网关卡住）才触发超时。实验里同一版式调用用 180s。
DEFAULT_LLM_TIMEOUT = 180


@dataclass
class LLMReply:
    """一次多轮/工具调用的回复（平台中立）。

    `tool_calls` 统一成 `[{id, name, arguments(dict)}]`：OpenAI 的
    `tool_calls[].function.arguments` 是 JSON 字符串，Anthropic 的
    `tool_use.input` 本来就是对象，解析差异在客户端内部消化。
    """

    text: str = ""
    tool_calls: list[dict] = field(default_factory=list)
    finish_reason: str | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    model: str = ""


class LLMError(Exception):
    """LLM 未配置或调用失败（面向用户：观象问数服务不可用，安全文案不外泄接口细节）。

    `detail` 是可给**管理员**看的结论（如「接口返回 HTTP 401」）：用于
    「大模型 → 测试连接」，不进用户侧提示，也不含地址、密钥、堆栈。
    """

    def __init__(
        self, message: str, *, detail: str | None = None, retryable: bool = False
    ):
        super().__init__(message)
        self.detail = detail
        # 超时 / 网络中断 / 5xx / 429 可以重试；鉴权、参数、配置错误重试也没用
        self.retryable = retryable


class LLMClient(Protocol):
    """平台所需的 LLM 接口（当前：语义选域 + 上传识表 + 元数据提取 + Web 分析循环）。"""

    def complete(
        self,
        messages: list[dict],
        *,
        tools: list[dict] | None = None,
        temperature: float = 0,
        max_tokens: int = 4096,
        timeout: float = DEFAULT_LLM_TIMEOUT,
        stream: bool = False,
        on_text: Callable[[str], None] | None = None,
        on_reset: Callable[[], None] | None = None,
        retries: int = 1,
    ) -> LLMReply:
        """多轮对话 + 原生工具调用（messages 为平台中立结构）。

        `stream=True` 时按 SSE 逐块读取；`timeout` 是空闲超时，
        持续有输出就不会因为「总耗时」被掐断。可重试错误自动重试
        `retries` 次（默认 1 次），重试前调用 `on_reset` 让调用方
        丢弃上一轮已经流出的半截文本。
        """
        ...

    def select_domain(self, question: str, domains: list[dict]) -> str:
        """根据用户问题 + 数据域列表，选出最相关的域名/编码。"""
        ...

    def identify_upload(
        self, headers: list[str], sample_rows: list[dict], routes: list[dict], column_maps: list[dict]
    ) -> dict | None:
        """根据文件表头 + 采样行 + 候选路由，识别目标表并产出列映射（LLM 识表）。

        返回 {"route_code", "column_mapping": {文件列名: 业务列名}, "confidence"}；
        无法识别返回 None。
        """
        ...

    def extract_table_semantics(
        self,
        table: str,
        columns: list[dict],
        sample_rows: list[dict],
        *,
        domain_hint: str | None = None,
    ) -> dict | None:
        """一张已存在的表 → 语义提案（接入现有库用）。

        返回结构见 `parse_extract_semantics`；无法判断返回 None。
        **只是候选**：调用方按真实列白名单过滤后才落成 pending 提案。
        """
        ...

    def propose_table_design(
        self,
        headers: list[str],
        sample_rows: list[dict],
        *,
        domain_hint: str | None = None,
    ) -> dict | None:
        """首次上传的文件表头 + 采样 → 建表设计提案（新表接入用）。

        返回结构见 `parse_table_design`；无法判断返回 None。
        **DDL 只是草案**：建表语句由服务端按校验过的列清单重建，
        绝不直接执行 LLM 写出的 SQL。
        """
        ...


def build_select_domain_prompt(question: str, domains: list[dict]) -> str:
    """组装「语义选域」Prompt：要求 LLM 原样输出域名/编码，便于后端白名单校验。"""
    catalog = "\n".join(
        f"- {d['domain_name']}（{d.get('description', '')}）" for d in domains
    )
    return (
        "你是观象问数的数据域选择器。请根据用户问题，从下面的数据域中选出最相关的一个，"
        "只输出该数据域的名称（例如 销量数据域），不要输出任何解释或其他内容。\n\n"
        f"[数据域]\n{catalog}\n\n[用户问题]\n{question}"
    )


def build_upload_identify_prompt(
    headers: list[str], sample_rows: list[dict], routes: list[dict], column_maps: list[dict]
) -> str:
    """组装「上传识表」Prompt：要求 LLM 从候选路由中选一张表并给出文件列→业务列映射。

    列映射必须落在该路由的可写入列白名单（来自 sys_upload_column_map）内，
    避免 LLM 臆造不存在的业务列；后端仍会二次校验，越界列丢弃。
    """
    catalog_lines = []
    for r in routes:
        code = r.get("route_code", "")
        target = r.get("target_table", "")
        utype = r.get("upload_type", "")
        cols = []
        for m in column_maps:
            if m.get("route_code") != code:
                continue
            dbc = m.get("db_column", "")
            if not dbc:
                continue
            hint = m.get("file_column") or ""
            dt = m.get("data_type") or ""
            cols.append(f"{dbc}" + (f"（类型{dt}）" if dt else "") + (f"（参考列名{hint}）" if hint else ""))
        col_text = "、".join(cols) if cols else "（无列映射）"
        catalog_lines.append(f"- 路由 {code}｜业务表 {target}｜类型 {utype}｜可写入列：{col_text}")

    catalog = "\n".join(catalog_lines)
    headers_text = "、".join(headers)
    sample = json.dumps(sample_rows[:5], ensure_ascii=False, default=str)
    return (
        "你是数据上传的表结构识别器。用户上传了一个数据文件，请判断它应该写入哪张业务表，"
        "并给出文件表头到业务列的映射。\n"
        "要求：\n"
        "1) 只输出一个 JSON 对象（不要 markdown 代码块、不要多余文字）：\n"
        '{"route_code": "候选路由编码", "column_mapping": {"文件表头": "业务列", ...}, "confidence": 0.9}\n'
        "2) route_code 必须从下面的候选路由里选一个，不得臆造；\n"
        "3) column_mapping 的键用文件表头原样书写，值只能取该路由「可写入列」中的业务列名；"
        "把语义相近的文件列映射到业务列（如 客户名称→ENTITY_NAME、购买金额→BUY_AMOUNT）；"
        "对不上的列不要放进映射；\n"
        "4) confidence 是 0~1 的匹配置信度，按表头与业务列的重合程度给出。\n\n"
        f"[候选路由]\n{catalog}\n\n[文件表头]\n{headers_text}\n\n[采样数据]\n{sample}"
    )


def _parse_upload_identify(raw: str) -> dict | None:
    """解析 LLM 识表输出为 {route_code, column_mapping, confidence}；解析失败返回 None。"""
    text = _strip_fence(raw)
    try:
        data = json.loads(text)
        if not isinstance(data, dict):
            return None
        mapping = data.get("column_mapping")
        if not isinstance(mapping, dict):
            return None
        return {
            "route_code": data.get("route_code") or "",
            "column_mapping": {str(k): str(v) for k, v in mapping.items()},
            "confidence": data.get("confidence"),
        }
    except (json.JSONDecodeError, AttributeError):
        return None


def _strip_fence(text: str) -> str:
    """去掉 LLM 输出可能带的 markdown 代码块围栏。"""
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
        text = text.strip()
    return text


# --------------------------------------------------------------------------- #
# 元数据提取（G3）：一张表 → 语义提案
# --------------------------------------------------------------------------- #


def _load_json_object(raw: str) -> dict | None:
    """LLM 文本 → JSON 对象；不是对象（或不是 JSON）一律 None。"""
    try:
        data = json.loads(_strip_fence(raw))
    except (json.JSONDecodeError, TypeError, AttributeError):
        return None
    return data if isinstance(data, dict) else None


def _text(value) -> str | None:
    """取一个非空字符串；其他一律 None（LLM 会给 null、给数字、给列表）。"""
    if value is None or isinstance(value, (list, dict)):
        return None
    text = str(value).strip()
    return text or None


def _text_list(value) -> list[str]:
    """取字符串列表（去空、去重、保序）。"""
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    out: list[str] = []
    for item in value:
        text = _text(item)
        if text and text not in out:
            out.append(text)
    return out


def _dict_list(value) -> list[dict]:
    """取「字典列表」，非字典项直接丢掉（不猜它想表达什么）。"""
    if not isinstance(value, (list, tuple)):
        return []
    return [item for item in value if isinstance(item, dict)]


def _confidence(value) -> float | None:
    """置信度 → [0,1]；判定不了就返回 None（「不知道」）。

    契约是 0~1。模型偶尔按百分制回 `92`，这是常见且可判定的，就归一化；
    但 `1.5` 这种既不是比例也不是百分数的值判为 None——除以 100 会得到
    0.015 这个看着像真数字的错值，比老实说「不知道」糟得多。
    """
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if 0.0 <= number <= 1.0:
        return number
    if number.is_integer() and 2 <= number <= 100:  # 百分制
        return number / 100
    return None


# 其他模块（如业务记忆）复用同一套解析规则，避免两处漂移。
strip_fence = _strip_fence
load_json_object = _load_json_object
parse_confidence = _confidence


def parse_extract_semantics(raw: str) -> dict | None:
    """解析「表语义提取」输出；结构不成立返回 None。

    返回（各段都可能为空列表，**空不是错误**——一张表没有指标是正常的）：
        {
          "table": {"business_name", "description", "channel", "date_range"},
          "columns": [{"column_name", "column_comment", "semantics", "unit"}],
          "dimensions": [{"dimension_key", "dimension_name", "column_name", "values"}],
          "metrics": [{"metric_code", "metric_name", "definition", "column_name"}],
          "synonyms": [{"standard_term", "synonym"}],
          "relations": [{"to_table", "from_column", "to_column", "relation"}],
          "confidence": float | None,
        }

    这里**不校验列名是否真实存在**：解析器看不到真实 schema。过滤放在
    `app.meta.extract`（那里有内省结果），两道分开才测得清。
    """
    data = _load_json_object(raw)
    if data is None:
        return None

    table_raw = data.get("table") if isinstance(data.get("table"), dict) else {}

    columns = []
    for item in _dict_list(data.get("columns")):
        name = _text(item.get("column_name"))
        if not name:
            continue  # 没有列名的列条目毫无用处，留着只会让人以为 AI 认出了什么
        columns.append({
            "column_name": name,
            "column_comment": _text(item.get("column_comment")),
            "semantics": _text(item.get("semantics")),
            "unit": _text(item.get("unit")),
        })

    dimensions = []
    for item in _dict_list(data.get("dimensions")):
        key = _text(item.get("dimension_key"))
        column = _text(item.get("column_name"))
        if not key or not column:
            continue
        dimensions.append({
            "dimension_key": key,
            "dimension_name": _text(item.get("dimension_name")) or key,
            "column_name": column,
            "values": _text_list(item.get("values")),
        })

    metrics = []
    for item in _dict_list(data.get("metrics")):
        name = _text(item.get("metric_name"))
        if not name:
            continue
        metrics.append({
            "metric_code": _text(item.get("metric_code")),
            "metric_name": name,
            "definition": _text(item.get("definition")),
            "column_name": _text(item.get("column_name")),
        })

    synonyms = []
    for item in _dict_list(data.get("synonyms")):
        standard = _text(item.get("standard_term"))
        synonym = _text(item.get("synonym"))
        if not standard or not synonym or standard == synonym:
            continue
        synonyms.append({"standard_term": standard, "synonym": synonym})

    relations = []
    for item in _dict_list(data.get("relations")):
        to_table = _text(item.get("to_table"))
        if not to_table:
            continue
        relations.append({
            "to_table": to_table,
            "from_column": _text(item.get("from_column")),
            "to_column": _text(item.get("to_column")),
            "relation": _text(item.get("relation")) or "many_to_one",
        })

    return {
        "table": {
            "business_name": _text(table_raw.get("business_name")),
            "description": _text(table_raw.get("description")),
            "channel": _text(table_raw.get("channel")),
            "date_range": _text(table_raw.get("date_range")),
        },
        "columns": columns,
        "dimensions": dimensions,
        "metrics": metrics,
        "synonyms": synonyms,
        "relations": relations,
        "confidence": _confidence(data.get("confidence")),
    }


def parse_table_design(raw: str) -> dict | None:
    """解析「首传表设计」输出；结构不成立返回 None。

    返回 {"table_name", "business_name", "remark", "ddl",
          "columns": [{"column_name","data_type","column_comment","nullable"}],
          "column_mapping": {文件表头: 业务列名}, "confidence"}

    `ddl` 只作为**给人看的草案**保留：真正建表的语句由
    `app.meta.design.build_create_table` 按校验过的列清单重建（约束 5——
    LLM 写出的 SQL 不执行）。
    """
    data = _load_json_object(raw)
    if data is None:
        return None

    columns = []
    for item in _dict_list(data.get("columns")):
        name = _text(item.get("column_name"))
        if not name:
            continue
        columns.append({
            "column_name": name,
            "data_type": _text(item.get("data_type")),
            "column_comment": _text(item.get("column_comment")),
            "nullable": bool(item.get("nullable", True)),
        })

    mapping_raw = data.get("column_mapping")
    mapping = {}
    if isinstance(mapping_raw, dict):
        for key, value in mapping_raw.items():
            header, target = _text(key), _text(value)
            if header and target:
                mapping[header] = target

    return {
        "table_name": _text(data.get("table_name")),
        "business_name": _text(data.get("business_name")),
        "remark": _text(data.get("remark")),
        "ddl": _text(data.get("ddl")),
        "columns": columns,
        "column_mapping": mapping,
        "confidence": _confidence(data.get("confidence")),
    }


def _columns_text(columns: list[dict]) -> str:
    """列清单 → prompt 文本（列名｜类型｜注释）。"""
    lines = []
    for col in columns:
        name = col.get("column_name") or col.get("name") or ""
        if not name:
            continue
        dtype = col.get("data_type") or col.get("type") or ""
        comment = col.get("column_comment") or col.get("comment") or ""
        lines.append(f"- {name}" + (f"｜{dtype}" if dtype else "")
                     + (f"｜{comment}" if comment else ""))
    return "\n".join(lines) if lines else "（无列信息）"


def build_extract_semantics_prompt(
    table: str, columns: list[dict], sample_rows: list[dict], *, domain_hint: str | None = None
) -> str:
    """组装「表语义提取」Prompt。

    三条防幻觉要求写在最前面：列名只能用给定的、认不出就留空、只输出 JSON。
    这些要求挡不住所有幻觉，但把「不认识的列名」拦在源头比事后清理便宜。
    """
    sample = json.dumps(sample_rows[:5], ensure_ascii=False, default=str)
    hint = f"\n[所属数据域]\n{domain_hint}\n" if domain_hint else ""
    return (
        "你是数据资产目录的元数据提取器。请根据下面这张表的列定义与采样数据，"
        "推断它的业务含义，并输出结构化提案。\n"
        "要求：\n"
        "1) 只输出一个 JSON 对象（不要 markdown 代码块、不要多余文字）；\n"
        "2) **只能用给定的列名**，不得臆造列；认不出的列就不要出现在结果里；\n"
        "3) 任何你判断不出来的字段，省略或留空，**不要编**；\n"
        "4) dimensions 是「适合做行级权限管控的维度列」（如地区、渠道、品类、年份），"
        "dimension_key 用英文小写下划线，values 只填采样里真实出现过的值；\n"
        "5) metrics 是「可被问数的指标列」（如销量、金额、数量），"
        "definition 写口径（一句话）；\n"
        "6) relations 描述本表与**其他表**的关联（外键/编码对应），"
        "relation 取 many_to_one / one_to_many / one_to_one；\n"
        "7) confidence 是 0~1 的整体置信度。\n\n"
        "输出格式：\n"
        '{"table": {"business_name": "业务名", "description": "一句话说明",'
        ' "channel": "渠道或null", "date_range": "数据期间或null"},\n'
        ' "columns": [{"column_name": "列名", "column_comment": "中文说明",'
        ' "semantics": "维度/指标/标识等", "unit": "单位或null"}],\n'
        ' "dimensions": [{"dimension_key": "region", "dimension_name": "地区",'
        ' "column_name": "列名", "values": ["华南"]}],\n'
        ' "metrics": [{"metric_code": "sales_amount", "metric_name": "销售额",'
        ' "definition": "口径", "column_name": "列名"}],\n'
        ' "synonyms": [{"standard_term": "标准术语", "synonym": "同义词"}],\n'
        ' "relations": [{"to_table": "另一张表", "from_column": "本表列",'
        ' "to_column": "对方列", "relation": "many_to_one"}],\n'
        ' "confidence": 0.9}\n\n'
        f"[表名]\n{table}\n{hint}"
        f"[列定义]\n{_columns_text(columns)}\n\n[采样数据]\n{sample}"
    )


def build_table_design_prompt(
    headers: list[str], sample_rows: list[dict], *, domain_hint: str | None = None
) -> str:
    """组装「首传表设计」Prompt：文件表头 → 建表设计 + 列映射。"""
    sample = json.dumps(sample_rows[:5], ensure_ascii=False, default=str)
    hint = f"\n[所属数据域]\n{domain_hint}\n" if domain_hint else ""
    return (
        "你是数据入库的表结构设计器。用户首次上传了一个数据文件，"
        "请为它设计一张业务表，并给出文件表头到业务列的映射。\n"
        "要求：\n"
        "1) 只输出一个 JSON 对象（不要 markdown 代码块、不要多余文字）；\n"
        "2) table_name 用英文小写下划线，**不要**带库名或反引号；\n"
        "3) columns 里每一列都要给出 MySQL 类型（如 VARCHAR(100)、INT、"
        "DECIMAL(18,4)、DATE、DATETIME），列名同样只用英文小写下划线；\n"
        "4) column_mapping 的键用**文件表头原样书写**，值只能取 columns 里的列名；"
        "对不上的表头不要放进映射；\n"
        "5) column_comment 用中文写清业务含义；\n"
        "6) confidence 是 0~1 的整体置信度。\n\n"
        "输出格式：\n"
        '{"table_name": "sales_detail", "business_name": "销量明细",'
        ' "remark": "一句话说明",\n'
        ' "columns": [{"column_name": "entity_name", "data_type": "VARCHAR(100)",'
        ' "column_comment": "客户名称", "nullable": true}],\n'
        ' "column_mapping": {"文件表头": "entity_name"},\n'
        ' "confidence": 0.9}\n\n'
        f"[文件表头]\n{'、'.join(headers)}{hint}\n"
        f"[采样数据]\n{sample}"
    )


class FakeLLM:
    """测试用假 LLM：可配置返回，记录调用。

    `extract_semantics` / `table_design` 支持两种给值方式：
      - 直接给 dict（所有表返回同一份）；
      - 给可调用对象 `f(table, columns, sample_rows) -> dict | None`（按表给不同结果）。
    提取管线要测「一张表成功、另一张失败」，所以后者是必需的。
    """

    def __init__(
        self,
        domain: str | None = None,
        upload_identify: dict | None = None,
        extract_semantics=None,
        table_design=None,
        complete_replies: list[dict | LLMReply] | None = None,
    ) -> None:
        self.domain = domain  # select_domain 的返回；None 表示「未选中」
        self.upload_identify = upload_identify  # identify_upload 的返回；None 表示「未识别」
        self.extract_semantics = extract_semantics
        self.table_design = table_design
        self.complete_replies = list(complete_replies or [])
        self.select_domain_calls: list[tuple[str, list[dict]]] = []
        self.upload_identify_calls: list[tuple[list[str], list[dict], list[dict], list[dict]]] = []
        self.extract_calls: list[tuple[str, list[dict], list[dict]]] = []
        self.table_design_calls: list[tuple[list[str], list[dict]]] = []
        self.complete_calls: list[tuple[list[dict], dict]] = []

    def complete(
        self,
        messages: list[dict],
        *,
        tools: list[dict] | None = None,
        temperature: float = 0,
        max_tokens: int = 4096,
        timeout: float = DEFAULT_LLM_TIMEOUT,
        stream: bool = False,
        on_text: Callable[[str], None] | None = None,
        on_reset: Callable[[], None] | None = None,
        retries: int = 1,
    ) -> LLMReply:
        self.complete_calls.append(
            (messages, {"tools": tools, "temperature": temperature,
                        "max_tokens": max_tokens, "timeout": timeout,
                        "stream": stream, "retries": retries})
        )
        if self.complete_replies:
            raw = self.complete_replies.pop(0)
            reply = raw if isinstance(raw, LLMReply) else LLMReply(
                text=raw.get("text") or "",
                tool_calls=list(raw.get("tool_calls") or []),
                finish_reason=raw.get("finish_reason"),
                prompt_tokens=int(raw.get("prompt_tokens") or 0),
                completion_tokens=int(raw.get("completion_tokens") or 0),
                model=raw.get("model") or "fake",
            )
        else:
            reply = LLMReply(text="", model="fake")
        # 模拟流式：整段文本作为一个数据块推给调用方
        if on_text is not None and reply.text:
            on_text(reply.text)
        return reply

    def select_domain(self, question: str, domains: list[dict]) -> str:
        self.select_domain_calls.append((question, domains))
        return self.domain or ""

    def identify_upload(
        self, headers: list[str], sample_rows: list[dict], routes: list[dict], column_maps: list[dict]
    ) -> dict | None:
        self.upload_identify_calls.append((headers, sample_rows, routes, column_maps))
        return self.upload_identify

    def extract_table_semantics(
        self,
        table: str,
        columns: list[dict],
        sample_rows: list[dict],
        *,
        domain_hint: str | None = None,
    ) -> dict | None:
        self.extract_calls.append((table, columns, sample_rows))
        if callable(self.extract_semantics):
            return self.extract_semantics(table, columns, sample_rows)
        return self.extract_semantics

    def propose_table_design(
        self,
        headers: list[str],
        sample_rows: list[dict],
        *,
        domain_hint: str | None = None,
    ) -> dict | None:
        self.table_design_calls.append((headers, sample_rows))
        if callable(self.table_design):
            return self.table_design(headers, sample_rows)
        return self.table_design


def _parse_tool_arguments(raw) -> dict:
    """工具参数：OpenAI 给 JSON 字符串，Anthropic 给对象；坏 JSON 一律当空参。"""
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _openai_message(message: dict) -> dict:
    """平台中立消息 → OpenAI Chat Completions 消息。"""
    role = message.get("role")
    if role == "tool":
        return {
            "role": "tool",
            "tool_call_id": message.get("tool_call_id") or "",
            "content": message.get("content") or "",
        }
    out: dict = {"role": role, "content": message.get("content") or ""}
    calls = message.get("tool_calls") or []
    if calls:
        out["tool_calls"] = [
            {
                "id": c.get("id") or "",
                "type": "function",
                "function": {
                    "name": c.get("name") or "",
                    "arguments": json.dumps(c.get("arguments") or {}, ensure_ascii=False),
                },
            }
            for c in calls
        ]
    return out


def _openai_tools(tools: list[dict]) -> list[dict]:
    return [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t.get("description") or "",
                "parameters": t.get("parameters") or {"type": "object", "properties": {}},
            },
        }
        for t in tools
    ]


def _anthropic_messages(messages: list[dict]) -> tuple[str, list[dict]]:
    """平台中立消息 → (system, Anthropic messages)。

    Anthropic 没有 tool 角色：工具结果作为 `tool_result` 块，放进 user 消息；
    assistant 的 `tool_calls` 还原成 `tool_use` 块。同角色相邻消息合并，
    否则 Anthropic 会以「角色必须交替」拒绝请求（一轮多个工具调用时常见）。
    """
    system_parts: list[str] = []
    out: list[dict] = []

    def add(role: str, blocks: list[dict]) -> None:
        if not blocks:
            return
        if out and out[-1]["role"] == role:
            existing = out[-1]["content"]
            if isinstance(existing, str):
                existing = [{"type": "text", "text": existing}]
            existing.extend(blocks)
            out[-1]["content"] = existing
        else:
            out.append({"role": role, "content": blocks})

    for message in messages:
        role = message.get("role")
        if role == "system":
            if message.get("content"):
                system_parts.append(message["content"])
            continue
        if role == "tool":
            add("user", [{
                "type": "tool_result",
                "tool_use_id": message.get("tool_call_id") or "",
                "content": message.get("content") or "",
            }])
            continue
        if role == "assistant":
            blocks: list[dict] = []
            if message.get("content"):
                blocks.append({"type": "text", "text": message["content"]})
            for call in message.get("tool_calls") or []:
                blocks.append({
                    "type": "tool_use",
                    "id": call.get("id") or "",
                    "name": call.get("name") or "",
                    "input": call.get("arguments") or {},
                })
            add("assistant", blocks)
            continue
        add("user", [{"type": "text", "text": message.get("content") or ""}])
    return "\n".join(system_parts), out


def _anthropic_tools(tools: list[dict]) -> list[dict]:
    return [
        {
            "name": t["name"],
            "description": t.get("description") or "",
            "input_schema": t.get("parameters") or {"type": "object", "properties": {}},
        }
        for t in tools
    ]


def _post_json(url: str, payload: dict, headers: dict, timeout: float) -> dict:
    """POST JSON 并解析响应；错误统一成中文 LLMError，不泄漏地址/密钥/堆栈。"""
    try:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        logger.warning("LLM 接口调用失败：HTTP %s", e.code)
        raise LLMError(
            "观象问数服务暂时不可用，请稍后重试",
            detail=f"接口返回 HTTP {e.code}",
            retryable=e.code >= 500 or e.code == 429,
        ) from e
    except (urllib.error.URLError, TimeoutError) as e:
        logger.warning("LLM 接口调用失败：%s", type(e).__name__)
        raise LLMError(
            "观象问数服务暂时不可用，请稍后重试",
            detail="连不上接口地址，请检查地址与网络",
            retryable=True,
        ) from e
    except (json.JSONDecodeError, TypeError) as e:
        logger.warning("LLM 接口调用失败：返回结构不符")
        raise LLMError(
            "观象问数服务暂时不可用，请稍后重试",
            detail="接口返回的不是预期的数据结构，请检查提供方与地址",
        ) from e


def _open_stream(url: str, payload: dict, headers: dict, timeout: float):
    """POST 并返回可逐行读取的响应对象。

    `timeout` 是 socket 读超时：每次 `readline()` 都会重新计时，
    因此模型持续输出时调用不会被总时长掐断。
    """
    try:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        logger.warning("LLM 接口调用失败：HTTP %s", e.code)
        raise LLMError(
            "观象问数服务暂时不可用，请稍后重试",
            detail=f"接口返回 HTTP {e.code}",
            retryable=e.code >= 500 or e.code == 429,
        ) from e
    except (urllib.error.URLError, TimeoutError) as e:
        logger.warning("LLM 接口调用失败：%s", type(e).__name__)
        raise LLMError(
            "观象问数服务暂时不可用，请稍后重试",
            detail="连不上接口地址，请检查地址与网络",
            retryable=True,
        ) from e


def _read_lines(resp) -> Iterator[str]:
    while True:
        try:
            raw = resp.readline()
        except (urllib.error.URLError, TimeoutError) as e:
            raise LLMError(
                "观象问数服务暂时不可用，请稍后重试",
                detail="输出中断，请稍后重试",
                retryable=True,
            ) from e
        if not raw:
            return
        if isinstance(raw, bytes):
            yield raw.decode("utf-8", errors="replace")
        else:
            yield str(raw)


def _with_retry(fn, *, retries: int, on_reset: Callable[[], None] | None):
    """执行一次；可重试错误再试 `retries` 次（默认由调用方传 1）。

    重试前调用 `on_reset`：流式输出可能已经吐了一半，不能让前端
    把两次尝试的文本拼在一起。
    """
    attempts = max(0, int(retries)) + 1
    for attempt in range(attempts):
        try:
            return fn()
        except LLMError as exc:
            if attempt + 1 >= attempts or not exc.retryable:
                raise
            logger.warning("LLM 调用失败，准备重试（%s/%s）：%s", attempt + 1, retries, exc.detail or exc)
            if on_reset is not None:
                on_reset()
            time.sleep(min(0.3 * (attempt + 1), 1.0))


class OpenAICompatClient:
    """OpenAI 兼容的云端 LLM（DeepSeek / Qwen3-Max 等）。

    配置从环境变量读取：
      LLM_BASE_URL  默认 https://api.deepseek.com（主推 DeepSeek，可覆盖为其他兼容端点）
      LLM_API_KEY   默认空
      LLM_MODEL     默认 deepseek-chat
    """

    DEFAULT_BASE_URL = "https://api.deepseek.com"
    DEFAULT_MODEL = "deepseek-chat"

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
    ) -> None:
        self.base_url = (
            base_url or os.getenv("LLM_BASE_URL", self.DEFAULT_BASE_URL)
        ).rstrip("/")
        self.api_key = api_key or os.getenv("LLM_API_KEY", "")
        self.model = model or os.getenv("LLM_MODEL", self.DEFAULT_MODEL)

    def complete(
        self,
        messages: list[dict],
        *,
        tools: list[dict] | None = None,
        temperature: float = 0,
        max_tokens: int = 4096,
        timeout: float = DEFAULT_LLM_TIMEOUT,
        stream: bool = False,
        on_text: Callable[[str], None] | None = None,
        on_reset: Callable[[], None] | None = None,
        retries: int = 1,
    ) -> LLMReply:
        if not self.base_url or not self.api_key:
            raise LLMError("观象问数服务未配置，请联系管理员")
        payload: dict = {
            "model": self.model,
            "messages": [_openai_message(m) for m in messages],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if tools:
            payload["tools"] = _openai_tools(tools)
            payload["tool_choice"] = "auto"
        if stream:
            payload["stream"] = True
            payload["stream_options"] = {"include_usage": True}

        def _once() -> LLMReply:
            if not stream:
                data = _post_json(
                    f"{self.base_url}/chat/completions",
                    payload,
                    self._headers(),
                    timeout,
                )
                return self._reply_from_json(data, on_text)
            return self._reply_from_stream(payload, timeout, on_text)

        return _with_retry(_once, retries=retries, on_reset=on_reset)

    def _headers(self) -> dict:
        return {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }

    def _reply_from_stream(
        self,
        payload: dict,
        timeout: float,
        on_text: Callable[[str], None] | None,
    ) -> LLMReply:
        resp = _open_stream(
            f"{self.base_url}/chat/completions", payload, self._headers(), timeout
        )
        with resp:
            ctype = ""
            headers = getattr(resp, "headers", None)
            if headers is not None:
                ctype = str(headers.get("Content-Type") or "").lower()
            if "application/json" in ctype:
                # 有些兼容网关忽略 stream=true，直接回整段 JSON
                raw = resp.read().decode("utf-8", errors="replace")
                try:
                    data = json.loads(raw)
                except json.JSONDecodeError as e:
                    raise LLMError(
                        "观象问数服务暂时不可用，请稍后重试",
                        detail="接口返回的不是预期的数据结构",
                    ) from e
                return self._reply_from_json(data, on_text)
            return self._reply_from_sse(resp, on_text)

    def _reply_from_json(
        self, data: dict, on_text: Callable[[str], None] | None
    ) -> LLMReply:
        choice = (data.get("choices") or [{}])[0] or {}
        message = choice.get("message") or {}
        calls = [
            {
                "id": call.get("id") or "",
                "name": (call.get("function") or {}).get("name") or "",
                "arguments": _parse_tool_arguments((call.get("function") or {}).get("arguments")),
            }
            for call in message.get("tool_calls") or []
        ]
        usage = data.get("usage") or {}
        text = message.get("content") or ""
        if on_text is not None and text:
            on_text(text)
        return LLMReply(
            text=text,
            tool_calls=calls,
            finish_reason=choice.get("finish_reason"),
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
            model=data.get("model") or self.model,
        )

    def _reply_from_sse(
        self, resp, on_text: Callable[[str], None] | None
    ) -> LLMReply:
        text_parts: list[str] = []
        calls: dict[int, dict] = {}
        finish_reason = None
        usage: dict = {}
        model = self.model
        for line in _read_lines(resp):
            line = line.strip()
            if not line or line.startswith(":") or not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                chunk = json.loads(data)
            except json.JSONDecodeError:
                continue
            if chunk.get("error"):
                raise LLMError(
                    "观象问数服务暂时不可用，请稍后重试",
                    detail="流式响应返回错误",
                )
            model = chunk.get("model") or model
            if chunk.get("usage"):
                usage = chunk["usage"]
            for choice in chunk.get("choices") or []:
                delta = choice.get("delta") or {}
                content = delta.get("content")
                if content:
                    text_parts.append(content)
                    if on_text is not None:
                        on_text(content)
                for call in delta.get("tool_calls") or []:
                    index = int(call.get("index") or 0)
                    slot = calls.setdefault(
                        index, {"id": "", "name": "", "arguments": ""}
                    )
                    if call.get("id"):
                        slot["id"] = call["id"]
                    function = call.get("function") or {}
                    if function.get("name"):
                        slot["name"] += function["name"]
                    if function.get("arguments"):
                        slot["arguments"] += function["arguments"]
                if choice.get("finish_reason"):
                    finish_reason = choice["finish_reason"]
        tool_calls = [
            {
                "id": slot["id"],
                "name": slot["name"],
                "arguments": _parse_tool_arguments(slot["arguments"]),
            }
            for _, slot in sorted(calls.items())
        ]
        return LLMReply(
            text="".join(text_parts),
            tool_calls=tool_calls,
            finish_reason=finish_reason,
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
            model=model,
        )

    def _chat(self, system: str, user: str, *, disable_thinking: bool = False) -> str:
        if not self.base_url or not self.api_key:
            raise LLMError("观象问数服务未配置，请联系管理员")
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0,
        }
        if disable_thinking:
            # 推理模型默认开 thinking；确定性任务关闭它，避免预算耗尽导致空输出
            payload["thinking"] = {"type": "disabled"}
        try:
            req = urllib.request.Request(
                f"{self.base_url}/chat/completions",
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {self.api_key}",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            return data["choices"][0]["message"]["content"]
        except urllib.error.HTTPError as e:
            # HTTPError 是 URLError 的子类，必须排在前面：401/404 与「网络不通」
            # 是两件事，管理员按 detail 一眼能分清该改密钥还是改地址
            logger.warning("LLM 接口调用失败：HTTP %s", e.code)
            raise LLMError(
                "观象问数服务暂时不可用，请稍后重试", detail=f"接口返回 HTTP {e.code}"
            ) from e
        except (urllib.error.URLError, TimeoutError) as e:
            logger.warning("LLM 接口调用失败：%s", type(e).__name__)
            raise LLMError(
                "观象问数服务暂时不可用，请稍后重试",
                detail="连不上接口地址，请检查地址与网络",
            ) from e
        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as e:
            logger.warning("LLM 接口调用失败：返回结构不符")
            raise LLMError(
                "观象问数服务暂时不可用，请稍后重试",
                detail="接口返回的不是预期的数据结构，请检查提供方与地址",
            ) from e

    def ping(self) -> str:
        """最轻的一次调用：只验证地址 / 密钥 / 模型名是否可用（连通测试用）。"""
        return self._chat("", "只回复 OK，不要输出其他内容。", disable_thinking=True)

    def select_domain(self, question: str, domains: list[dict]) -> str:
        return self._chat("", build_select_domain_prompt(question, domains)).strip()

    def identify_upload(
        self, headers: list[str], sample_rows: list[dict], routes: list[dict], column_maps: list[dict]
    ) -> dict | None:
        # 确定性 JSON 任务，关闭 thinking 省预算
        raw = self._chat("", build_upload_identify_prompt(headers, sample_rows, routes, column_maps), disable_thinking=True)
        return _parse_upload_identify(raw)

    def extract_table_semantics(
        self,
        table: str,
        columns: list[dict],
        sample_rows: list[dict],
        *,
        domain_hint: str | None = None,
    ) -> dict | None:
        raw = self._chat(
            "",
            build_extract_semantics_prompt(table, columns, sample_rows, domain_hint=domain_hint),
            disable_thinking=True,
        )
        return parse_extract_semantics(raw)

    def propose_table_design(
        self,
        headers: list[str],
        sample_rows: list[dict],
        *,
        domain_hint: str | None = None,
    ) -> dict | None:
        raw = self._chat(
            "",
            build_table_design_prompt(headers, sample_rows, domain_hint=domain_hint),
            disable_thinking=True,
        )
        return parse_table_design(raw)


class AnthropicClient:
    """Anthropic Messages 协议客户端（兼容端点，如 DeepSeek 的 /anthropic 网关）。

    配置从环境变量读取：
      ANTHROPIC_BASE_URL                    默认 https://api.anthropic.com
      ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN   鉴权（优先 API_KEY，其次 AUTH_TOKEN）
      LLM_MODEL                             模型名（本平台专用，优先于 ANTHROPIC_MODEL）
      ANTHROPIC_MODEL                       回退模型名，默认 claude-sonnet-5
    """

    DEFAULT_BASE_URL = "https://api.anthropic.com"
    DEFAULT_MODEL = "claude-sonnet-5"

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
    ) -> None:
        self.base_url = (
            base_url or os.getenv("ANTHROPIC_BASE_URL", self.DEFAULT_BASE_URL)
        ).rstrip("/")
        self.api_key = (
            api_key
            or os.getenv("ANTHROPIC_API_KEY", "")
            or os.getenv("ANTHROPIC_AUTH_TOKEN", "")
        )
        # 模型名优先读 LLM_MODEL（本平台专用，.env 可配），再回退 ANTHROPIC_MODEL；
        # 避免与外部工具注入的 ANTHROPIC_MODEL 环境变量相互污染。
        self.model = (
            model
            or os.getenv("LLM_MODEL", "")
            or os.getenv("ANTHROPIC_MODEL", "")
            or self.DEFAULT_MODEL
        )

    def complete(
        self,
        messages: list[dict],
        *,
        tools: list[dict] | None = None,
        temperature: float = 0,
        max_tokens: int = 4096,
        timeout: float = DEFAULT_LLM_TIMEOUT,
        stream: bool = False,
        on_text: Callable[[str], None] | None = None,
        on_reset: Callable[[], None] | None = None,
        retries: int = 1,
    ) -> LLMReply:
        if not self.base_url or not self.api_key:
            raise LLMError("观象问数服务未配置，请联系管理员")
        system, anthropic_messages = _anthropic_messages(messages)
        payload: dict = {
            "model": self.model,
            "max_tokens": max_tokens,
            "messages": anthropic_messages,
            "temperature": temperature,
        }
        if system:
            payload["system"] = system
        if tools:
            payload["tools"] = _anthropic_tools(tools)
        if stream:
            payload["stream"] = True

        def _once() -> LLMReply:
            if not stream:
                data = _post_json(
                    f"{self.base_url}/v1/messages",
                    payload,
                    self._headers(),
                    timeout,
                )
                return self._reply_from_json(data, on_text)
            return self._reply_from_stream(payload, timeout, on_text)

        return _with_retry(_once, retries=retries, on_reset=on_reset)

    def _headers(self) -> dict:
        return {
            "Content-Type": "application/json",
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
        }

    def _reply_from_stream(
        self,
        payload: dict,
        timeout: float,
        on_text: Callable[[str], None] | None,
    ) -> LLMReply:
        resp = _open_stream(
            f"{self.base_url}/v1/messages", payload, self._headers(), timeout
        )
        with resp:
            ctype = ""
            headers = getattr(resp, "headers", None)
            if headers is not None:
                ctype = str(headers.get("Content-Type") or "").lower()
            if "application/json" in ctype:
                raw = resp.read().decode("utf-8", errors="replace")
                try:
                    data = json.loads(raw)
                except json.JSONDecodeError as e:
                    raise LLMError(
                        "观象问数服务暂时不可用，请稍后重试",
                        detail="接口返回的不是预期的数据结构",
                    ) from e
                return self._reply_from_json(data, on_text)
            return self._reply_from_sse(resp, on_text)

    def _reply_from_json(
        self, data: dict, on_text: Callable[[str], None] | None
    ) -> LLMReply:
        texts: list[str] = []
        calls: list[dict] = []
        for block in data.get("content") or []:
            kind = block.get("type")
            if kind == "text":
                texts.append(block.get("text") or "")
            elif kind == "tool_use":
                calls.append({
                    "id": block.get("id") or "",
                    "name": block.get("name") or "",
                    "arguments": block.get("input") or {},
                })
        usage = data.get("usage") or {}
        text = "".join(texts)
        if on_text is not None and text:
            on_text(text)
        return LLMReply(
            text=text,
            tool_calls=calls,
            finish_reason=data.get("stop_reason"),
            prompt_tokens=int(usage.get("input_tokens") or 0),
            completion_tokens=int(usage.get("output_tokens") or 0),
            model=data.get("model") or self.model,
        )

    def _reply_from_sse(
        self, resp, on_text: Callable[[str], None] | None
    ) -> LLMReply:
        text_parts: list[str] = []
        calls: dict[int, dict] = {}
        finish_reason = None
        usage = {"input_tokens": 0, "output_tokens": 0}
        model = self.model
        for line in _read_lines(resp):
            line = line.strip()
            if not line or line.startswith(":") or not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if not data:
                continue
            try:
                event = json.loads(data)
            except json.JSONDecodeError:
                continue
            kind = event.get("type")
            if kind == "error":
                raise LLMError(
                    "观象问数服务暂时不可用，请稍后重试",
                    detail="流式响应返回错误",
                    retryable=True,
                )
            if kind == "message_start":
                message = event.get("message") or {}
                model = message.get("model") or model
                reported = message.get("usage") or {}
                if reported.get("input_tokens") is not None:
                    usage["input_tokens"] = int(reported.get("input_tokens") or 0)
            elif kind == "content_block_start":
                index = int(event.get("index") or 0)
                block = event.get("content_block") or {}
                if block.get("type") == "text":
                    text = block.get("text") or ""
                    if text:
                        text_parts.append(text)
                        if on_text is not None:
                            on_text(text)
                elif block.get("type") == "tool_use":
                    calls[index] = {
                        "id": block.get("id") or "",
                        "name": block.get("name") or "",
                        "arguments": "",
                        "input": block.get("input") or {},
                    }
            elif kind == "content_block_delta":
                index = int(event.get("index") or 0)
                delta = event.get("delta") or {}
                if delta.get("type") == "text_delta":
                    text = delta.get("text") or ""
                    if text:
                        text_parts.append(text)
                        if on_text is not None:
                            on_text(text)
                elif delta.get("type") == "input_json_delta":
                    slot = calls.setdefault(
                        index,
                        {"id": "", "name": "", "arguments": "", "input": {}},
                    )
                    slot["arguments"] += delta.get("partial_json") or ""
            elif kind == "message_delta":
                delta = event.get("delta") or {}
                if delta.get("stop_reason"):
                    finish_reason = delta["stop_reason"]
                reported = event.get("usage") or {}
                if reported.get("output_tokens") is not None:
                    usage["output_tokens"] = int(reported.get("output_tokens") or 0)
                if reported.get("input_tokens") is not None:
                    usage["input_tokens"] = int(reported.get("input_tokens") or 0)
            elif kind == "message_stop":
                break
        tool_calls = []
        for _, slot in sorted(calls.items()):
            raw = slot.get("arguments") or ""
            arguments = (
                _parse_tool_arguments(raw)
                if raw.strip()
                else (slot.get("input") or {})
            )
            tool_calls.append({
                "id": slot.get("id") or "",
                "name": slot.get("name") or "",
                "arguments": arguments,
            })
        return LLMReply(
            text="".join(text_parts),
            tool_calls=tool_calls,
            finish_reason=finish_reason,
            prompt_tokens=usage["input_tokens"],
            completion_tokens=usage["output_tokens"],
            model=model,
        )

    def _messages(self, system: str, user: str, *, disable_thinking: bool = False) -> str:
        if not self.base_url or not self.api_key:
            raise LLMError("观象问数服务未配置，请联系管理员")
        payload: dict = {
            "model": self.model,
            # 推理模型（deepseek-v4-pro 等）的 thinking 与 text 共享 max_tokens 预算；
            # 2048 会在复杂输出上把预算耗尽在 thinking，导致 text 块为空。放宽到 8192。
            "max_tokens": 8192,
            "messages": [{"role": "user", "content": user}],
            "temperature": 0,
        }
        if disable_thinking:
            # deepseek 推理模型默认开 thinking；确定性任务关闭它，
            # 省预算并避免 thinking 吃光 max_tokens 后 text 块为空。
            payload["thinking"] = {"type": "disabled"}
        if system:
            payload["system"] = system
        try:
            req = urllib.request.Request(
                f"{self.base_url}/v1/messages",
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "x-api-key": self.api_key,
                    "anthropic-version": "2023-06-01",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            logger.warning("LLM 接口调用失败：HTTP %s", e.code)
            raise LLMError(
                "观象问数服务暂时不可用，请稍后重试", detail=f"接口返回 HTTP {e.code}"
            ) from e
        except (urllib.error.URLError, TimeoutError) as e:
            logger.warning("LLM 接口调用失败：%s", type(e).__name__)
            raise LLMError(
                "观象问数服务暂时不可用，请稍后重试",
                detail="连不上接口地址，请检查地址与网络",
            ) from e
        except json.JSONDecodeError as e:
            logger.warning("LLM 接口调用失败：返回结构不符")
            raise LLMError(
                "观象问数服务暂时不可用，请稍后重试",
                detail="接口返回的不是预期的数据结构，请检查提供方与地址",
            ) from e
        parts = [
            block.get("text", "")
            for block in data.get("content", [])
            if block.get("type") == "text"
        ]
        return "".join(parts)

    def ping(self) -> str:
        """最轻的一次调用：只验证地址 / 密钥 / 模型名是否可用（连通测试用）。"""
        return self._messages("", "只回复 OK，不要输出其他内容。", disable_thinking=True)

    def select_domain(self, question: str, domains: list[dict]) -> str:
        return self._messages("", build_select_domain_prompt(question, domains)).strip()

    def identify_upload(
        self, headers: list[str], sample_rows: list[dict], routes: list[dict], column_maps: list[dict]
    ) -> dict | None:
        # 确定性 JSON 任务，关闭 thinking 省预算，避免 thinking 吃光 max_tokens 后内容为空
        raw = self._messages("", build_upload_identify_prompt(headers, sample_rows, routes, column_maps), disable_thinking=True)
        return _parse_upload_identify(raw)

    def extract_table_semantics(
        self,
        table: str,
        columns: list[dict],
        sample_rows: list[dict],
        *,
        domain_hint: str | None = None,
    ) -> dict | None:
        raw = self._messages(
            "",
            build_extract_semantics_prompt(table, columns, sample_rows, domain_hint=domain_hint),
            disable_thinking=True,
        )
        return parse_extract_semantics(raw)

    def propose_table_design(
        self,
        headers: list[str],
        sample_rows: list[dict],
        *,
        domain_hint: str | None = None,
    ) -> dict | None:
        raw = self._messages(
            "",
            build_table_design_prompt(headers, sample_rows, domain_hint=domain_hint),
            disable_thinking=True,
        )
        return parse_table_design(raw)


class UnavailableClient:
    """没有可用大模型时的占位实现：**调用即失败，绝不回退到环境变量**。

    构造时不抛异常（服务照常启动，问数不受影响）；任何 AI 动作都会得到
    用户侧的统一文案，具体原因只写进日志，给管理员看的那句在 `detail` 里。
    回退环境变量会让「界面上没配」和「界面上配错了」表现成同一种现象——
    显示正常，实际用的是谁也不知道。
    """

    def __init__(self, reason: str = ""):
        self.reason = reason

    def _fail(self):
        raise LLMError("观象问数服务未配置，请联系管理员", detail=self.reason or None)

    def complete(
        self,
        messages: list[dict],
        *,
        tools: list[dict] | None = None,
        temperature: float = 0,
        max_tokens: int = 4096,
        timeout: float = DEFAULT_LLM_TIMEOUT,
        stream: bool = False,
        on_text: Callable[[str], None] | None = None,
        on_reset: Callable[[], None] | None = None,
        retries: int = 1,
    ) -> LLMReply:
        self._fail()

    def select_domain(self, question: str, domains: list[dict]) -> str:
        self._fail()

    def identify_upload(
        self, headers: list[str], sample_rows: list[dict], routes: list[dict], column_maps: list[dict]
    ) -> dict | None:
        self._fail()

    def extract_table_semantics(
        self,
        table: str,
        columns: list[dict],
        sample_rows: list[dict],
        *,
        domain_hint: str | None = None,
    ) -> dict | None:
        self._fail()

    def propose_table_design(
        self,
        headers: list[str],
        sample_rows: list[dict],
        *,
        domain_hint: str | None = None,
    ) -> dict | None:
        self._fail()


def default_client(conn=None, *, env: dict | None = None) -> LLMClient:
    """启用中的大模型客户端（`sys_llm_config.is_default = 1` 的那一行）。

    - `conn` 传系统库连接时直接用它（请求链路把现成的连接递进来）；
      不传就自己开一个短连接（后台任务 / 脚本）。
    - **每次现解析**，不做进程内缓存：管理员换模型后下一次调用就生效。
    - 没有启用项、密钥没配、系统库不可达 → 返回 `UnavailableClient`，
      而不是抛异常或回退环境变量；原因只进日志与 `detail`。
    """
    from app.llm_config import LLMNotConfigured, build_client, require_default

    own = conn is None
    try:
        if own:
            from app.db import connect_sys

            conn = connect_sys()
        row = require_default(conn, env=env)
    except LLMNotConfigured as e:
        logger.info("大模型不可用：%s", e.detail)
        return UnavailableClient(e.detail)
    except Exception:  # noqa: BLE001 —— 系统库不可达 / 表还没建
        logger.warning("大模型配置解析失败：系统库不可达或 sys_llm_config 未建")
        return UnavailableClient("系统库不可达，无法读取大模型配置")
    finally:
        if own and conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass
    try:
        return build_client(row, env=env)
    except LLMError as e:  # pragma: no cover —— require_default 已挡住密钥缺失
        return UnavailableClient(e.detail or "")
