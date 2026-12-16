# Architektur

> [中文](architecture.md) · [English](architecture.en.md) · [日本語](architecture.ja.md) · [Español](architecture.es.md) · [Français](architecture.fr.md) · [Deutsch](architecture.de.md)

## Komponenten

| Verzeichnis | Verantwortung |
|---|---|
| `backend/` | FastAPI: Analyseschnittstelle (für Skills), Verwaltungsschnittstelle, Web-Datenabfrageschnittstelle; Berechtigungsinjektion, Audit, Geschäftsgedächtnis |
| `admin/` | React-Administrationskonsole: Datenbereiche/Semantikschicht, Datenanbindung, Upload und Vorschlagsgenehmigung, Berechtigungen, Konten, Schlüssel, LLM, Gedächtnis, Audit |
| `web/` | React-Datenabfrageportal: Datenbereich auswählen, Fragen, Echtzeitfortschritt, Diagramme, Berichte, Schnellabfrage, Geschäftsgedächtnis |
| `skills/db-analysis/` | Schreibgeschützte Analysefähigkeit: `dq.py` ruft 4 eingefrorene Endpunkte auf |

## Anfragefluss

```text
浏览器 / AI 技能
   │
   ├─ 管理端 Bearer JWT ──► /api/admin/*
   ├─ Web Cookie JWT ─────► /api/web/*
   └─ X-Api-Key ──────────► /api/analysis/*
                              │
                    ┌─────────▼──────────┐
                    │ 身份与数据域权限    │
                    │ 表/列白名单        │
                    │ SQL AST 校验       │
                    │ 行级权限注入       │
                    │ 只读执行 + 审计    │
                    └─────────┬──────────┘
                              │
                    业务查询源（只读）
```

## Vier Verteidigungslinien

1. **Identität**: drei Einstiegspunkte für Administrationskonsole/Datenabfrageportal/Skill;
   ein Skill-API-Key ist nur an einen Geschäftsbenutzer gebunden und trägt niemals eine
   Administratoridentität.
2. **Positivliste**: SQL darf nur auf die im aktuellen Datenbereich registrierten Tabellen
   und Spalten zugreifen; nicht registrierte werden abgelehnt.
3. **SQL-Prüfung**: genau ein SELECT/WITH; Schreibvorgänge, Systemdatenbanken,
   datenbankübergreifende Referenzen und gefährliche Funktionen sind verboten; ein
   Parsing-Fehler führt zur Ablehnung.
4. **Berechtigungsinjektion**: Der Server hängt Zeilenbeschränkungen zwingend an das
   endgültige SQL an; keine Identität → `WHERE 1=0`; nur einschränken, nicht erweitern.

## Datenquellen-Routing

- Die Datenabfrage verbindet ausschließlich registrierte Zeilen aus `sys_datasource`.
- Ein Datenbereich kann eine eigene Abfragequelle binden; nicht gebundene Bereiche greifen
  auf die Plattformquelle mit `is_default=1` zurück.
- Die Auflösung ist in `app/datasource/routing.py` konzentriert; Datenbankname/Dialekt
  liegen in `contextvars`, parallele Anforderungen beeinflussen sich nicht gegenseitig.
- Treiber: MySQL/MariaDB, PostgreSQL, Oracle, SQL Server, SQLite (schreibgeschützte Datei).

## Identitätsmodell

- Administrationskonsole: `sys_admin_user` Benutzername + Passwort → Bearer JWT
  (`typ=admin`).
- Web-Portal: dasselbe Konto + verknüpfter Geschäftsbenutzer → HttpOnly-Cookie-JWT
  (`typ=web`, `aud=web`). Die Rolle `web_user` darf sich nur am Web-Portal anmelden.
- Skill: Administrator stellt einen API Key aus (SHA-256 in der Datenbank, Klartext wird
  nur bei der Ausstellung einmal zurückgegeben).
- Zeilenidentität: Organisationsbaumknoten / eigene Person / alle; ein Knoten kann alle
  untergeordneten Knoten umfassen; zusätzlich ist eine Autorisierung nach Kategorie möglich.

## KI und Berichte

- Das LLM kennt nur die Zeile mit `is_default=1` in `sys_llm_config`; Schlüssel werden nur
  als Name einer Umgebungsvariablen gespeichert.
- KI-Metadaten/Ergebnisse der Upload-Erkennung sind Vorschläge und werden erst nach der
  Genehmigung durch einen Administrator in die Semantikschicht geschrieben.
- Berichtsfragmente werden anhand einer Positivliste neu aufgebaut, mit CSP-Nonce, und im
  Frontend in einem `sandbox="allow-scripts"` iframe gerendert; Zahlen und Diagramme
  stammen ausschließlich aus den Zeilen der Abfrageergebnisse.

## Geschäftsgedächtnis

Frage/Korrektur → Beobachtungstabelle → regelmäßige Verdichtung zu benutzerspezifischem
Gedächtnis → nach Unterstützung durch mehrere Benutzer desselben Datenbereichs
Zusammenfassung zu globalem Gedächtnis. Das Gedächtnis gelangt nur in den Prompt, wird
nicht in die Semantikschicht geschrieben, ist nicht Teil der Tabellen-Positivliste, wird
nicht in Berechtigungen injiziert und nicht in SQL eingebaut.
