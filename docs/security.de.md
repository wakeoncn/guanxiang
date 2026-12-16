# Sicherheit

> [中文](security.md) · [English](security.en.md) · [日本語](security.ja.md) · [Español](security.es.md) · [Français](security.fr.md) · [Deutsch](security.de.md)

## Schlüssel

- `.env` wird nicht versioniert, nicht ausgegeben und nicht in Chats eingefügt; die
  Injektion erfolgt ausschließlich über Umgebungsvariablen.
- Datenquellenpasswörter haben zwei Quellen: die Umgebungsvariable `secret_ref` oder einen
  AES-256-GCM-Geheimtext in der Administrationskonsole (Hauptschlüssel
  `GUANXIANG_SECRET_KEY`). Klartext wird nicht in der Datenbank gespeichert, nicht über
  Schnittstellen ausgegeben und nicht ins Audit aufgenommen.
- LLM-Schlüssel werden nur als Name einer Umgebungsvariablen gespeichert (standardmäßig
  `LLM_<CODE>_API_KEY`).
- Der Klartext eines API Key wird nur bei der Ausstellung einmal zurückgegeben; in der
  Datenbank wird nur SHA-256 gespeichert.

## Berechtigungen

- Berechtigungen werden nur serverseitig injiziert; das SQL des Aufrufers ist niemals
  vertrauenswürdig.
- Keine gültige Identität → `WHERE 1=0`; keine Regel für eine streng verwaltete Dimension
  → leeres Ergebnis (fail-closed).
- Tabellen-/Spalten-Positivliste, SQL-AST-Prüfung, schreibgeschützte Ausführung und Audit
  als vier Verteidigungslinien gelten für alle Treiber gleichermaßen.
- Organisationsbaumknoten werden über die Closure expandiert; nicht vorhandene Knoten oder
  eine zu große Expansion werden abgelehnt, nicht stillschweigend geöffnet.

## Berichte

- Berichte sind nicht vertrauenswürdige Inhalte: Der Server baut sie anhand einer
  Positivliste neu auf und verwirft gefährliche Tags mit ihrem gesamten Teilbaum.
- Die Berichtshülle verwendet eine CSP mit zufälliger Nonce und verbietet externe Ressourcen,
  Inline-Skripte und Formularübermittlungen.
- Im Frontend werden sie in einem iframe mit `sandbox="allow-scripts"` (ohne
  `allow-same-origin`) gerendert.
- Werte und Diagrammdaten stammen ausschließlich aus den Zeilen der Abfrageergebnisse; das
  Modell übernimmt und berechnet keine Zahlen.
- Berichtsantworten enthalten Header wie `Cache-Control: no-store`, `nosniff` und
  `no-referrer`.

## Audit und Fehler

- Verwaltungsschreibvorgänge werden in `sys_admin_audit_log` protokolliert; Abfragen in
  `sys_audit_log`.
- Fehlerantworten enthalten einheitlich ein lokalisiertes `detail`, `error_code` und
  `request_id` (`X-Request-Id`).
- Fehlertexte geben keine Anforderungswerte, Konten, Hosts, Schlüssel oder Stacktraces
  wieder.

## Schwachstellenmeldung

Siehe [SECURITY.md](../SECURITY.md). Veröffentlichen Sie keine Schwachstellendetails oder
Schlüssel in öffentlichen Issues.
