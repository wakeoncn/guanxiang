# Interfaz de información comercial (sponsor)

> [中文](sponsor-api.md) · [English](sponsor-api.en.md) · [日本語](sponsor-api.ja.md) · [Español](sponsor-api.es.md) · [Français](sponsor-api.fr.md) · [Deutsch](sponsor-api.de.md)

El pie de página de la edición de código abierto obtiene la publicidad y la información de
copyright de la edición comercial mediante un proxy del backend; el navegador no accede
directamente al dominio externo.

## Interfaz del lado open source

```
GET /api/public/sponsor
```

Pública, sin autenticación; la respuesta incluye `Cache-Control: public, max-age=300`.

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

- `source=remote`: proviene de `SPONSOR_ADS_URL`.
- `source=fallback`: se usa el respaldo integrado cuando el remoto agota el tiempo de
  espera, devuelve JSON no válido o no contiene anuncios válidos.
- `enabled=false`: con `SPONSOR_ENABLED=false`, el frontend no muestra la tarjeta de
  publicidad (la línea de copyright se sigue mostrando).
- El backend solo reenvía los campos de la lista permitida `id/eyebrow/title/body/cta/url`;
  `url` solo admite http/https; el texto se limpia de HTML; máximo 3 anuncios.

## `ads.json` en el lado de wakeon.cn

Coloque `ads.json` en el directorio raíz del sitio estático (nginx lo sirve por defecto como
`application/json`):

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

Para actualizar los anuncios basta con reemplazar el archivo; el lado open source los
almacena en caché 600 segundos por defecto, ajustable con `SPONSOR_CACHE_SECONDS`. Si el
sitio es HTTP, el backend los obtiene del lado servidor, de modo que no se genera contenido
mixto en páginas HTTPS.

## Configuración

```ini
SPONSOR_ENABLED=true
SPONSOR_ADS_URL=https://www.wakeon.cn/ads.json
SPONSOR_CACHE_SECONDS=600
SPONSOR_TIMEOUT_SECONDS=3
COMMERCIAL_URL=https://www.wakeon.cn/
COPYRIGHT_HOLDER=观象问数
REPO_URL=https://github.com/wakeoncn/guanxiang
```

## Seguridad

- No se envía al remoto ningún dato de usuario, cookie, IP ni contenido de consulta.
- URL de origen fija; no se siguen redirecciones arbitrarias ni se aceptan esquemas
  distintos de http/https.
- Límite de tamaño de 64 KB y tiempo de espera de 3 segundos; los fallos solo se registran
  por tipo y no afectan a la página.
- El frontend usa renderizado de texto de React, sin insertar HTML; los enlaces externos
  llevan `rel="noopener noreferrer"`.
