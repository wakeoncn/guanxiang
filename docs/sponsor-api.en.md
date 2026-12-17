# Commercial information API (sponsor)

> [中文](sponsor-api.md) · [English](sponsor-api.en.md) · [日本語](sponsor-api.ja.md) · [Español](sponsor-api.es.md) · [Français](sponsor-api.fr.md) · [Deutsch](sponsor-api.de.md)

The open-source footer obtains commercial edition ads and copyright information through
a backend proxy; the browser does not access external domains directly.

## Open-source endpoint

```
GET /api/public/sponsor
```

Public and unauthenticated; the response carries `Cache-Control: public, max-age=300`.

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

- `source=remote`: the ads come from `SPONSOR_ADS_URL`.
- `source=fallback`: the built-in fallback is used when the remote times out, returns bad
  JSON, or contains no valid ads.
- `enabled=false`: with `SPONSOR_ENABLED=false`, the frontend does not show the ad card
  (the copyright line still shows).
- The backend passes through only the allowlisted fields `id/eyebrow/title/body/cta/url`;
  `url` allows only http/https; text is stripped of HTML; at most 3 ads.

## `ads.json` on the wakeon.cn side

Place `ads.json` in the root directory of the static site (nginx serves it as
`application/json` by default):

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

To update ads, simply replace the file; the open-source side caches for 600 seconds by
default, adjustable via `SPONSOR_CACHE_SECONDS`. When the site uses HTTP, the backend
fetches it server-side, so no mixed content is produced on HTTPS pages.

## Configuration

```ini
SPONSOR_ENABLED=true
SPONSOR_ADS_URL=https://www.wakeon.cn/ads.json
SPONSOR_CACHE_SECONDS=600
SPONSOR_TIMEOUT_SECONDS=3
COMMERCIAL_URL=https://www.wakeon.cn/
COPYRIGHT_HOLDER=观象问数
REPO_URL=https://github.com/wakeoncn/guanxiang
```

## Security

- No user data, cookies, IP, or query content is sent to the remote.
- The upstream URL is fixed; no arbitrary redirects are followed and non-http/https
  schemes are rejected.
- 64KB size limit and 3-second timeout; failures log only the type and do not affect the
  page.
- The frontend renders text with React and does not inject HTML; external links carry
  `rel="noopener noreferrer"`.
