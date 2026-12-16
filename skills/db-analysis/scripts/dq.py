#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数据库分析技能 CLI：通过观象问数服务的分析接口只读查询数据。

子命令：
  init                                     在**当前工作目录**生成 config.yaml 模板
  check                                    检查 config.yaml 是否合法可用（含连通性探测）
  config                                   显示当前生效配置（API Key 打码，不回显明文）
  domains                                  列出你有权限的数据域
  schema  --domain N [--table T]           查看域内表/列/示例值/指标口径
  query   --domain N --sql "SELECT ..."    执行只读分析 SQL
          [--year Y --month M] [--purpose "..."]

配置文件：**当前工作目录下的 config.yaml**（YAML 格式）。
技能包根目录自带一份示例 `config.example.yaml`，复制为 config.yaml 填写即可。
搜索顺序（取第一个存在的）：
  1) --config <路径>  或  环境变量 GUANXIANG_CONFIG
  2) ./config.yaml              当前工作目录（推荐位置）
  3) ./.guanxiang/config.yaml      当前工作目录的子目录
  4) ~/.guanxiang/config.yaml      兜底：用户主目录

config.yaml 内容：
  base_url: http://127.0.0.1:8001     # 观象问数服务地址
  api_key: "管理员签发的密钥"              # 管理员签发的分析接口密钥
  timeout_seconds: 90                 # 可选，单次请求超时秒数

配置优先级：命令行 --base-url > 环境变量 > config.yaml。

安全约定（重要，请勿修改）：
  * API Key 只从「配置文件 / 环境变量」读取，**不提供 --api-key 命令行参数**，
    因此密钥不会出现在命令行、shell 历史或 AI 对话记录里。
  * 所有输出（config/check 子命令、错误信息）都对密钥打码，并做兜底擦除，绝不回显明文。
  * YAML 一律用 safe_load 解析（不构造任意对象）。

输出：JSON（UTF-8，ensure_ascii=False）。
退出码：0 成功 / 1 配置缺失或非法 / 2 请求被拒（4xx）/ 3 网络或服务错误（5xx/连接失败）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

try:  # PyYAML 可选：装了就用完整解析，没装退回内置的扁平子集解析
    import yaml  # type: ignore

    _HAS_YAML = True
except ImportError:  # pragma: no cover —— 取决于运行环境
    yaml = None  # type: ignore
    _HAS_YAML = False

DEFAULT_TIMEOUT_SECONDS = 90  # 后端查询超时 30s + 网络与序列化余量

EXIT_OK = 0
EXIT_CONFIG = 1
EXIT_REJECTED = 2
EXIT_SERVICE = 3

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}

ENV_BASE_URL = "GUANXIANG_BASE_URL"
ENV_API_KEY = "GUANXIANG_API_KEY"
ENV_CONFIG = "GUANXIANG_CONFIG"

CONFIG_FILENAME = "config.yaml"

# 技能包根目录（scripts/ 的上一级）——用于提示「配置别放进会被打包的目录」
SKILL_ROOT = Path(__file__).resolve().parent.parent

# 技能包内自带的配置示例：init 优先照抄它，保证生成的模板与用户看到的示例一致
EXAMPLE_FILENAME = "config.example.yaml"

CONFIG_TEMPLATE = """\
# 数据库分析技能配置（YAML）
# 位置：技能运行的当前工作目录下，文件名必须是 config.yaml
#
# 安全提示：本文件含密钥，请勿提交代码仓库、上传网盘或转发他人。

# 观象问数服务地址（本机后端为 http://127.0.0.1:8001）
base_url: http://127.0.0.1:8001

# 管理员签发的分析接口密钥（向管理员申请）。
# 请直接在编辑器里填写，不要粘贴到聊天窗口或命令行。
api_key: ""

# 单次请求超时秒数，默认 90（后端查询超时 30s + 网络余量）
timeout_seconds: 90
"""


class _ConfigError(Exception):
    """配置文件缺失、无法读取或格式非法。"""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """禁止跟随重定向（避免把 X-Api-Key 转发到其他主机）。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


def _fail(message: str, code: int) -> None:
    print(f"错误：{message}", file=sys.stderr)
    raise SystemExit(code)


def _scrub(text: str, secret: str) -> str:
    """兜底：任何将要输出的文本里若混入密钥，一律替换掉。"""
    if secret and secret in text:
        return text.replace(secret, "***")
    return text


def _mask(secret: str) -> str:
    """给密钥打码，只保留格式前缀与长度，不泄露任何有效字符。"""
    if not secret:
        return "(未配置)"
    return f"{secret[:3]}…（共 {len(secret)} 字符，已隐藏）"


def _parser_name() -> str:
    return "PyYAML" if _HAS_YAML else "内置解析器（仅支持顶层 key: value）"


def _template_text() -> str:
    """init 写入的模板内容：优先照抄技能包自带的 config.example.yaml。"""
    try:
        return (SKILL_ROOT / EXAMPLE_FILENAME).read_text(encoding="utf-8")
    except OSError:
        return CONFIG_TEMPLATE


# --------------------------------------------------------------------------
# YAML 解析
# --------------------------------------------------------------------------


def _parse_simple_yaml(text: str) -> dict:
    """内置的极简 YAML 子集解析：只认顶层 `key: value`（支持注释与引号）。

    仅在未安装 PyYAML 时作为兜底；配置文件是扁平结构，够用。
    遇到嵌套/列表等复杂结构会明确报错，而不是静默解析错。
    """
    result: dict = {}
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("- ") or raw[:1] in {" ", "\t"}:
            raise ValueError(f"第 {lineno} 行：内置解析器只支持顶层 key: value（不支持嵌套/列表）")
        if ":" not in line:
            raise ValueError(f"第 {lineno} 行：缺少 ':'，应为 `key: value`")
        key, _, value = line.partition(":")
        key = key.strip().strip("\"'")
        value = value.strip()
        if not key:
            raise ValueError(f"第 {lineno} 行：键名为空")
        if value[:1] in {"'", '"'}:
            quote = value[0]
            end = value.find(quote, 1)
            if end == -1:
                raise ValueError(f"第 {lineno} 行：引号未闭合")
            value = value[1:end]
        else:
            value = value.split(" #", 1)[0].strip()
            if value in {"", "~", "null"}:
                value = ""
            else:
                try:
                    value = int(value)
                except ValueError:
                    pass
        result[key] = value
    return result


def _parse_yaml_text(text: str, path: Path) -> dict:
    if _HAS_YAML:
        try:
            data = yaml.safe_load(text)  # 绝不使用 yaml.load（不构造任意对象）
        except yaml.YAMLError as err:  # type: ignore[attr-defined]
            raise _ConfigError(f"配置文件 {path} 不是合法 YAML：{err}") from err
    else:
        try:
            data = _parse_simple_yaml(text)
        except ValueError as err:
            raise _ConfigError(f"配置文件 {path} 不是合法 YAML：{err}") from err

    if data is None:  # 空文件
        return {}
    if not isinstance(data, dict):
        raise _ConfigError(f"配置文件 {path} 顶层必须是键值映射（key: value）")
    return {k: v for k, v in data.items() if not str(k).startswith("_")}


# --------------------------------------------------------------------------
# 配置文件定位与读取
# --------------------------------------------------------------------------


def _candidate_paths(explicit: str | None) -> list[Path]:
    """按优先级返回候选配置文件路径。"""
    if explicit:
        return [Path(explicit).expanduser()]
    env_path = (os.getenv(ENV_CONFIG) or "").strip()
    if env_path:
        return [Path(env_path).expanduser()]
    cwd = Path.cwd()
    return [
        cwd / CONFIG_FILENAME,                    # 工作目录（推荐）
        cwd / ".guanxiang" / CONFIG_FILENAME,        # 工作目录子目录
        Path.home() / ".guanxiang" / CONFIG_FILENAME,  # 兜底：用户主目录
    ]


def _locate_config(explicit: str | None) -> tuple[Path | None, list[Path]]:
    """返回 (命中的配置文件, 搜索过的候选列表)。显式指定但不存在则报错。"""
    candidates = _candidate_paths(explicit)
    if explicit or (os.getenv(ENV_CONFIG) or "").strip():
        # 用户明确指定了路径：找不到就直接报错，不要静默回退到默认位置
        path = candidates[0]
        if not path.exists():
            raise _ConfigError(
                f"指定的配置文件不存在：{path}\n"
                f"（可用 --config 指定路径，或运行 `python scripts/dq.py init` 生成模板）"
            )
        return path, candidates
    for path in candidates:
        if path.exists():
            return path, candidates
    return None, candidates


def _load_config_file(path: Path) -> dict:
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as err:
        raise _ConfigError(f"无法读取配置文件 {path}：{err}") from err
    return _parse_yaml_text(raw, path)


def _secure_file(path: Path) -> None:
    """尽量收紧配置文件权限（POSIX 下 chmod 600）。"""
    if os.name == "posix":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def _warn_if_insecure(path: Path) -> None:
    """POSIX 下若配置文件对同组/其他用户可读则告警。"""
    if os.name != "posix":
        return
    try:
        mode = path.stat().st_mode
    except OSError:
        return
    if mode & 0o077:
        print(
            f"警告：配置文件 {path} 对其他用户可读，建议执行 chmod 600 {path}",
            file=sys.stderr,
        )


def _warn_if_inside_skill(path: Path) -> None:
    """配置文件若落在技能包内，打包分发时会被一起带走。"""
    try:
        path.resolve().relative_to(SKILL_ROOT)
    except (ValueError, OSError):
        return
    print(
        f"警告：配置文件位于技能包内（{path}），打包/上传技能时可能一并外泄；"
        f"建议改放到工作目录：{Path.cwd() / CONFIG_FILENAME}",
        file=sys.stderr,
    )


# --------------------------------------------------------------------------
# 配置解析
# --------------------------------------------------------------------------


@dataclass
class Config:
    base_url: str = ""
    api_key: str = ""
    timeout: int = DEFAULT_TIMEOUT_SECONDS
    base_url_source: str = "未配置"
    api_key_source: str = "未配置"
    config_path: Path | None = None
    searched: list[Path] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    file_error: str | None = None


def _config_hint(cfg: Config) -> str:
    """配置缺失时给用户的可执行指引（不含密钥）。"""
    if cfg.config_path:
        return f"当前配置文件：{cfg.config_path}（请在文件中修正上述问题后重试）"
    lines = [
        f"未找到 {CONFIG_FILENAME}，请先运行：",
        "  python scripts/dq.py init",
        "然后在当前工作目录下编辑该文件（已查找位置）：",
    ]
    lines += [f"  - {p}" for p in cfg.searched]
    return "\n".join(lines)


def resolve_config(args, required: bool = True) -> Config:
    """合并「命令行 > 环境变量 > 配置文件」，得到最终配置。"""
    cfg = Config()
    explicit = getattr(args, "config", None)

    try:
        cfg.config_path, cfg.searched = _locate_config(explicit)
    except _ConfigError as err:
        cfg.file_error = str(err)
        cfg.searched = _candidate_paths(explicit)
        if required:
            _fail(str(err), EXIT_CONFIG)

    file_cfg: dict = {}
    if cfg.config_path is not None and cfg.file_error is None:
        try:
            file_cfg = _load_config_file(cfg.config_path)
        except _ConfigError as err:
            cfg.file_error = str(err)
            if required:
                _fail(str(err), EXIT_CONFIG)
        else:
            _warn_if_insecure(cfg.config_path)
            _warn_if_inside_skill(cfg.config_path)

    if cfg.file_error:
        cfg.problems.append(cfg.file_error)

    # ---- base_url：命令行 > 环境变量 > 配置文件 ----
    cli_base_url = (getattr(args, "base_url", None) or "").strip()
    env_base_url = (os.getenv(ENV_BASE_URL) or "").strip()
    file_base_url = str(file_cfg.get("base_url") or "").strip()
    if cli_base_url:
        cfg.base_url, cfg.base_url_source = cli_base_url, "命令行 --base-url"
    elif env_base_url:
        cfg.base_url, cfg.base_url_source = env_base_url, f"环境变量 {ENV_BASE_URL}"
    elif file_base_url:
        cfg.base_url, cfg.base_url_source = file_base_url, f"配置文件 {cfg.config_path}"
    cfg.base_url = cfg.base_url.rstrip("/")

    # ---- api_key：环境变量 > 配置文件（**没有命令行来源**）----
    env_api_key = (os.getenv(ENV_API_KEY) or "").strip()
    file_api_key = str(file_cfg.get("api_key") or "").strip()
    if env_api_key:
        cfg.api_key, cfg.api_key_source = env_api_key, f"环境变量 {ENV_API_KEY}"
    elif file_api_key:
        cfg.api_key, cfg.api_key_source = file_api_key, f"配置文件 {cfg.config_path}"

    # ---- 超时（仅配置文件可调）----
    raw_timeout = file_cfg.get("timeout_seconds")
    if raw_timeout is not None and raw_timeout != "":
        try:
            cfg.timeout = int(raw_timeout)
            if cfg.timeout <= 0:
                raise ValueError
        except (TypeError, ValueError):
            cfg.problems.append(
                f"配置项 timeout_seconds 非法（需为正整数）：{raw_timeout!r}"
            )

    if not cfg.base_url:
        cfg.problems.append(
            f"缺少服务地址 base_url（config.yaml 中的 base_url，或环境变量 {ENV_BASE_URL}）"
        )
    if not cfg.api_key:
        cfg.problems.append(
            f"缺少 API Key（config.yaml 中的 api_key，或环境变量 {ENV_API_KEY}）"
        )

    if required and cfg.problems:
        _fail("\n".join(cfg.problems + ["", _config_hint(cfg)]), EXIT_CONFIG)

    return cfg


def _url_problem(base_url: str) -> str | None:
    """返回地址不合法时的说明；合法返回 None。"""
    parsed = urllib.parse.urlparse(base_url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return f"服务地址不合法：{base_url}（示例：http://127.0.0.1:8001）"
    return None


def _check_base_url(cfg: Config) -> None:
    problem = _url_problem(cfg.base_url)
    if problem:
        _fail(problem, EXIT_CONFIG)
    parsed = urllib.parse.urlparse(cfg.base_url)
    if parsed.scheme != "https" and parsed.hostname not in _LOOPBACK_HOSTS:
        print(
            "警告：服务地址不是 HTTPS，API Key 将以明文传输；"
            "远程访问请使用 https:// 或经可信内网访问",
            file=sys.stderr,
        )


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------


def _error_detail(err: urllib.error.HTTPError, api_key: str) -> str:
    """尽力读取后端返回的中文 detail；读不到就返回通用说明。"""
    try:
        body = err.read().decode("utf-8", errors="replace")
        detail = json.loads(body).get("detail")
        if isinstance(detail, str) and detail.strip():
            return _scrub(detail.strip(), api_key)
        return _scrub(body[:200], api_key) if body else "服务未返回错误详情"
    except Exception:  # noqa: BLE001 —— 错误解析失败不影响退出语义
        return "服务返回了无法解析的错误信息"


def _call(cfg: Config, method: str, path: str, payload: dict | None = None):
    """发一次请求。返回 (ok, data) 或 (False, (http_code, message))。不打印、不退出。"""
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(cfg.base_url + path, data=data, method=method)
    request.add_header("X-Api-Key", cfg.api_key)
    if data is not None:
        request.add_header("Content-Type", "application/json")

    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(request, timeout=cfg.timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        try:
            return True, json.loads(raw)
        except json.JSONDecodeError:
            return False, (
                resp.status,
                f"响应不是合法 JSON（请确认服务地址指向观象问数服务：{cfg.base_url}）",
            )
    except urllib.error.HTTPError as err:
        return False, (err.code, _error_detail(err, cfg.api_key))
    except urllib.error.URLError as err:
        return False, (0, _scrub(str(getattr(err, "reason", err)), cfg.api_key))
    except TimeoutError:
        return False, (0, "请求超时：查询可能过重，请缩小时间范围或增加聚合条件后重试")
    except OSError as err:
        return False, (0, _scrub(str(err), cfg.api_key))


def _request(args, method: str, path: str, payload: dict | None = None):
    cfg = resolve_config(args)
    _check_base_url(cfg)
    ok, result = _call(cfg, method, path, payload)
    if ok:
        return result
    code, message = result
    if 400 <= code < 500:
        print(f"请求被拒绝（HTTP {code}）：{message}", file=sys.stderr)
        raise SystemExit(EXIT_REJECTED)
    if code >= 500:
        print(f"服务错误（HTTP {code}）：{message}", file=sys.stderr)
        raise SystemExit(EXIT_SERVICE)
    print(f"无法连接观象问数服务，请检查服务地址与网络：{message}", file=sys.stderr)
    raise SystemExit(EXIT_SERVICE)


def _print_json(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


# --------------------------------------------------------------------------
# 子命令
# --------------------------------------------------------------------------


def cmd_init(args) -> None:
    explicit = getattr(args, "config", None)
    path = Path(explicit).expanduser() if explicit else Path.cwd() / CONFIG_FILENAME
    if path.exists() and not args.force:
        _fail(
            f"配置文件已存在：{path}\n"
            f"（如需覆盖请加 --force；如需查看现有配置请运行 `python scripts/dq.py config`）",
            EXIT_CONFIG,
        )
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_template_text(), encoding="utf-8")
    except OSError as err:
        _fail(f"无法写入配置文件 {path}：{err}", EXIT_CONFIG)
    _secure_file(path)
    _print_json(
        {
            "created": str(path),
            "example": str(SKILL_ROOT / EXAMPLE_FILENAME),
            "next_step": [
                f"用文本编辑器打开 {path}",
                '把管理员签发的密钥填到 api_key 字段（该字段当前为空字符串 ""）',
                "保存后运行 `python scripts/dq.py check` 检查合法性",
            ],
            "warning": "请勿把密钥粘贴到聊天窗口或命令行；本文件含密钥，不要提交代码仓库或外发。",
        }
    )


def cmd_config(args) -> None:
    """诊断用：显示生效配置（密钥打码）。配置缺失时也正常返回，不硬失败。"""
    cfg = resolve_config(args, required=False)
    _print_json(
        {
            "base_url": cfg.base_url or "(未配置)",
            "base_url_source": cfg.base_url_source,
            "api_key": _mask(cfg.api_key),
            "api_key_source": cfg.api_key_source,
            "timeout_seconds": cfg.timeout,
            "config_file": str(cfg.config_path) if cfg.config_path else None,
            "yaml_parser": _parser_name(),
            "searched_paths": [str(p) for p in cfg.searched],
            "problems": cfg.problems,
            "hint": _config_hint(cfg) if cfg.problems else None,
        }
    )


def cmd_check(args) -> None:
    """检查 config.yaml 是否合法可用：存在 → 语法 → 必填 → 地址格式 → 连通性。"""
    cfg = resolve_config(args, required=False)
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": ok, "detail": detail})

    # 1) 文件存在
    add(
        "配置文件存在",
        cfg.config_path is not None,
        str(cfg.config_path)
        if cfg.config_path
        else f"未找到 {CONFIG_FILENAME}；已查找：" + "、".join(str(p) for p in cfg.searched),
    )

    # 2) YAML 语法
    if cfg.config_path is None:
        add("YAML 语法", False, "跳过：文件不存在")
    elif cfg.file_error:
        add("YAML 语法", False, cfg.file_error)
    else:
        add("YAML 语法", True, f"解析通过（{_parser_name()}）")

    # 3) 必填项
    add("base_url", bool(cfg.base_url), cfg.base_url or "缺失")
    add("api_key", bool(cfg.api_key), _mask(cfg.api_key))

    # 4) 超时合法性
    timeout_bad = [p for p in cfg.problems if "timeout_seconds" in p]
    add(
        "timeout_seconds",
        not timeout_bad,
        timeout_bad[0] if timeout_bad else str(cfg.timeout),
    )

    # 5) 服务地址格式
    if not cfg.base_url:
        add("服务地址格式", False, "跳过：base_url 缺失")
    else:
        problem = _url_problem(cfg.base_url)
        add("服务地址格式", problem is None, problem or cfg.base_url)

    # 6) 连通性 + 密钥可用性
    blocking = [
        p
        for p in cfg.problems
        if "缺少服务地址" in p or "缺少 API Key" in p or p == cfg.file_error
    ]
    if blocking:
        add("服务连通性", False, "跳过：配置不完整，请先修正上面的问题")
    elif getattr(args, "offline", False):
        add("服务连通性", True, "跳过：--offline")
    elif _url_problem(cfg.base_url):
        add("服务连通性", False, "跳过：服务地址不合法")
    else:
        ok, result = _call(cfg, "GET", "/api/analysis/domains")
        if ok:
            count = len(result.get("items", [])) if isinstance(result, dict) else 0
            add("服务连通性", True, f"连接成功，该密钥可访问 {count} 个数据域")
        else:
            code, message = result
            if code == 401:
                add("服务连通性", False, f"密钥无效或已停用（HTTP 401）：{message}")
            elif code == 403:
                add("服务连通性", False, f"该账号不可用或无数据域权限（HTTP 403）：{message}")
            elif code:
                add("服务连通性", False, f"服务返回 HTTP {code}：{message}")
            else:
                add("服务连通性", False, f"无法连接：{message}")

    valid = all(c["ok"] for c in checks)
    _print_json(
        {
            "valid": valid,
            "config_file": str(cfg.config_path) if cfg.config_path else None,
            "checks": checks,
            "next_step": (
                "配置合法，可以开始分析（python scripts/dq.py domains）"
                if valid
                else "请按上面未通过的检查项修正 config.yaml 后重新运行 check"
            ),
        }
    )
    raise SystemExit(EXIT_OK if valid else EXIT_CONFIG)


def cmd_domains(args) -> None:
    _print_json(_request(args, "GET", "/api/analysis/domains"))


def cmd_schema(args) -> None:
    path = f"/api/analysis/schema?domain_id={int(args.domain)}"
    if args.table:
        path += "&table=" + urllib.parse.quote(args.table)
    _print_json(_request(args, "GET", path))


def cmd_query(args) -> None:
    if (args.year is None) != (args.month is None):
        _fail("--year 与 --month 需同时提供（缺省为当前月）", EXIT_CONFIG)
    payload: dict = {"domain_id": int(args.domain), "sql": args.sql}
    if args.year is not None:
        payload["year_months"] = [[int(args.year), int(args.month)]]
    if args.purpose:
        payload["purpose"] = args.purpose

    result = _request(args, "POST", "/api/analysis/query", payload)
    _print_json(result)
    if result.get("truncated"):
        print(
            "提示：结果超过 1000 行已截断，请增加聚合/过滤条件或 LIMIT 后重试",
            file=sys.stderr,
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dq.py", description="数据库分析技能 CLI（只读查询）"
    )
    parser.add_argument(
        "--config",
        default=None,
        help=f"配置文件路径（默认自动搜索当前工作目录下的 {CONFIG_FILENAME}）",
    )
    parser.add_argument(
        "--base-url",
        default=None,
        help="观象问数服务地址（覆盖配置文件与环境变量；密钥无命令行参数）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="在当前工作目录生成 config.yaml 模板")
    p_init.add_argument("--force", action="store_true", help="覆盖已存在的配置文件")

    p_check = sub.add_parser("check", help="检查 config.yaml 是否合法可用")
    p_check.add_argument(
        "--offline", action="store_true", help="跳过连通性探测（只做静态校验）"
    )

    sub.add_parser("config", help="显示当前生效配置（密钥打码）")

    sub.add_parser("domains", help="列出有权限的数据域")

    p_schema = sub.add_parser("schema", help="查看域内表/列/示例值/指标口径")
    p_schema.add_argument("--domain", type=int, required=True, help="数据域 id")
    p_schema.add_argument("--table", default=None, help="只看单表")

    p_query = sub.add_parser("query", help="执行只读分析 SQL")
    p_query.add_argument("--domain", type=int, required=True, help="数据域 id")
    p_query.add_argument("--sql", required=True, help="单条 SELECT（可用 WITH/CTE）")
    p_query.add_argument("--year", type=int, default=None, help="查询期间：年")
    p_query.add_argument("--month", type=int, default=None, help="查询期间：月")
    p_query.add_argument("--purpose", default=None, help="分析目的（审计用，≤200 字）")
    return parser


def main(argv: list[str] | None = None) -> None:
    # Windows 控制台默认 GBK，中文 JSON 必须显式 UTF-8
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001 —— 非 TextIOWrapper 环境忽略
        pass

    args = build_parser().parse_args(argv)
    commands = {
        "init": cmd_init,
        "check": cmd_check,
        "config": cmd_config,
        "domains": cmd_domains,
        "schema": cmd_schema,
        "query": cmd_query,
    }
    commands[args.command](args)


if __name__ == "__main__":
    main()
