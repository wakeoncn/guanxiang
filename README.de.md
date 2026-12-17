# GuanXiang · GuanXiang Open

> [中文](README.md) · [English](README.en.md) · [日本語](README.ja.md) · [Español](README.es.md) · [Français](README.fr.md) · [Deutsch](README.de.md)

> 主仓库 / Repository: [GitHub](https://github.com/wakeoncn/guanxiang) · Gitee 镜像 / Mirror: [gitee.com/wakeon/guanxiang](https://gitee.com/wakeon/guanxiang) · 文档 / Docs: [www.wakeon.cn/docs](https://www.wakeon.cn/docs/)

**Stellen Sie Ihre Daten in einem Satz und erhalten Sie einen direkt weiterleitbaren Analysebericht.**

GuanXiang ist eine selbst hostbare Enterprise-KI-Plattform für Datenabfragen: Sie binden Ihre
bestehenden Datenbanken an, stellen Fragen in natürlicher Sprache und erhalten automatisch
KPI, Diagramme und weiterleitbare Berichte. Alle Abfragen sind schreibgeschützt, die
Berechtigungen werden serverseitig injiziert, und der gesamte Prozess ist auditierbar.

[中文](README.md) · [English](README.en.md) · [Schnellstart](docs/getting-started.de.md) ·
[Konfiguration](docs/configuration.de.md) · [Demo der 8 Datenbereiche](docs/demo-showcase.de.md) ·
[Kommerzielle Edition / Live-Demo](https://www.wakeon.cn/)

![Startseite des Web-Datenabfrageportals](docs/assets/screens/web-home.webp)

## Kernfunktionen

- **Datenabfrage in natürlicher Sprache**: Datenbereich auswählen und direkt fragen; die
  Plattform erzeugt schreibgeschütztes SQL, führt es aus und fasst die Ergebnisse zusammen.
- **Berichte und Diagramme**: Analyseergebnisse erzeugen automatisch Diagramme und
  weiterleitbare Berichte; Berichtsfragmente werden anhand einer Positivliste bereinigt
  und in einem `sandbox="allow-scripts"` iframe gerendert; Zahlen stammen ausschließlich
  aus den Abfrageergebnissen.
- **Anbindung beliebiger Datenbanken**: MySQL/MariaDB, PostgreSQL, Oracle, SQL Server;
  SQLite unterstützt schreibgeschützte Demo-/Dateiabfragen. Datenquellen werden in der
  Administrationskonsole unter „Datenanbindung“ registriert; Passwörter werden nicht in
  der Datenbank gespeichert.
- **Semantikschicht und Berechtigungen**: Tabellen-/Spalten-Positivliste, SQL-AST-Prüfung,
  Injektion von Zeilenberechtigungen und vollständiges Audit als vier Verteidigungslinien;
  der Organisationsbaum unterstützt beliebige Tiefe, Identitäten sind
  „Organisationsknoten / eigene Person / alle“, zusätzlich ist eine Autorisierung nach
  Kategorie möglich.
- **Administrationskonsole**: Datenbereiche, Semantikschicht, Genehmigung von
  KI-Vorschlägen, Benutzer und Organisation, Berechtigungsregeln, API Keys,
  LLM-Konfiguration, Geschäftsgedächtnis und Audit-Logs.
- **Schreibgeschützte Analysefähigkeit**: `skills/db-analysis` bietet einen minimalen
  geschlossenen Kreislauf, in dem ein KI-Assistent die Analyseschnittstelle über `dq.py`
  aufruft (Schlüssel gelangen weder in den Chat noch in den Code).
- **Einstieg in die kommerzielle Edition**: Die Fußzeile enthält Links zur kommerziellen
  Edition und zu Implementierungsleistungen auf wakeon.cn.

> Die Open-Source-Edition enthält **kein** Drittanbieter-SSO und **keine** der 8 privaten
> Demo-Datenbanken. Screenshots und Beschreibungen der 8 Datenbereiche finden Sie unter
> [docs/demo-showcase.de.md](docs/demo-showcase.de.md); die vollständige Demo-Umgebung
> und Implementierungsleistungen unter [wakeon.cn](https://www.wakeon.cn/).

## Architektur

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

- **Zwei Identitätssysteme, zwei Einstiegspunkte**: Die Administrationskonsole verwendet
  Bearer JWT; das Web-Datenabfrageportal verwendet HttpOnly-Cookie-JWT (`typ=web`,
  `aud=web`). Beide gewähren einander keine Rechte.
- **Web-Anmeldung nutzt Administratorkonten**: Das Konto muss mit einem Geschäftsbenutzer
  verknüpft sein (`sys_admin_user.user_id` oder Übereinstimmung der Mobilfunknummer mit
  `sys_user`). Die Rolle `web_user` darf sich nur am Datenabfrageportal anmelden und nicht
  auf die Administrationskonsole zugreifen.
- **Berechtigungen werden nur serverseitig injiziert**: Keine Identität → `WHERE 1=0`;
  Zeilenberechtigungen werden anhand von Organisationsknoten/eigener Person/alle und
  Kategorieregeln erzeugt; das SQL des Aufrufers ist niemals vertrauenswürdig.
- **KI-Ergebnisse sind Vorschläge**: KI-Metadaten und Ergebnisse der Upload-Erkennung
  werden erst nach der Genehmigung durch einen Administrator wirksam.

## Schnellstart

Voraussetzungen: Python 3.11+, Node.js 20+.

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

Öffnen Sie ein weiteres Terminalfenster:

```bash
cd admin && npm install && npm run dev   # http://127.0.0.1:5174
cd web   && npm install && npm run dev   # http://127.0.0.1:5175
```

Melden Sie sich an der Administrationskonsole mit `admin` und dem Passwort aus dem
vorherigen Schritt an. Am Web-Portal melden Sie sich mit demselben Konto an (die
Geschäftsidentität ist bereits gebunden); für einen separaten Datenabfragebenutzer:

```bash
cd backend
U_PW='<问数用户口令>' python scripts/create_admin.py \
  --username analyst --password-env U_PW --role web_user --full-access
```

## Erste Konfiguration

1. **Datenanbindung**: Registrieren Sie in der Administrationskonsole unter
   „Datenanbindung“ MySQL/PostgreSQL/Oracle/SQL Server oder eine schreibgeschützte
   SQLite-Datei; testen Sie nach dem Speichern die Verbindung und binden Sie einen
   Datenbereich. Das Passwort kann als Umgebungsvariable `secret_ref` oder verschlüsselt
   in der Administrationskonsole gespeichert werden (erfordert `GUANXIANG_SECRET_KEY`).
2. **Semantikschicht**: Pflegen Sie unter „Datenbereiche & Semantikschicht“ die
   Tabellen-/Spaltenmetadaten und Kennzahldefinitionen; KI-Extraktionsergebnisse landen
   zunächst im „Genehmigungszentrum“ und werden nach der Genehmigung wirksam.
3. **LLM**: Registrieren Sie in der Administrationskonsole unter „Sicherheit & Audit → LLM“
   einen OpenAI-kompatiblen Endpunkt oder Anthropic Messages; Schlüssel werden nur als
   Umgebungsvariablenname `LLM_<CODE>_API_KEY` gespeichert.
4. **Berechtigungen**: Konfigurieren Sie unter „Berechtigungsregeln“ den Benutzerbereich
   nach Organisationsknoten/eigener Person/alle; für Zeilenberechtigungen bereiten Sie die
   Tabelle `dim_scope_month` vor (Struktur siehe [Konfiguration](docs/configuration.de.md)).
5. **Datenabfrage**: Wählen Sie im Web-Portal einen Datenbereich → stellen Sie eine Frage →
   prüfen Sie Diagramme/Bericht → stellen Sie Nachfragen oder leiten Sie den Bericht weiter.

Ausführliche Hinweise: [Konfiguration](docs/configuration.de.md) · [Start von null](docs/getting-started.de.md).

## Demo der 8 Datenbereiche

Die Screenshots stammen aus der kommerziellen Demo-Umgebung und zeigen ausschließlich
simulierte Daten; sie dienen nur der Darstellung von Analysemethoden. Die Demo-Datenbanken
werden nicht mit der Open-Source-Edition ausgeliefert.

| # | Datenbereich | Beschreibung |
|---|---|---|
| 01 | E-Commerce-Effizienz | GMV, Bestellungen, Bestellwert, Plattformstruktur, Wiederkauf sowie Kategorie-/Markenkonzentration |
| 02 | Lieferkette | Einkauf, Lieferantenkonzentration, Bestand/DSI, Ladenhüter, Fehlbestände und Erfüllung |
| 03 | Vertriebseffizienz | Zielerreichung von Organisation/Team, Kundensegmentierung, Lead-Trichter, Besuche und Abschlüsse |
| 04 | Produktion | Produktion, OEE, Ausbeute, Stillstände, Wartung und Materialkosten |
| 05 | Marketing und Marke | Kosten-ROI, Markenanteil, SOV, Wettbewerbspreise und Kampagneneffizienz |
| 06 | Arbeitseffizienz | Genehmigungsdauer, Prozessengpässe, Aufgabenpünktlichkeit, Personalkosten und Fluktuation |
| 07 | Finanzen und Forderungen | Fälligkeitsstruktur, Überfälligkeiten, DSO, Bruttomargenattribution, Kosten und Cashflow |
| 08 | Kanäle und Filialen | Umsatz pro Filiale/Flächenproduktivität, Eröffnungen/Schließungen, Abverkauf, Promotion und Kanalkonflikte |

**Vollständige Screenshots und Erläuterungen je Datenbereich:
[docs/demo-showcase.de.md](docs/demo-showcase.de.md)**.
Für die vollständige Demo-Datenbank mit 8 Datenbereichen, private Bereitstellung und
Implementierungsunterstützung besuchen Sie [wakeon.cn](https://www.wakeon.cn/).

![Dashboard der Administrationskonsole](docs/assets/screens/admin-dashboard.webp)

## Sicherheitsmodell (Zusammenfassung)

- Abfragequellen sind schreibgeschützt; SQL muss die AST-Prüfung und die
  Tabellen-/Spalten-Positivliste bestehen.
- Zeilenberechtigungen werden serverseitig erzwungen injiziert; ohne gültige Identität →
  `WHERE 1=0`.
- Berichte sind nicht vertrauenswürdige Inhalte: Bereinigung anhand einer Positivliste +
  CSP-Nonce + Sandbox-iframe.
- Schlüssel gelangen weder in das Frontend noch in Repository, Logs, Exportdateien oder
  API-Antworten; Datenquellenpasswörter können verschlüsselt gespeichert werden.
- Fehlerantworten enthalten einheitlich ein lokalisiertes `detail`, `error_code` und
  `request_id` zur Nachverfolgung.
- Hinweise zum Melden von Sicherheitsproblemen: [SECURITY.md](SECURITY.md).

## Entwicklung und Verifikation

```bash

# Build check
cd admin && npm run build
cd web   && npm run build

# 发布前配置体检（退出码 1 = 有阻断项）
cd backend && .venv/Scripts/python scripts/preflight.py --production
```

Beitragsrichtlinien: [CONTRIBUTING.md](CONTRIBUTING.md). Dokumentationsindex: [docs/README.md](docs/README.md).

## Lizenz

[GNU Affero General Public License v3.0](LICENSE) (AGPL-3.0).
Die Software darf frei verwendet, verändert und privat bereitgestellt werden; wenn eine
veränderte Version als Netzwerkdienst angeboten wird, muss der entsprechende Quellcode
gemäß Lizenz bereitgestellt werden. Die Software ist kostenlos; Implementierungsleistungen
wie Installation und Bereitstellung, Datenanbindung, semantische Modellierung,
Berechtigungskonfiguration und laufende Unterstützung werden nach Bedarf angeboten
([wakeon.cn](https://www.wakeon.cn/)).

Copyright (C) 2026 GuanXiang (wakeon.cn).
