# 从零启动

> [中文](getting-started.md) · [English](getting-started.en.md) · [日本語](getting-started.ja.md) · [Español](getting-started.es.md) · [Français](getting-started.fr.md) · [Deutsch](getting-started.de.md)

本文覆盖「空服务器 → 能登录管理端 → 能问数」的最短路径。生产部署与安全加固见
[deployment.md](deployment.md) 与 [configuration.md](configuration.md)。

## 1. 前置条件

- Python 3.11+
- Node.js 20+（Vite 7 要求）
- 可选：MySQL / PostgreSQL 系统库；MySQL / PostgreSQL / Oracle / SQL Server /
  SQLite 业务查询源

## 2. 后端

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

在 `backend/.env` 至少设置：

```ini
SESSION_SECRET=<64 位十六进制随机串>
GUANXIANG_SECRET_KEY=<64 位十六进制随机串>
```

生成：

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

初始化系统库（默认 SQLite，从空结构开始）：

```bash
python scripts/init_system_db.py --driver sqlite --source none
```

建第一个管理员（`--full-access` 同时创建并绑定业务身份，便于登录问数端）：

```bash
ADMIN_PW='<强口令>' python scripts/create_admin.py \
  --username admin --password-env ADMIN_PW --full-access
```

启动：

```bash
python -m uvicorn app.main:app --host 127.0.0.1 --port 8001
```

健康检查：

```bash
curl http://127.0.0.1:8001/healthz
# {"status":"ok"}
```

## 3. 管理端与问数端

```bash
# 另开命令行窗口
cd admin && npm install && npm run dev
# http://127.0.0.1:5174

# 再开一个命令行窗口
cd web && npm install && npm run dev
# http://127.0.0.1:5175
```

管理端用 `admin` + 口令登录。问数端用同一账号登录（`--full-access` 已绑定业务
身份）。需要独立的问数用户：

```bash
cd backend
U_PW='<问数用户口令>' python scripts/create_admin.py \
  --username analyst --password-env U_PW --role web_user --full-access
```

`web_user` 只能登录问数端，不能进入管理控制台。

## 4. 接入第一份数据

1. 管理端 →「数据接入」→ 新建数据源。
   - MySQL/PostgreSQL/Oracle/SQL Server：填写只读账号；密码可填环境变量名
     `secret_ref`，或直接保存为加密密文（需要 `GUANXIANG_SECRET_KEY`）。
   - SQLite：填写本地只读文件绝对路径（驱动以 `mode=ro` 打开）。
2. 测试连接 → 绑定数据域。
3. 「数据域与语义层」维护表/列元数据与指标口径。
4. 「权限规则」给用户配置组织节点/本人/全量范围（可选，按需）。
5. Web 端选择数据域 → 提问。

## 5. 配置大模型

管理端 →「安全与审计 → 大模型」→ 新建：

- 提供方：OpenAI 兼容 / Anthropic Messages
- Base URL、模型名
- 密钥环境变量名（默认 `LLM_<编码>_API_KEY`），在 `backend/.env` 填值
- 保存后点「测试连接」，再「启用」

未启用大模型时，上传识别、语义提取与 Web 分析不可用，但管理端与只读查询仍可工作。

## 6. 常见问题

- **Web 登录提示未开通问数权限**：账号没有绑定业务用户。用
  `create_admin.py --role web_user --full-access`，或在管理端账号上填写与
  `sys_user.phone` 一致的手机号。
- **查询返回 503**：还没有登记查询源，或查询源停用/密码环境变量缺失。去
  「数据接入」检查。
- **报告没有图表**：确认 `backend/app/web_agent/assets/` 下的 Chart.js 资源存在。
- **端口冲突**：后端 8001、管理端 5174、问数端 5175；可在 `.env` 与
  `vite.config.ts` 中调整。

下一步：[配置教程](configuration.md) · [8 大数据域演示](demo-showcase.md)。
