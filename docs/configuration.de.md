# Konfigurationsleitfaden

> [中文](configuration.md) · [English](configuration.en.md) · [日本語](configuration.ja.md) · [Español](configuration.es.md) · [Français](configuration.fr.md) · [Deutsch](configuration.de.md)

Dieses Dokument erläutert die Reihenfolge „Systemdatenbank → Datenquellen → LLM → Konten →
Berechtigungen → Werbung → Produktion“.
Alle Schlüssel werden ausschließlich über Umgebungsvariablen oder verschlüsselt in der
Administrationskonsole gespeichert und niemals in Quellcode, Logs oder API-Antworten
geschrieben.

## 1. Systemdatenbank

Die Systemdatenbank `guanxiang_sys` speichert Metadaten, Berechtigungen, Sitzungen, Audit,
Geschäftsgedächtnis und Web-Aufgaben.

| Treiber | Beschreibung |
|---|---|
| `sqlite` (Standard) | Einzelne Datei; geeignet für lokale/kleine Umgebungen. In der Produktion in ein persistentes Verzeichnis legen und regelmäßig sichern. |
| `mysql` | Vollständige Verbindungsinformationen erforderlich; Struktur mit `scripts/apply_base_schema.py` + `scripts/apply_migrations.py`. |
| `postgresql` | Host/Benutzer/Datenbank/Passwort erforderlich; Struktur mit `scripts/init_system_db.py --driver postgresql`. |

Initialisierung (leere SQLite-Datenbank):

```bash
cd backend
python scripts/init_system_db.py --driver sqlite --source none
```

Wichtige Einträge in `backend/.env`:

```ini
GUANXIANG_SYS_DRIVER=sqlite
GUANXIANG_SYS_PATH=            # 空=backend/dev/guanxiang_sys.sqlite
SESSION_SECRET=<随机串>
GUANXIANG_SECRET_KEY=<随机串>
```

## 2. Geschäftliche Datenquellen

Zur Laufzeit wird ausschließlich die unter „Datenanbindung“ registrierte Abfragequelle
verbunden; es gibt **keinen** Rückfall auf alte Verbindungsvariablen in `.env`.

Unterstützt:

| Treiber | Zweck | Hinweis |
|---|---|---|
| MySQL / MariaDB | Remote, schreibgeschützt | Schreibgeschütztes Konto empfohlen |
| PostgreSQL | Remote, schreibgeschützt | `sslmode` konfigurierbar |
| Oracle | Remote, schreibgeschützt | Thin-Modus |
| SQL Server | Remote, schreibgeschützt | pymssql |
| SQLite | Lokale schreibgeschützte Datei | `mode=ro`, Upload nicht unterstützt |

Vorgehen:

1. Administrationskonsole → „Datenanbindung“ → Neu.
2. Host/Port/Benutzer/Datenbankname ausfüllen; für das Passwort eine von zwei Optionen:
   - **Umgebungsvariablenreferenz**: `secret_ref` eintragen (z. B. `DS_SALES_PASSWORD`)
     und in `.env` eine Variable mit demselben Namen anlegen;
   - **Verschlüsselung in der Administrationskonsole**: Passwort direkt eingeben; der
     Server verschlüsselt es mit `GUANXIANG_SECRET_KEY` per AES-256-GCM und speichert es
     dann in der Datenbank.
3. Verbindung testen → Speichern → Datenbereich binden (kann als Plattform-Standardquelle
   festgelegt werden).
4. Jeder Datenbereich kann eine eigene Abfragequelle binden; nicht gebundene Bereiche
   greifen auf die Plattformquelle mit `is_default=1` zurück.

## 3. LLM

Administrationskonsole → „Sicherheit & Audit → LLM“:

- Es können mehrere registriert werden; global ist nur eines aktiviert.
- Anbieter: `openai` (OpenAI-kompatibel) oder `anthropic` (Messages).
- Schlüssel werden nur als Name einer Umgebungsvariablen gespeichert, standardmäßig
  `LLM_<CODE>_API_KEY`.
- Vor dem Aktivieren „Verbindung testen“; ist nichts aktiviert oder fehlt der Schlüssel,
  schlägt der Vorgang ausdrücklich fehl, ohne stillen Rückfall.

## 4. Konten und Anmeldung

### Administrationskonsole

`sys_admin_user` mit Benutzername + Passwort (PBKDF2-SHA256). Rollen:

| Rolle | Fähigkeiten |
|---|---|
| `system_admin` | Volle Rechte, einschließlich Administratorkonten und Audit-Export |
| `business_admin` | Datenbereiche/Semantikschicht/Genehmigung/Berechtigungen/Audit |
| `data_admin` | Datenanbindung/Upload/Ausführung von Metadatenvorschlägen |
| `web_user` | **Nur Anmeldung am Datenabfrageportal**, keine Backend-Berechtigungen |

Konto anlegen:

```bash
cd backend
ADMIN_PW='<强口令>' python scripts/create_admin.py \
  --username admin --password-env ADMIN_PW --full-access
```

### Web-Datenabfrageportal

Die Web-Anmeldung nutzt Administratorkonten, erfordert jedoch eine Verknüpfung mit einem
Geschäftsbenutzer:

- `sys_admin_user.user_id` verweist auf einen aktiven `sys_user`; oder
- `sys_admin_user.phone` stimmt mit der Mobilfunknummer genau eines aktiven `sys_user`
  überein.

Ausgestellt wird ein HttpOnly-Cookie mit `typ=web`, `aud=web`, das keine
Administratoridentität enthält und keine Verwaltungsschnittstellen aufrufen kann.
`web_user`-Konten können sich nicht an der Administrationskonsole anmelden.

## 5. Organisationsbaum und Zeilenberechtigung

### Organisationsbaum

`sys_org_node` ist ein Baum beliebiger Tiefe:

- `org_id`: fachlicher Primärschlüssel des Knotens
- `parent_id`: übergeordneter Knoten
- `level`: Tiefe (1..N)
- `node_type`: 1=Organisation 2=Stelle 3=Person
- `hierarchy_path`: materialisierter Pfad

Nach dem Hinzufügen/Verschieben von Knoten die Closure neu aufbauen:

```bash
cd backend
python scripts/rebuild_org_closure.py
```

`sys_org_closure` wird für die Expansion „Knoten + alle untergeordneten Knoten“ verwendet;
bei `include_descendants=0` wird nur der Knoten selbst abgeglichen.

### Identität

`sys_user_org_role`:

- `scope_type=all`: alle
- `scope_type=node` + `node_id`: Organisationsknoten (`include_descendants` steuert, ob
  untergeordnete Knoten einbezogen werden)
- `scope_type=self`: eigene Person (nach Name + Mobilfunknummer)

### Tabelle für den Zeilenbereich `dim_scope_month`

Liegt in der geschäftlichen Datenquelle und ordnet „Geschäftsobjekt × Jahr/Monat“
Organisation/Verantwortlichem/Kategorie zu:

```sql
CREATE TABLE dim_scope_month (
  entity_name   VARCHAR(200) NOT NULL,  -- 业务对象/客户名称
  owner_name    VARCHAR(100) NULL,      -- 负责人姓名
  owner_phone   VARCHAR(32)  NULL,      -- 负责人手机号
  category      VARCHAR(100) NULL,      -- 分类
  org_node_id   VARCHAR(64)  NULL,      -- 对应 sys_org_node.org_id
  year          SMALLINT NOT NULL,
  month         TINYINT NOT NULL
);
CREATE INDEX idx_scope_ym ON dim_scope_month (year, month, org_node_id);
```

Wenn die Spaltennamen der Geschäftstabellen abweichen, in `.env` überschreiben:

```ini
PERMISSION_SCOPE_TABLE=dim_scope_month
PERMISSION_SCOPE_COLUMN=entity_name
PERMISSION_SCOPE_RESOLVE_COLUMN=entity_name
PERMISSION_ORG_NODE_COLUMN=org_node_id
PERMISSION_OWNER_NAME_COLUMN=owner_name
PERMISSION_OWNER_PHONE_COLUMN=owner_phone
PERMISSION_CATEGORY_COLUMN=category
```

Wenn keine Zeilenberechtigung verwendet wird, die Identitätsdimension auf nicht
einschränkend setzen (`governed=0`) oder nur Datenbereichsberechtigungen konfigurieren.

## 6. Werbung und Urheberrecht

Die Werbung in der Fußzeile stammt standardmäßig von `https://www.wakeon.cn/ads.json`.
Das Backend ruft sie über `/api/public/sponsor` ab, validiert, cacht sie und greift bei
Bedarf auf einen Rückfall zurück; der Browser greift nicht direkt auf die externe Domain
zu, wodurch CORS-/CSP-/Mixed-Content-Probleme vermieden werden.

```ini
SPONSOR_ENABLED=true
SPONSOR_ADS_URL=https://www.wakeon.cn/ads.json
SPONSOR_CACHE_SECONDS=600
SPONSOR_TIMEOUT_SECONDS=3
COMMERCIAL_URL=https://www.wakeon.cn/
COPYRIGHT_HOLDER=观象问数
REPO_URL=https://github.com/wakeoncn/guanxiang
```

Werbung deaktivieren: `SPONSOR_ENABLED=false` (die Urheberrechtszeile wird weiterhin
angezeigt). Den Vertrag finden Sie in [sponsor-api.de.md](sponsor-api.de.md).

## 7. Produktionskonfiguration

```ini
APP_ENV=production
SESSION_SECRET=<强随机>
COOKIE_SECURE=true
WEB_BASE_URL=https://your.domain
CORS_ORIGINS=https://your.domain
```

Vor der Veröffentlichung:

```bash
cd backend
python scripts/preflight.py --production
```

Ein Exit-Code von 1 bedeutet blockierende Punkte; nicht in Produktion gehen. Empfehlungen
für die Produktion:

- TLS am Reverse-Proxy terminieren; `WEB_BASE_URL` mit https verwenden.
- Build-Artefakt der Administrationskonsole unter `/console/` einbinden, das des
  Datenabfrageportals unter `/data/`.
- Systemdatenbank regelmäßig sichern; `GUANXIANG_SECRET_KEY` separat sichern.
- Für Datenquellen schreibgeschützte Konten verwenden; für Upload-Schreibvorgänge ein
  separates Konto mit minimalen Rechten einsetzen.
