"""发布前配置体检（G5）：把「配错了不会报错、只会悄悄放水」的项查一遍。

这里刻意**不读 config 模块**，而是接受一份 env 映射：这样脚本能对着真实
环境跑，测试也能逐条构造（不需要改进程环境变量），且永远只回答
「配了没有 / 够不够长」，不回显任何值。

三态：
  pass  —— 可以上线；
  warn  —— 能跑，但有已知取舍（例如限流只在单进程内有效），要人知道；
  block —— 不能上线：这些问题上线后不会报错，只会静静地失去防护。
"""

from __future__ import annotations

import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

# SESSION_SECRET 最短长度：HS256 的密钥短于哈希输出长度就谈不上强度
MIN_SECRET_LENGTH = 32

# 业务库密码：变量名由查询源的 `secret_ref` 决定（注册时派生 `DS_<编码>_PASSWORD`，
# 存量部署沿用 `SALES_PASSWORD`）。体检拿不到库里的登记行，所以这里按前缀认。
QUERY_SOURCE_SECRET_PREFIX = "DS_"
LEGACY_QUERY_SOURCE_SECRET = "SALES_PASSWORD"

# 图表运行时随代码发布；缺了不会报错，只会让带图的报告没有图
REPORT_ASSET_DIR = Path(__file__).resolve().parent / "web_agent" / "assets"
REPORT_ASSET_FILES = ("chart.umd.js", "chart.LICENSE.txt", "VERSION")

# SQLite 系统库只是开发/测试形态；默认路径与 config 保持一致
BACKEND_DIR = Path(__file__).resolve().parents[1]
DEFAULT_SQLITE_SYS_DB = BACKEND_DIR / "dev" / "guanxiang_sys.sqlite"


@dataclass(frozen=True)
class Check:
    key: str
    label: str
    status: str  # pass / warn / block
    detail: str  # 现状（不回声任何值）
    hint: str  # 怎么改


def _value(env: Mapping[str, str], key: str) -> str:
    return (env.get(key) or "").strip()


def _module_available(name: str) -> bool:
    import importlib.util

    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ModuleNotFoundError, ValueError):
        return False


def _flag(env: Mapping[str, str], key: str) -> bool:
    return _value(env, key).lower() in {"1", "true", "yes", "on"}


def _check_session_secret(env: Mapping[str, str], production: bool) -> Check:
    secret = _value(env, "SESSION_SECRET")
    if not secret:
        if production:
            return Check(
                "session_secret", "会话签名密钥", "block",
                "未配置 SESSION_SECRET",
                "生产必须配置 SESSION_SECRET：留空会启用请求头身份回退，"
                "任何人都能伪造身份（开发模式才有意如此）",
            )
        return Check(
            "session_secret", "会话签名密钥", "warn",
            "开发模式：未配置 SESSION_SECRET，请求头身份回退已启用",
            "本地开发可以这样跑；上生产前必须配置长度 ≥32 的随机 SECRET",
        )
    if len(secret) < MIN_SECRET_LENGTH:
        return Check(
            "session_secret", "会话签名密钥", "block",
            f"SESSION_SECRET 长度不足（{len(secret)} 位）",
            f"请换成至少 {MIN_SECRET_LENGTH} 位的随机串；短密钥可被离线爆破，等同于没配",
        )
    return Check(
        "session_secret", "会话签名密钥", "pass",
        "已配置", "无需处理",
    )


def _check_cors(env: Mapping[str, str], production: bool) -> Check:
    raw = _value(env, "CORS_ORIGINS")
    origins = [item.strip() for item in raw.split(",") if item.strip()]
    if "*" in origins:
        return Check(
            "cors", "跨源白名单", "block",
            "CORS_ORIGINS 含通配符 *",
            "逐条写出来源域名：本服务同时允许携带凭据，浏览器会拒绝 通配 + 凭据 的组合，"
            "配了 * 等于既没放开、也没说清",
        )
    if not origins:
        return Check(
            "cors", "跨源白名单", "warn",
            "未配置 CORS_ORIGINS（使用默认值）",
            "生产请显式配置管理控制台的来源地址",
        )
    if production and any(origin.startswith("http://") for origin in origins):
        return Check(
            "cors", "跨源白名单", "warn",
            "含明文 http:// 来源",
            "生产建议全部使用 https://，否则令牌可能在传输中被截获",
        )
    return Check("cors", "跨源白名单", "pass", f"已配置 {len(origins)} 个来源", "无需处理")


def _check_admin_password(env: Mapping[str, str], production: bool) -> Check:
    """登录改用用户名密码后，唯一能从环境里看的是「有没有会话密钥可签」。

    口令强度在库里、不在环境里，体检看不到——所以这里只把**已知的弱默认口令**
    当作提醒：`ADMIN_DEFAULT_PASSWORD` 若被配置，说明部署时用了模板口令。
    """
    weak = _value(env, "ADMIN_DEFAULT_PASSWORD")
    if weak:
        return Check(
            "admin_password", "管理员口令", "warn",
            "检测到 ADMIN_DEFAULT_PASSWORD（可能仍在用模板口令）",
            "登录后立即在控制台改掉；口令以 PBKDF2 哈希入库，改了即生效",
        )
    return Check(
        "admin_password", "管理员口令", "pass",
        "未使用模板口令",
        "请确认所有管理员账号已设置口令（口令在库中，体检看不到）",
    )


# 大模型密钥：变量名由配置行的 secret_ref 决定（默认 `LLM_<编码>_API_KEY`），
# 存量部署沿用 `LLM_API_KEY` / `ANTHROPIC_*`。体检看不到库里的登记行，按前缀认。
LLM_SECRET_SUFFIX = "_API_KEY"
LLM_SECRET_PREFIX = "LLM_"
LEGACY_LLM_SECRETS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")


def _llm_secret_configured(env: Mapping[str, str]) -> bool:
    return any(
        _value(env, key)
        for key in env
        if key in LEGACY_LLM_SECRETS
        or (key.startswith(LLM_SECRET_PREFIX) and key.endswith(LLM_SECRET_SUFFIX))
    )


def _check_llm(env: Mapping[str, str], production: bool) -> Check:
    if _llm_secret_configured(env):
        return Check(
            "llm", "大模型", "pass",
            "已发现大模型密钥环境变量",
            "请确认管理端「安全与审计 → 大模型」已启用其中一个配置（体检看不到库里的登记行）",
        )
    return Check(
        "llm", "大模型", "warn",
        "未发现大模型密钥环境变量",
        f"启用中的配置的 secret_ref 指向的变量（{LLM_SECRET_PREFIX}<编码>{LLM_SECRET_SUFFIX} 或 "
        "LLM_API_KEY / ANTHROPIC_*）应在 .env 中配置；不影响已有数据域的问数与上传，"
        "AI 识别、表设计提案、元数据提取会不可用",
    )


def _query_source_secret_configured(env: Mapping[str, str]) -> bool:
    return any(
        _value(env, key)
        for key in env
        if key == LEGACY_QUERY_SOURCE_SECRET or key.startswith(QUERY_SOURCE_SECRET_PREFIX)
    )


def _check_databases(env: Mapping[str, str], production: bool) -> Check:
    driver = (_value(env, "GUANXIANG_SYS_DRIVER") or "sqlite").lower()
    if driver == "sqlite":
        raw_path = _value(env, "GUANXIANG_SYS_PATH")
        path = Path(raw_path) if raw_path else DEFAULT_SQLITE_SYS_DB
        if not path.is_absolute():
            path = (BACKEND_DIR / path).resolve()
        if not path.is_file():
            return Check(
                "databases", "数据库连接",
                "block" if production else "warn",
                "SQLite 系统库文件不存在",
                "先运行 python scripts/init_system_db.py --driver sqlite 建库",
            )
        if production:
            return Check(
                "databases", "数据库连接", "warn",
                "生产使用 SQLite 系统库（单写者）",
                "SQLite 适合单机/轻量部署：请把 GUANXIANG_SYS_PATH 指向持久化绝对路径"
                "并定期备份 .sqlite（含 -wal/-shm）；多用户高并发建议切 MySQL 或 PostgreSQL",
            )
        return Check(
            "databases", "数据库连接", "pass",
            "SQLite 系统库文件已就绪", "无需处理",
        )

    if driver == "postgresql":
        missing = [
            key
            for key in ("GUANXIANG_SYS_PASSWORD", "GUANXIANG_SYS_DB", "GUANXIANG_SYS_USER")
            if not _value(env, key)
        ]
        if missing:
            return Check(
                "databases", "数据库连接", "block",
                "PostgreSQL 系统库连接信息不完整",
                "请在 .env 中配置：" + "、".join(missing),
            )
        if not _module_available("psycopg"):
            return Check(
                "databases", "数据库连接", "block",
                "未安装 PostgreSQL 驱动 psycopg",
                "执行 pip install -r backend/requirements.txt",
            )
        return Check(
            "databases", "数据库连接", "pass",
            "PostgreSQL 系统库连接信息已配置", "无需处理",
        )

    if driver != "mysql":
        return Check(
            "databases", "数据库连接", "block",
            f"未知的系统库驱动：{driver}",
            "可选 sqlite（默认）/ mysql / postgresql",
        )

    missing = [
        key for key in ("GUANXIANG_SYS_PASSWORD",) if not _value(env, key)
    ]
    if missing:
        return Check(
            "databases", "数据库连接", "block",
            "缺少数据库密码变量",
            "请在 .env 中配置：" + "、".join(missing) + "（值只经环境变量传递，不要写进代码）",
        )
    if not _query_source_secret_configured(env):
        # 业务库不再是「内置」的：密码变量名跟着查询源的 secret_ref 走，
        # 这里只认得出前缀，认不出「当前查询源到底指哪个变量」——而环境变量
        # 里一个都没有时，问数与上传必然 503，所以要说清楚而不是放过
        return Check(
            "databases", "数据库连接", "warn",
            "未发现业务库密码环境变量",
            f"查询源的 secret_ref 指向的变量（{LEGACY_QUERY_SOURCE_SECRET} 或 "
            f"{QUERY_SOURCE_SECRET_PREFIX}<编码>_PASSWORD）应在 .env 中配置；"
            "配好后 /api/health/config 的 query_source 应为 ok",
        )
    return Check("databases", "数据库连接", "pass", "各库的密码均已配置", "无需处理")


def _check_secret_key(env: Mapping[str, str], production: bool) -> Check:
    """数据源密码主密钥：不配置也能跑（用环境变量密码），但界面保存密码不可用。"""
    raw = _value(env, "GUANXIANG_SECRET_KEY")
    if not raw:
        return Check(
            "secret_key", "数据源密码主密钥", "warn",
            "未配置 GUANXIANG_SECRET_KEY",
            "如需在管理端保存数据源密码，请配置 32 字节主密钥"
            "（64 位十六进制或 44 位 base64）；只用环境变量密码时可忽略",
        )
    try:
        from app.security import secrets as secret_box

        secret_box.load_key(env)
    except Exception:  # noqa: BLE001 —— 只回结论，不回显密钥
        return Check(
            "secret_key", "数据源密码主密钥", "block",
            "GUANXIANG_SECRET_KEY 格式不正确",
            "应为 32 字节：64 位十六进制或 44 位 base64",
        )
    return Check(
        "secret_key", "数据源密码主密钥", "pass",
        "已配置", "请备份主密钥：丢失后界面保存的密码无法解密",
    )


_OPTIONAL_DRIVERS = (
    ("psycopg", "PostgreSQL"),
    ("oracledb", "Oracle"),
    ("pymssql", "SQL Server"),
)


def _check_driver_packages(env: Mapping[str, str], production: bool) -> Check:
    missing = [label for module, label in _OPTIONAL_DRIVERS if not _module_available(module)]
    if missing:
        return Check(
            "drivers", "数据库驱动包", "warn",
            "未安装驱动：" + "、".join(missing),
            "对应类型的数据源将无法连接；请执行 pip install -r backend/requirements.txt",
        )
    return Check("drivers", "数据库驱动包", "pass", "PostgreSQL/Oracle/SQL Server 驱动已安装", "无需处理")


def _host(url: str) -> str:
    return urllib.parse.urlsplit(url).netloc.lower()


def _check_web_login(env: Mapping[str, str], production: bool) -> Check:
    """Web 问数端登录：开源版使用管理员账号 + HttpOnly Cookie。"""
    base = _value(env, "WEB_BASE_URL")
    if production:
        if not base.lower().startswith("https://"):
            return Check(
                "web_login", "Web 登录入口", "block",
                "WEB_BASE_URL 不是 https",
                "生产门户必须使用 https：会话 Cookie 与报告都经此地址传输",
            )
        if not _flag(env, "COOKIE_SECURE"):
            return Check(
                "web_login", "Web 登录入口", "block",
                "COOKIE_SECURE 未开启",
                "生产必须设置 COOKIE_SECURE=true，否则浏览器会在 http 下发送会话 Cookie",
            )
        return Check(
            "web_login", "Web 登录入口", "pass",
            "已启用账号登录",
            "无需处理",
        )
    return Check(
        "web_login", "Web 登录入口", "pass",
        "本地开发：账号登录",
        "生产前请设置 WEB_BASE_URL=https://... 与 COOKIE_SECURE=true",
    )


def _check_web_assets(asset_dir: Path | None = None) -> Check:
    """报告运行时资产：Chart.js、许可证、版本指纹。"""
    directory = asset_dir or REPORT_ASSET_DIR
    missing = [name for name in REPORT_ASSET_FILES if not (directory / name).is_file()]
    if missing:
        return Check(
            "web_assets", "报告运行时资产", "block",
            f"缺少 {len(missing)} 个报告资产文件",
            "以下文件必须随代码发布：" + "、".join(missing)
            + "（重新执行安装步骤，不要手工复制未知版本）",
        )
    return Check(
        "web_assets", "报告运行时资产", "pass",
        "Chart.js、许可证与版本指纹齐全",
        "无需处理",
    )


def _check_ratelimit(env: Mapping[str, str], production: bool) -> Check:
    """限流是进程内实现：多 worker 时每个进程各算一份配额，等于把上限乘以 worker 数。

    这不是「配错了」，而是「换了部署方式就会失效」，所以查的是 worker 数而不是配置项。
    """
    workers = 1
    for key in ("WEB_CONCURRENCY", "UVICORN_WORKERS"):
        raw = _value(env, key)
        if raw.isdigit():
            workers = max(workers, int(raw))
    if workers > 1:
        return Check(
            "ratelimit", "接口限流", "block",
            f"配置了 {workers} 个 worker 进程",
            "限流是进程内内存实现，多 worker 时每个进程各算一份配额，实际放行量会成倍放大；"
            "请单进程运行，或先把限流改为共享存储（Redis）",
        )
    return Check(
        "ratelimit", "接口限流", "pass",
        "单进程部署，限流配额按进程生效",
        "需要多 worker 时请先改共享存储限流",
    )


def run_checks(
    env: Mapping[str, str],
    *,
    production: bool,
    asset_dir: Path | None = None,
) -> list[Check]:
    """按固定顺序跑全部检查（顺序稳定，输出与快照可比对）。"""
    return [
        _check_session_secret(env, production),
        _check_admin_password(env, production),
        _check_cors(env, production),
        _check_llm(env, production),
        _check_databases(env, production),
        _check_secret_key(env, production),
        _check_driver_packages(env, production),
        _check_web_login(env, production),
        _check_web_assets(asset_dir),
        _check_ratelimit(env, production),
    ]


def summarize(checks: list[Check]) -> dict:
    """汇总：有阻断就是 block，否则有警告就是 warn，全通过才 ok。"""
    blocks = sum(1 for c in checks if c.status == "block")
    warns = sum(1 for c in checks if c.status == "warn")
    status = "block" if blocks else ("warn" if warns else "ok")
    return {"status": status, "blocks": blocks, "warns": warns, "total": len(checks)}
