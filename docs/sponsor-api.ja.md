# 商用情報 API（sponsor）

> [中文](sponsor-api.md) · [English](sponsor-api.en.md) · [日本語](sponsor-api.ja.md) · [Español](sponsor-api.es.md) · [Français](sponsor-api.fr.md) · [Deutsch](sponsor-api.de.md)

オープンソース版のフッターは、バックエンドプロキシ経由で商用版の広告と著作権情報を取得します。ブラウザが外部ドメインに直接アクセスすることはありません。

## オープンソース側の API

```
GET /api/public/sponsor
```

公開、認証なし。レスポンスには `Cache-Control: public, max-age=300` が付きます。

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

- `source=remote`：`SPONSOR_ADS_URL` から取得。
- `source=fallback`：リモートのタイムアウト／不正な JSON／有効な広告なしの場合に組み込みのフォールバックを使用。
- `enabled=false`：`SPONSOR_ENABLED=false` の場合、フロントエンドは広告カードを表示しません（著作権行は表示されます）。
- バックエンドは `id/eyebrow/title/body/cta/url` の許可リストフィールドのみを透過し、`url` は
  http/https のみ許可します。テキストから HTML を除去し、最大3件です。

## wakeon.cn 側の `ads.json`

静的サイトのルートディレクトリに `ads.json` を置きます（nginx はデフォルトで `application/json` として配信します）：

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

広告の更新はこのファイルを置き換えるだけです。オープンソース側のデフォルトキャッシュは600秒で、`SPONSOR_CACHE_SECONDS` で調整できます。
サイトが HTTP の場合もバックエンドサーバー側で取得するため、HTTPS ページで混合コンテンツは発生しません。

## 設定

```ini
SPONSOR_ENABLED=true
SPONSOR_ADS_URL=https://www.wakeon.cn/ads.json
SPONSOR_CACHE_SECONDS=600
SPONSOR_TIMEOUT_SECONDS=3
COMMERCIAL_URL=https://www.wakeon.cn/
COPYRIGHT_HOLDER=观象问数
REPO_URL=https://github.com/wakeoncn/guanxiang
```

## セキュリティ

- リモートにユーザーデータ、Cookie、IP、クエリ内容を一切送信しません。
- 上流 URL は固定し、任意のリダイレクトを追跡せず、http/https 以外の scheme を受け付けません。
- サイズ上限 64KB、タイムアウト3秒。失敗時は種別のみを記録し、ページには影響しません。
- フロントエンドは React のテキストレンダリングを使用し、HTML を挿入しません。外部リンクには `rel="noopener noreferrer"` を付けます。
