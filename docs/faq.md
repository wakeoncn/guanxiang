# FAQ

> [中文](faq.md) · [English](faq.en.md) · [日本語](faq.ja.md) · [Español](faq.es.md) · [Français](faq.fr.md) · [Deutsch](faq.de.md)

### 为什么开源仓库不带演示数据库？

8 大经营数据域演示库属于商业演示资产，不随开源版分发。仓库只保留截图与分析方法
说明（见 [demo-showcase.md](demo-showcase.md)）。开源版从空系统库启动，接入你
自己的数据库即可。

### Web 问数端为什么用管理员账号登录？

开源版不包含第三方 SSO，复用 `sys_admin_user` 用户名 + 口令体系。账号必须绑定
业务用户（`sys_admin_user.user_id` 或同手机号匹配 `sys_user`），否则只能登录管理端、
不能问数。`web_user` 角色只能登录问数端，不能进控制台。

### 如何创建问数用户？

```bash
cd backend
U_PW='<口令>' python scripts/create_admin.py \
  --username analyst --password-env U_PW --role web_user --full-access
```

`--full-access` 会同时创建/复用业务用户并绑定。更细的权限在管理端「权限规则」调整。

### 支持哪些数据库？

查询源：MySQL/MariaDB、PostgreSQL、Oracle、SQL Server、SQLite（只读文件）。
上传落库：MySQL/PostgreSQL/Oracle/SQL Server；SQLite 不支持上传。
系统库：SQLite（默认）、MySQL、PostgreSQL。

### 支持哪些大模型？

OpenAI 兼容端点与 Anthropic Messages。在管理端「安全与审计 → 大模型」登记；
密钥只存环境变量名。未启用时分析/识别不可用。

### 如何关闭页脚广告？

`.env` 设置 `SPONSOR_ENABLED=false` 并重启后端。版权行仍显示；广告内容契约见
[sponsor-api.md](sponsor-api.md)。

### 为什么页脚要显示 wakeon.cn？

开源版是商业版的获客入口：页脚广告与版权链接指向商业演示/实施服务。你可以关闭
广告，但请保留 AGPL 许可证与版权声明。

### 行级权限必须配置吗？

不是。可以只用数据域权限；行级权限（组织树/本人/分类）按需启用。需要时准备
`dim_scope_month` 表并在「权限规则」配置，详见
[configuration.md](configuration.md)。

### 如何参与贡献？

见 [CONTRIBUTING.md](../CONTRIBUTING.md)。安全问题请走私密渠道，见
[SECURITY.md](../SECURITY.md)。
