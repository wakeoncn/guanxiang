# 观象问数 · GuanXiang Open

> [中文](README.md) · [English](README.en.md) · [日本語](README.ja.md) · [Español](README.es.md) · [Français](README.fr.md) · [Deutsch](README.de.md)

> 主仓库 / Repository: [GitHub](https://github.com/wakeoncn/guanxiang) · Gitee 镜像 / Mirror: [gitee.com/wakeon/guanxiang](https://gitee.com/wakeon/guanxiang) · 文档 / Docs: [www.wakeon.cn/docs](https://www.wakeon.cn/docs/)

**用一句话问数据，拿到可以直接转发的分析报告。**

观象问数（GuanXiang）是一个可私有化部署的企业 AI 问数平台：接入现有数据库，
用自然语言提问，自动生成 KPI、图表与可转发报告。所有查询只读、权限由服务端注入、
全过程可审计。

[English](README.en.md) · [快速开始](docs/getting-started.md) · [配置教程](docs/configuration.md) ·
[8 大数据域演示](docs/demo-showcase.md) · [商业版 / 在线演示](https://www.wakeon.cn/)

![Web 问数端首页](docs/assets/screens/web-home.webp)

## 核心能力

- **自然语言问数**：选择数据域后直接提问，平台生成只读 SQL、执行并汇总结论。
- **报告与图表**：分析结果自动生成图表与可转发报告；报告片段按允许清单清洗，
  在 `sandbox="allow-scripts"` iframe 中渲染，数字只从查询结果派生。
- **任意数据库接入**：MySQL/MariaDB、PostgreSQL、Oracle、SQL Server；SQLite
  支持只读演示/文件查询。数据源在管理端「数据接入」登记，密码不落库。
- **语义层与权限**：表/列白名单、SQL AST 校验、行级权限注入、全量审计四层防线；
  组织树支持任意深度，身份为「组织节点 / 本人 / 全量」，另可按分类授权。
- **管理控制台**：数据域、语义层、AI 提案审批、用户与组织、权限规则、API 密钥、
  大模型配置、业务记忆、审计日志。
- **只读分析技能**：`skills/db-analysis` 提供 AI 助手经 `dq.py` 调用分析接口的
  最小闭环（密钥不进对话、不进代码）。
- **商业版入口**：页脚提供 wakeon.cn 商业版与实施服务链接。

> 开源版**不包含**第三方 SSO，也**不包含** 8 大私有演示数据库。
> 8 大数据域的截图与文字说明见 [docs/demo-showcase.md](docs/demo-showcase.md)；
> 完整演示环境与实施服务见 [wakeon.cn](https://www.wakeon.cn/)。

## 架构

```text
┌──────────────────────────┐      ┌──────────────────────────┐
│ web/  React 问数端 5175   │      │ admin/ React 管理端 5174  │
└────────────┬─────────────┘      └────────────┬─────────────┘
             │ /api/web/*                       │ /api/admin/*
             └───────────────┬──────────────────┘
                             ▼
                ┌────────────────────────────┐
                │ backend/ FastAPI 8001      │
                │ 分析接口 / 管理接口 / Web   │
                │ 四层防线 + 审计 + 业务记忆  │
                └───────┬───────────┬────────┘
                        │           │
              ┌─────────▼───┐   ┌───▼──────────────┐
              │ 系统库       │   │ 业务查询源（只读）│
              │ SQLite/MySQL │   │ MySQL/PG/Oracle/ │
              │ /PostgreSQL  │   │ SQL Server/SQLite│
              └─────────────┘   └──────────────────┘
```

- **两套身份、两条入口**：管理端用 Bearer JWT；Web 问数端用 HttpOnly Cookie JWT
  （`typ=web`、`aud=web`）。两者互不授予。
- **Web 登录复用管理员账号**：账号必须绑定业务用户（`sys_admin_user.user_id`
  或同手机号匹配 `sys_user`）。`web_user` 角色只能登录问数端，不能进管理控制台。
- **权限只在服务端注入**：无身份 → `WHERE 1=0`；行级权限按组织节点/本人/全量
  与分类规则生成，调用方 SQL 永远不可信。
- **AI 产出即提案**：AI 元数据与上传识别结果在管理员审批前不生效。

## 快速开始

前置：Python 3.11+、Node.js 20+。

```bash
# 1. 后端
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# 生成并填入 SESSION_SECRET / GUANXIANG_SECRET_KEY：
python -c "import secrets; print(secrets.token_hex(32))"

# 2. 初始化系统库（默认 SQLite，从空结构开始）
python scripts/init_system_db.py --driver sqlite --source none

# 3. 建第一个管理员（--full-access 同时创建业务身份；口令不回显）
ADMIN_PW='<强口令>' python scripts/create_admin.py \
  --username admin --password-env ADMIN_PW --full-access

# 4. 启动后端
python -m uvicorn app.main:app --host 127.0.0.1 --port 8001
```

另开命令行窗口：

```bash
cd admin && npm install && npm run dev   # http://127.0.0.1:5174
cd web   && npm install && npm run dev   # http://127.0.0.1:5175
```

管理端用 `admin` + 上一步口令登录。Web 端用同一账号登录（已绑定业务身份）；
需要单独的问数用户时：

```bash
cd backend
U_PW='<问数用户口令>' python scripts/create_admin.py \
  --username analyst --password-env U_PW --role web_user --full-access
```

## 第一次配置

1. **数据接入**：管理端「数据接入」登记 MySQL/PostgreSQL/Oracle/SQL Server 或
   SQLite 只读文件；保存后测试连接，绑定数据域。密码可用环境变量 `secret_ref`，
   也可在管理端加密保存（需 `GUANXIANG_SECRET_KEY`）。
2. **语义层**：在「数据域与语义层」维护表/列元数据与指标口径；AI 提取结果先进
   「审批中心」，审批后生效。
3. **大模型**：管理端「安全与审计 → 大模型」登记 OpenAI 兼容或 Anthropic Messages
   端点；密钥只存环境变量名 `LLM_<CODE>_API_KEY`。
4. **权限**：在「权限规则」按组织节点/本人/全量配置用户范围；需要行级权限时
   准备 `dim_scope_month` 表（结构见 [配置教程](docs/configuration.md)）。
5. **问数**：Web 端选择数据域 → 提问 → 查看图表/报告 → 追问或转发。

详细说明：[配置教程](docs/configuration.md) · [从零启动](docs/getting-started.md)。

## 8 大数据域演示

截图来自商业演示环境，全部为模拟数据，仅用于展示分析方法；演示库不随开源版分发。

| # | 数据域 | 说明 |
|---|---|---|
| 01 | 电商效能 | GMV、订单、客单、平台结构、复购与品类/品牌集中度 |
| 02 | 供应链 | 采购、供应商集中度、库存/DSI、呆滞、缺货与履约 |
| 03 | 销售效能 | 组织/团队达成、客户分层、线索漏斗、拜访与成交 |
| 04 | 生产制造 | 产量、OEE、良率、停机、维护与物料成本 |
| 05 | 市场与品牌 | 费用 ROI、品牌份额、SOV、竞品价格与活动效率 |
| 06 | 工作效能 | 审批时长、流程卡点、任务按期、人力成本与流动 |
| 07 | 财务与回款 | 账龄、逾期、DSO、毛利归因、费用与现金流 |
| 08 | 渠道与门店 | 单店产出/坪效、开闭店、动销、促销与渠道冲突 |

**查看完整截图与逐域文字说明：[docs/demo-showcase.md](docs/demo-showcase.md)**。
需要完整 8 域演示库、私有化部署与实施支持，请访问 [wakeon.cn](https://www.wakeon.cn/)。

![管理端工作台](docs/assets/screens/admin-dashboard.webp)

## 安全模型（摘要）

- 查询源只读；SQL 必须通过 AST 校验与表/列白名单。
- 行级权限由服务端强制注入；无有效身份 → `WHERE 1=0`。
- 报告是不可信内容：允许清单清洗 + CSP nonce + 沙箱 iframe。
- 密钥不进前端、仓库、日志、导出文件或 API 响应；数据源密码可加密存储。
- 错误响应统一带中文 `detail`、`error_code`、`request_id`，便于追溯。
- 安全报告方式见 [SECURITY.md](SECURITY.md)。


## 开发与验证

```bash

# Build check
cd admin && npm run build
cd web   && npm run build

# 发布前配置体检（退出码 1 = 有阻断项）
cd backend && .venv/Scripts/python scripts/preflight.py --production
```

贡献指南：[CONTRIBUTING.md](CONTRIBUTING.md)。文档索引：[docs/README.md](docs/README.md)。

## 许可证

[GNU Affero General Public License v3.0](LICENSE)（AGPL-3.0）。
可自由使用、修改、私有化部署；将修改版作为网络服务对外提供时，需按许可证提供
对应源码。软件免费；安装部署、数据接入、语义建模、权限配置与持续支持等实施服务
按需提供（[wakeon.cn](https://www.wakeon.cn/)）。

Copyright (C) 2026 观象问数 (wakeon.cn)。
