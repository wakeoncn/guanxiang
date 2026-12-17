# 商业信息接口（sponsor）

> [中文](sponsor-api.md) · [English](sponsor-api.en.md) · [日本語](sponsor-api.ja.md) · [Español](sponsor-api.es.md) · [Français](sponsor-api.fr.md) · [Deutsch](sponsor-api.de.md)

开源版页脚通过后端代理获取商业版广告与版权信息，浏览器不直接访问外部域名。

## 开源端接口

```
GET /api/public/sponsor
```

公开、无鉴权；响应带 `Cache-Control: public, max-age=300`。

```json
{
  "enabled": true,
  "source": "remote",
  "ads": [
    {
      "id": "guanxiang-commercial",
      "eyebrow": "商业版",
      "title": "需要开箱即用的 8 大经营数据域？",
      "body": "私有化部署、数据接入、语义建模、权限配置与持续支持，按需交付。",
      "cta": "访问 wakeon.cn",
      "url": "https://www.wakeon.cn/"
    }
  ],
  "commercial_url": "https://www.wakeon.cn/",
  "copyright": {
    "holder": "观象问数",
    "year": 2026,
    "license": "AGPL-3.0",
    "repo": "https://github.com/wakeoncn/guanxiang"
  }
}
```

- `source=remote`：来自 `SPONSOR_ADS_URL`。
- `source=fallback`：远端超时/坏 JSON/无合法广告时使用内置兜底。
- `enabled=false`：`SPONSOR_ENABLED=false`，前端不显示广告卡（版权行仍显示）。
- 后端只透传 `id/eyebrow/title/body/cta/url` 白名单字段；`url` 只允许
  http/https；文本去 HTML；最多 3 条。

## wakeon.cn 侧 `ads.json`

在静态站根目录放 `ads.json`（nginx 默认以 `application/json` 提供）：

```json
{
  "version": 1,
  "updated": "2026-12-16",
  "ads": [
    {
      "id": "guanxiang-commercial",
      "eyebrow": "商业版",
      "title": "需要开箱即用的 8 大经营数据域？",
      "body": "私有化部署、数据接入、语义建模、权限配置与持续支持，按需交付。",
      "cta": "访问 wakeon.cn",
      "url": "https://www.wakeon.cn/"
    }
  ]
}
```

更新广告只需替换该文件；开源端默认缓存 600 秒，可调 `SPONSOR_CACHE_SECONDS`。
站点是 HTTP 时由后端服务端拉取，不会在 HTTPS 页面产生混合内容。

## 配置

```ini
SPONSOR_ENABLED=true
SPONSOR_ADS_URL=https://www.wakeon.cn/ads.json
SPONSOR_CACHE_SECONDS=600
SPONSOR_TIMEOUT_SECONDS=3
COMMERCIAL_URL=https://www.wakeon.cn/
COPYRIGHT_HOLDER=观象问数
REPO_URL=https://github.com/wakeoncn/guanxiang
```

## 安全

- 不向远端发送任何用户数据、Cookie、IP 或查询内容。
- 固定上游 URL；不跟随任意跳转、不接受非 http/https scheme。
- 64KB 大小上限、3 秒超时；失败只记类型，不影响页面。
- 前端用 React 文本渲染，不插 HTML；外链带 `rel="noopener noreferrer"`。
