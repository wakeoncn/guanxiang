"""集中配置：从环境变量读取数据库连接信息，避免凭据硬编码。

用法：先 `cp .env.example .env` 并填真实值，再启动脚本。
"""

from dataclasses import dataclass
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

BACKEND_DIR = Path(__file__).resolve().parent


def _env(key: str, default: str = "") -> str:
    return os.getenv(key, default).strip()


def _int_env(key: str, default: int, *, minimum: int | None = None) -> int:
    try:
        value = int(_env(key, str(default)) or default)
    except ValueError:
        value = default
    if minimum is not None and value < minimum:
        return minimum
    return value


def _bool_env(key: str, default: bool = False) -> bool:
    raw = _env(key, "true" if default else "false").lower()
    return raw in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class DbConfig:
    host: str
    port: int
    user: str
    password: str
    database: str
    driver: str = "mysql"
    path: str = ""
    sslmode: str = ""


def _db(prefix: str, *, default_driver: str = "sqlite") -> DbConfig:
    driver = (
        _env(f"{prefix}_DRIVER", default_driver) or default_driver
    ).lower()
    default_port = "5432" if driver == "postgresql" else "3306"
    path = _env(f"{prefix}_PATH")
    if path and not Path(path).is_absolute():
        # 相对路径按 backend/ 解析，不依赖脚本的当前工作目录
        path = str((BACKEND_DIR / path).resolve())
    elif prefix == "GUANXIANG_SYS" and driver == "sqlite" and not path:
        path = str(BACKEND_DIR / "dev" / "guanxiang_sys.sqlite")
    port_raw = _env(f"{prefix}_PORT", default_port) or default_port
    return DbConfig(
        host=_env(f"{prefix}_HOST", "127.0.0.1"),
        port=int(port_raw),
        user=_env(f"{prefix}_USER"),
        password=_env(f"{prefix}_PASSWORD"),
        database=_env(f"{prefix}_DB"),
        driver=driver,
        path=path,
        sslmode=_env(
            f"{prefix}_SSLMODE", "prefer" if driver == "postgresql" else ""
        ),
    )


# 系统库（本系统自建，读写）：默认 SQLite，可选 MySQL / PostgreSQL
GUANXIANG_SYS = _db("GUANXIANG_SYS", default_driver="sqlite")

# 业务库（问数只读 / 上传按授权写；运维脚本使用）
SALES = _db("SALES", default_driver="mysql")

# ---- 登录会话（JWT HS256；登录方式为用户名 + 密码，见 /api/auth/login）----
SESSION_SECRET = _env("SESSION_SECRET")        # 签名密钥；留空=开发/测试降级到 X-User-Id 头
SESSION_TTL_SECONDS = int(_env("SESSION_TTL_SECONDS", "7200") or "7200")

# ---- 运行环境（决定生产专属安全开关）----
APP_ENV = _env("APP_ENV", "development").lower()
IS_PRODUCTION = APP_ENV == "production"

# ---- Web 问数端（复用管理员账号 + HttpOnly Cookie 会话）----
WEB_BASE_URL = _env("WEB_BASE_URL", "http://127.0.0.1:5175").rstrip("/")
WEB_SESSION_TTL_SECONDS = int(_env("WEB_SESSION_TTL_SECONDS", "43200") or "43200")
# Per-user new-analysis quota (anti-abuse). Raise only for controlled local batches.
WEB_ASK_LIMIT = _int_env("WEB_ASK_LIMIT", 5, minimum=1)
WEB_ASK_WINDOW_SECONDS = _int_env("WEB_ASK_WINDOW_SECONDS", 600, minimum=1)
COOKIE_SECURE = _env("COOKIE_SECURE", "false").lower() in {"1", "true", "yes", "on"}

# ---- 行级权限：业务范围表/列映射 ----
# 默认使用通用名；接入既有业务表时在 .env 覆盖这些值，产品代码不硬编码表名。
PERMISSION_SCOPE_TABLE = _env("PERMISSION_SCOPE_TABLE", "dim_scope_month")
PERMISSION_SCOPE_COLUMN = _env("PERMISSION_SCOPE_COLUMN", "entity_name")
PERMISSION_SCOPE_RESOLVE_COLUMN = _env(
    "PERMISSION_SCOPE_RESOLVE_COLUMN", PERMISSION_SCOPE_COLUMN
)
PERMISSION_ORG_NODE_COLUMN = _env("PERMISSION_ORG_NODE_COLUMN", "org_node_id")
PERMISSION_OWNER_NAME_COLUMN = _env("PERMISSION_OWNER_NAME_COLUMN", "owner_name")
PERMISSION_OWNER_PHONE_COLUMN = _env("PERMISSION_OWNER_PHONE_COLUMN", "owner_phone")
PERMISSION_CATEGORY_COLUMN = _env("PERMISSION_CATEGORY_COLUMN", "category")

# ---- 开源版商业信息（页脚广告 / 版权）----
SPONSOR_ENABLED = _bool_env("SPONSOR_ENABLED", True)
SPONSOR_ADS_URL = _env("SPONSOR_ADS_URL", "http://www.wakeon.cn/ads.json")
SPONSOR_CACHE_SECONDS = _int_env("SPONSOR_CACHE_SECONDS", 600, minimum=30)
SPONSOR_TIMEOUT_SECONDS = _int_env("SPONSOR_TIMEOUT_SECONDS", 3, minimum=1)
COMMERCIAL_URL = _env("COMMERCIAL_URL", "http://www.wakeon.cn/")
COPYRIGHT_HOLDER = _env("COPYRIGHT_HOLDER", "观象问数")
REPO_URL = _env("REPO_URL", "https://github.com/wakeoncn/guanxiang")


# ---- 业务记忆（提问/纠正 → 用户业务层 → 全局业务层）----
# 记忆只进入提示词上下文，不参与权限、白名单、SQL 防线。
MEMORY_ENABLED = _bool_env("MEMORY_ENABLED", True)
MEMORY_SCHEDULER_ENABLED = _bool_env("MEMORY_SCHEDULER_ENABLED", True)
MEMORY_INTERVAL_SECONDS = _int_env("MEMORY_INTERVAL_SECONDS", 600, minimum=30)
MEMORY_STARTUP_DELAY_SECONDS = _int_env("MEMORY_STARTUP_DELAY_SECONDS", 60, minimum=0)
MEMORY_LEASE_SECONDS = _int_env("MEMORY_LEASE_SECONDS", 900, minimum=120)

MEMORY_PROMOTE_MIN_USERS = _int_env("MEMORY_PROMOTE_MIN_USERS", 3, minimum=1)
MEMORY_PROMOTE_MIN_EXPLICIT_USERS = _int_env(
    "MEMORY_PROMOTE_MIN_EXPLICIT_USERS", 0, minimum=0
)
MEMORY_ALLOW_ACTIVE_REPLACE = _bool_env("MEMORY_ALLOW_ACTIVE_REPLACE", False)
try:
    MEMORY_PROMOTE_MIN_CONFIDENCE = float(
        _env("MEMORY_PROMOTE_MIN_CONFIDENCE", "0.7") or "0.7"
    )
except ValueError:
    MEMORY_PROMOTE_MIN_CONFIDENCE = 0.7
MEMORY_PROMOTE_MIN_CONFIDENCE = min(max(MEMORY_PROMOTE_MIN_CONFIDENCE, 0.0), 1.0)

MEMORY_MAX_USER_ENTRIES = _int_env("MEMORY_MAX_USER_ENTRIES", 50, minimum=1)
MEMORY_MAX_GLOBAL_ENTRIES = _int_env("MEMORY_MAX_GLOBAL_ENTRIES", 100, minimum=1)
MEMORY_MAX_ENTRY_CHARS = _int_env("MEMORY_MAX_ENTRY_CHARS", 500, minimum=80)
MEMORY_MAX_USER_CONTENT_CHARS = _int_env(
    "MEMORY_MAX_USER_CONTENT_CHARS", 2000, minimum=80
)
MEMORY_INJECT_MAX_CHARS = _int_env("MEMORY_INJECT_MAX_CHARS", 3000, minimum=200)
MEMORY_INJECT_MAX_LAYOUT_CHARS = _int_env(
    "MEMORY_INJECT_MAX_LAYOUT_CHARS", 1200, minimum=100
)

MEMORY_DISTILL_BATCH = _int_env("MEMORY_DISTILL_BATCH", 40, minimum=1)
MEMORY_MAX_USERS_PER_RUN = _int_env("MEMORY_MAX_USERS_PER_RUN", 20, minimum=1)
MEMORY_MAX_CALLS_PER_RUN = _int_env("MEMORY_MAX_CALLS_PER_RUN", 8, minimum=1)
MEMORY_CONSOLIDATE_BATCH = _int_env("MEMORY_CONSOLIDATE_BATCH", 80, minimum=1)
MEMORY_MAX_ATTEMPTS = _int_env("MEMORY_MAX_ATTEMPTS", 3, minimum=1)
MEMORY_OBSERVATION_RETENTION_DAYS = _int_env(
    "MEMORY_OBSERVATION_RETENTION_DAYS", 180, minimum=1
)
MEMORY_CACHE_TTL_SECONDS = _int_env("MEMORY_CACHE_TTL_SECONDS", 0, minimum=0)


def validate() -> None:
    """启动时校验系统库连接信息，缺失则快速失败。

    系统库支持三种后端：
    - `sqlite`（默认）：不需要密码，但必须有文件路径；生产也可用，
      并发/备份取舍由 preflight 提示；
    - `mysql` / `postgresql`：需要密码与库名。

    SALES 不再强制：业务库已改由「数据接入」注册表管理；默认 SQLite 的
    全新安装不应被无关变量卡住。
    """
    missing: list[str] = []
    driver = GUANXIANG_SYS.driver
    if driver == "sqlite":
        if not GUANXIANG_SYS.path:
            missing.append("GUANXIANG_SYS_PATH")
    elif driver == "mysql":
        if not GUANXIANG_SYS.password:
            missing.append("GUANXIANG_SYS_PASSWORD")
    elif driver == "postgresql":
        if not GUANXIANG_SYS.password:
            missing.append("GUANXIANG_SYS_PASSWORD")
        if not GUANXIANG_SYS.database:
            missing.append("GUANXIANG_SYS_DB")
        if not GUANXIANG_SYS.user:
            missing.append("GUANXIANG_SYS_USER")
    else:
        raise RuntimeError(
            f"不支持的系统库驱动：{driver}（可选 sqlite / mysql / postgresql）"
        )
    if missing:
        raise RuntimeError(
            "缺少必要环境变量：" + ", ".join(missing)
            + "。请先 cp .env.example .env 并填写。"
        )
