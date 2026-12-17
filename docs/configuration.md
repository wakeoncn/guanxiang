# 配置教程

> [中文](configuration.md) · [English](configuration.en.md) · [日本語](configuration.ja.md) · [Español](configuration.es.md) · [Français](configuration.fr.md) · [Deutsch](configuration.de.md)

本文按「系统库 → 数据源 → 大模型 → 账号 → 权限 → 广告 → 生产」顺序说明。
所有密钥只经环境变量或管理端加密保存，不写入源码、日志或接口响应。

## 1. 系统库

系统库 `guanxiang_sys` 保存元数据、权限、会话、审计、业务记忆与 Web 任务。

| 驱动 | 说明 |
|---|---|
| `sqlite`（默认） | 单文件；适合本地/小规模。生产请放持久化目录并定期备份。 |
| `mysql` | 需要完整连接信息；结构用 `scripts/apply_base_schema.py` + `scripts/apply_migrations.py`。 |
| `postgresql` | 需要 host/user/db/password；结构用 `scripts/init_system_db.py --driver postgresql`。 |

初始化（SQLite 空库）：

```bash
cd backend
python scripts/init_system_db.py --driver sqlite --source none
```

`backend/.env` 关键项：

```ini
GUANXIANG_SYS_DRIVER=sqlite
GUANXIANG_SYS_PATH=            # 空=backend/dev/guanxiang_sys.sqlite
SESSION_SECRET=<随机串>
GUANXIANG_SECRET_KEY=<随机串>
```

## 2. 业务数据源

运行时只连「数据接入」登记的查询源，**不会**回退到 `.env` 里的旧连接变量。

支持：

| 驱动 | 用途 | 备注 |
|---|---|---|
| MySQL / MariaDB | 远端只读 | 推荐只读账号 |
| PostgreSQL | 远端只读 | `sslmode` 可配 |
| Oracle | 远端只读 | thin mode |
| SQL Server | 远端只读 | pymssql |
| SQLite | 本地只读文件 | `mode=ro`，不支持上传 |

操作：

1. 管理端 →「数据接入」→ 新建。
2. 填 host/port/user/库名；密码二选一：
   - **环境变量引用**：填 `secret_ref`（如 `DS_SALES_PASSWORD`），在 `.env`
     设置同名变量；
   - **管理端加密**：直接填密码，服务端用 `GUANXIANG_SECRET_KEY` 做
     AES-256-GCM 加密后入库。
3. 测试连接 → 保存 → 绑定数据域（可设为平台默认源）。
4. 每个域可绑定独立查询源；未绑定的域回落到 `is_default=1` 的平台源。

## 3. 大模型

管理端 →「安全与审计 → 大模型」：

- 可登记多个，全局只启用一个。
- 提供方：`openai`（OpenAI 兼容）或 `anthropic`（Messages）。
- 密钥只存环境变量名，默认 `LLM_<编码>_API_KEY`。
- 启用前先「测试连接」；未启用/密钥缺失会明确失败，不静默回退。

## 4. 账号与登录

### 管理端

`sys_admin_user` 用户名 + 口令（PBKDF2-SHA256）。角色：

| 角色 | 能力 |
|---|---|
| `system_admin` | 全权，含管理员账号与审计导出 |
| `business_admin` | 数据域/语义层/审批/权限/审计 |
| `data_admin` | 数据接入/上传/元数据提案执行 |
| `web_user` | **只能登录问数端**，无后台权限 |

建号：

```bash
cd backend
ADMIN_PW='<强口令>' python scripts/create_admin.py \
  --username admin --password-env ADMIN_PW --full-access
```

### Web 问数端

Web 登录复用管理员账号，但要求绑定业务用户：

- `sys_admin_user.user_id` 指向启用中的 `sys_user`；或
- `sys_admin_user.phone` 与唯一一个启用中的 `sys_user.phone` 相同。

签发的是 `typ=web`、`aud=web` 的 HttpOnly Cookie，不含管理员身份，不能调用
管理接口。`web_user` 账号不能登录管理端。

## 5. 组织树与行级权限

### 组织树

`sys_org_node` 是任意深度树：

- `org_id`：节点业务主键
- `parent_id`：父节点
- `level`：深度（1..N）
- `node_type`：1=组织 2=岗位 3=人员
- `hierarchy_path`：物化路径

新增/移动节点后重建闭包：

```bash
cd backend
python scripts/rebuild_org_closure.py
```

`sys_org_closure` 用于「节点 + 全部下级」展开；`include_descendants=0` 时只匹配
本节点。

### 身份

`sys_user_org_role`：

- `scope_type=all`：全量
- `scope_type=node` + `node_id`：组织节点（`include_descendants` 控制是否含下级）
- `scope_type=self`：本人（按姓名 + 手机号）

### 行级范围表 `dim_scope_month`

行业务数据源中，用于把「业务对象 × 年月」映射到组织/负责人/分类：

```sql
CREATE TABLE dim_scope_month (
  entity_name   VARCHAR(200) NOT NULL,  -- 业务对象/客户名称
  owner_name    VARCHAR(100) NULL,      -- 负责人姓名
  owner_phone   VARCHAR(32)  NULL,      -- 负责人手机号
  category      VARCHAR(100) NULL,      -- 分类
  org_node_id   VARCHAR(64)  NULL,      -- 对应 sys_org_node.org_id
  year          SMALLINT NOT NULL,
  month         TINYINT NOT NULL
);
CREATE INDEX idx_scope_ym ON dim_scope_month (year, month, org_node_id);
```

如果业务表列名不同，在 `.env` 覆盖：

```ini
PERMISSION_SCOPE_TABLE=dim_scope_month
PERMISSION_SCOPE_COLUMN=entity_name
PERMISSION_SCOPE_RESOLVE_COLUMN=entity_name
PERMISSION_ORG_NODE_COLUMN=org_node_id
PERMISSION_OWNER_NAME_COLUMN=owner_name
PERMISSION_OWNER_PHONE_COLUMN=owner_phone
PERMISSION_CATEGORY_COLUMN=category
```

不使用行级权限时，把身份维度设为不收紧（`governed=0`），或只配置数据域权限。

## 6. 广告与版权

页脚广告默认来自 `https://www.wakeon.cn/ads.json`。后端 `/api/public/sponsor`
拉取、校验、缓存并回退；浏览器不直接访问外部域名，避免 CORS/CSP/混合内容问题。

```ini
SPONSOR_ENABLED=true
SPONSOR_ADS_URL=https://www.wakeon.cn/ads.json
SPONSOR_CACHE_SECONDS=600
SPONSOR_TIMEOUT_SECONDS=3
COMMERCIAL_URL=https://www.wakeon.cn/
COPYRIGHT_HOLDER=观象问数
REPO_URL=https://github.com/wakeoncn/guanxiang
```

关闭广告：`SPONSOR_ENABLED=false`（版权行仍显示）。契约见
[sponsor-api.md](sponsor-api.md)。

## 7. 生产配置

```ini
APP_ENV=production
SESSION_SECRET=<强随机>
COOKIE_SECURE=true
WEB_BASE_URL=https://your.domain
CORS_ORIGINS=https://your.domain
```

发布前：

```bash
cd backend
python scripts/preflight.py --production
```

退出码 1 表示有阻断项，不要上线。生产建议：

- 反向代理终止 TLS；`WEB_BASE_URL` 用 https。
- 管理端构建产物挂 `/console/`，问数端挂 `/data/`。
- 系统库定期备份；`GUANXIANG_SECRET_KEY` 单独备份。
- 数据源使用只读账号；上传写库使用独立最小权限账号。
