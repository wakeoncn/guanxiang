# Kommerzielle Informationsschnittstelle (sponsor)

> [中文](sponsor-api.md) · [English](sponsor-api.en.md) · [日本語](sponsor-api.ja.md) · [Español](sponsor-api.es.md) · [Français](sponsor-api.fr.md) · [Deutsch](sponsor-api.de.md)

Die Fußzeile der Open-Source-Edition bezieht Werbe- und Urheberrechtsinformationen der
kommerziellen Edition über einen Backend-Proxy; der Browser greift nicht direkt auf
externe Domains zu.

## Schnittstelle der Open-Source-Seite

```
GET /api/public/sponsor
```

Öffentlich, ohne Authentifizierung; die Antwort enthält `Cache-Control: public, max-age=300`.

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

- `source=remote`: stammt aus `SPONSOR_ADS_URL`.
- `source=fallback`: Bei Timeout der Gegenstelle, ungültigem JSON oder fehlenden gültigen
  Anzeigen wird der eingebaute Rückfall verwendet.
- `enabled=false`: `SPONSOR_ENABLED=false`, das Frontend zeigt keine Werbekarte an (die
  Urheberrechtszeile bleibt sichtbar).
- Das Backend reicht nur die Positivlistenfelder `id/eyebrow/title/body/cta/url` durch;
  `url` erlaubt nur http/https; HTML wird aus Texten entfernt; maximal 3 Einträge.

## `ads.json` auf der wakeon.cn-Seite

Legen Sie `ads.json` im Stammverzeichnis der statischen Website ab (nginx liefert es
standardmäßig als `application/json` aus):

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

Zum Aktualisieren der Werbung muss nur diese Datei ersetzt werden; die Open-Source-Seite
cacht standardmäßig 600 Sekunden, anpassbar über `SPONSOR_CACHE_SECONDS`.
Wenn die Website HTTP verwendet, wird sie vom Backend serverseitig abgerufen, sodass auf
HTTPS-Seiten keine Mixed-Content-Probleme entstehen.

## Konfiguration

```ini
SPONSOR_ENABLED=true
SPONSOR_ADS_URL=https://www.wakeon.cn/ads.json
SPONSOR_CACHE_SECONDS=600
SPONSOR_TIMEOUT_SECONDS=3
COMMERCIAL_URL=https://www.wakeon.cn/
COPYRIGHT_HOLDER=观象问数
REPO_URL=https://github.com/wakeoncn/guanxiang
```

## Sicherheit

- Es werden keine Benutzerdaten, Cookies, IP-Adressen oder Abfrageinhalte an die
  Gegenstelle gesendet.
- Die Upstream-URL ist fixiert; es werden keine beliebigen Weiterleitungen verfolgt und
  keine anderen Schemata als http/https akzeptiert.
- Obergrenze 64KB, Timeout 3 Sekunden; bei Fehlern wird nur der Typ protokolliert, die
  Seite ist nicht betroffen.
- Das Frontend rendert mit React als Text und fügt kein HTML ein; externe Links tragen
  `rel="noopener noreferrer"`.
