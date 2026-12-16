"""思考深度档位：Web 问数每轮分析步数与查询预算。

档位是**每次提问**的预算，不是全局配置：
  快速 20 / 跨域 40 / 多域 60 / 更长 80 / 最高 200。

`rounds` 是一次分析循环允许的最大模型决策轮次（同一步可含多个工具调用）；
`max_sql_calls` 与步数同量级，只作为防止失控查询的安全阀。旧调用方不传
档位时按数据域数量自动取档（1→20、2→40、3→60、4→80）。
"""

from __future__ import annotations

from dataclasses import dataclass

#: 自动档：数据域越多，默认给的分析步数越多（只升不降由前端控制）。
_AUTO_BY_DOMAIN_COUNT = {
    0: "fast",
    1: "fast",
    2: "cross_domain",
    3: "multi_domain",
    4: "extended",
}


@dataclass(frozen=True)
class DepthPreset:
    key: str
    label: str
    rounds: int
    max_sql_calls: int


DEPTH_PRESETS: tuple[DepthPreset, ...] = (
    DepthPreset("fast", "快速", 20, 20),
    DepthPreset("cross_domain", "跨域", 40, 40),
    DepthPreset("multi_domain", "多域", 60, 60),
    DepthPreset("extended", "更长", 80, 80),
    DepthPreset("maximum", "最高", 200, 200),
)
DEPTH_BY_KEY: dict[str, DepthPreset] = {
    preset.key: preset for preset in DEPTH_PRESETS
}

DEFAULT_DEPTH = "fast"
DEFAULT_MAX_STEPS = DEPTH_BY_KEY[DEFAULT_DEPTH].rounds
DEFAULT_MAX_SQL_CALLS = DEPTH_BY_KEY[DEFAULT_DEPTH].max_sql_calls


def auto_depth(domain_count: int) -> str:
    """按数据域数量给默认档位；超过 4 个域按 4 个域处理。"""
    try:
        count = int(domain_count)
    except (TypeError, ValueError):
        count = 0
    if count <= 1:
        return "fast"
    if count == 2:
        return "cross_domain"
    if count == 3:
        return "multi_domain"
    return "extended"


def _preset_for(key: str) -> DepthPreset:
    preset = DEPTH_BY_KEY.get(key)
    if preset is None:
        raise ValueError(f"未知的思考深度：{key}")
    return preset


def parse_depth(value: str | None, *, domain_count: int) -> DepthPreset:
    """解析调用方显式传入的档位；None/空串按域数自动取档。

    非法值抛 ValueError，由 API 转成中文 422（不静默降档）。
    """
    key = str(value or "").strip()
    if not key:
        key = auto_depth(domain_count)
    return _preset_for(key)


def load_depth(value: str | None, *, domain_count: int) -> DepthPreset:
    """读取持久化档位：旧值/脏值回退到自动档，不阻断任务。"""
    try:
        return parse_depth(value, domain_count=domain_count)
    except (TypeError, ValueError):
        return DEPTH_BY_KEY[auto_depth(domain_count)]


def depth_labels() -> str:
    return "、".join(preset.label for preset in DEPTH_PRESETS)


def depth_payload() -> list[dict]:
    """供接口/前端复用的档位清单（数值由服务端提供，避免文案漂移）。"""
    return [
        {
            "key": preset.key,
            "label": preset.label,
            "rounds": preset.rounds,
            "max_sql_calls": preset.max_sql_calls,
        }
        for preset in DEPTH_PRESETS
    ]
