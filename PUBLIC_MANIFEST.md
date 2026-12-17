# 公开仓库清单

本仓库是「观象问数」的开源主仓库。商业库与商业资料不进入本仓库。

## 允许公开

| 目录 / 文件 | 说明 |
|---|---|
| `admin/`、`backend/`、`web/`、`skills/` | 共享产品代码 |
| `docs/` | 公开文档（6 语言） |
| `scripts/` | 开发与校验脚本 |
| `README*.md`、`CONTRIBUTING.md`、`SECURITY.md`、`NOTICE`、`LICENSE` | 项目说明与许可证 |

## 禁止出现

- 商业库名 `guanxiangwenshu`、商业私有库链接。
- `landing/`、`seo/`、`docs-site/`、`docs/private/`：商业品牌站、SEO 策略、文档站源码。
- 客户名称、内网 IP、内网域名、本机绝对路径。
- `.env`、密钥、口令、私钥、演示数据库压缩包。
- 任何未公开的客户数据或实施资料。

## 发布前检查

```bash
./scripts/check-public.sh
```

检查通过后再推送 `origin main` 与 `gitee main`。
