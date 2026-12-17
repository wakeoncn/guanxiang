# API d'informations commerciales (sponsor)

> [中文](sponsor-api.md) · [English](sponsor-api.en.md) · [日本語](sponsor-api.ja.md) · [Español](sponsor-api.es.md) · [Français](sponsor-api.fr.md) · [Deutsch](sponsor-api.de.md)

Le pied de page de l'édition open source récupère, via un proxy backend, la publicité et
les informations de copyright de l'édition commerciale ; le navigateur n'accède jamais
directement au domaine externe.

## API côté open source

```
GET /api/public/sponsor
```

Publique, sans authentification ; la réponse inclut `Cache-Control: public, max-age=300`.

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

- `source=remote` : provient de `SPONSOR_ADS_URL`.
- `source=fallback` : le repli intégré est utilisé en cas de délai dépassé / JSON invalide / absence de publicité
  valide.
- `enabled=false` : `SPONSOR_ENABLED=false`, le frontend n'affiche pas la carte publicitaire (la ligne de copyright
  reste affichée).
- Le backend ne transmet que les champs autorisés `id/eyebrow/title/body/cta/url` ; `url` n'accepte que
  http/https ; le texte est débarrassé du HTML ; 3 entrées maximum.

## `ads.json` côté wakeon.cn

Placez `ads.json` à la racine du site statique (nginx le sert par défaut en
`application/json`) :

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

Pour mettre à jour la publicité, il suffit de remplacer ce fichier ; l'édition open
source met en cache 600 secondes par défaut, réglable via `SPONSOR_CACHE_SECONDS`.
Lorsque le site est en HTTP, la récupération est effectuée par le backend, ce qui évite
tout contenu mixte sur une page HTTPS.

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

## Sécurité

- Aucune donnée utilisateur, cookie, IP ou contenu de requête n'est envoyé au distant.
- URL amont fixe ; pas de suivi de redirection arbitraire, aucun schéma autre que http/https accepté.
- Taille maximale de 64KB, délai maximal de 3 secondes ; en cas d'échec, seul le type est journalisé, sans impact
  sur la page.
- Le frontend affiche le texte via React, sans injecter de HTML ; les liens externes portent
  `rel="noopener noreferrer"`.
