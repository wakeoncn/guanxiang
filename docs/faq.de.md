# FAQ

> [中文](faq.md) · [English](faq.en.md) · [日本語](faq.ja.md) · [Español](faq.es.md) · [Français](faq.fr.md) · [Deutsch](faq.de.md)

### Warum enthält das Open-Source-Repository keine Demo-Datenbank?

Die Demo-Datenbanken der 8 großen Geschäftsdatenbereiche sind kommerzielle Demo-Assets und
werden nicht mit der Open-Source-Edition ausgeliefert. Das Repository enthält nur
Screenshots und Erläuterungen der Analysemethoden (siehe
[demo-showcase.de.md](demo-showcase.de.md)). Die Open-Source-Edition startet mit einer
leeren Systemdatenbank; binden Sie einfach Ihre eigene Datenbank an.

### Warum meldet sich das Web-Datenabfrageportal mit Administratorkonten an?

Die Open-Source-Edition enthält kein Drittanbieter-SSO und verwendet das
Benutzername+Passwort-System von `sys_admin_user` weiter. Das Konto muss mit einem
Geschäftsbenutzer verknüpft sein (`sys_admin_user.user_id` oder Übereinstimmung der
Mobilfunknummer mit `sys_user`); andernfalls ist nur die Anmeldung an der
Administrationskonsole möglich, nicht die Datenabfrage. Die Rolle `web_user` darf sich nur
am Datenabfrageportal anmelden und nicht auf die Administrationskonsole zugreifen.

### Wie legt man einen Datenabfragebenutzer an?

```bash
cd backend
U_PW='<口令>' python scripts/create_admin.py \
  --username analyst --password-env U_PW --role web_user --full-access
```

`--full-access` erstellt bzw. verwendet zugleich einen Geschäftsbenutzer und verknüpft ihn.
Feinere Berechtigungen lassen sich in der Administrationskonsole unter
„Berechtigungsregeln“ anpassen.

### Welche Datenbanken werden unterstützt?

Abfragequellen: MySQL/MariaDB, PostgreSQL, Oracle, SQL Server, SQLite (schreibgeschützte
Datei).
Upload in die Datenbank: MySQL/PostgreSQL/Oracle/SQL Server; SQLite unterstützt keinen
Upload.
Systemdatenbank: SQLite (Standard), MySQL, PostgreSQL.

### Welche LLMs werden unterstützt?

OpenAI-kompatible Endpunkte und Anthropic Messages. Registrierung in der
Administrationskonsole unter „Sicherheit & Audit → LLM“; Schlüssel werden nur als Name
einer Umgebungsvariablen gespeichert. Ist nichts aktiviert, stehen Analyse/Erkennung nicht
zur Verfügung.

### Wie deaktiviert man die Werbung in der Fußzeile?

In `.env` `SPONSOR_ENABLED=false` setzen und das Backend neu starten. Die
Urheberrechtszeile bleibt sichtbar; den Vertrag für Werbeinhalte finden Sie in
[sponsor-api.de.md](sponsor-api.de.md).

### Warum zeigt die Fußzeile wakeon.cn an?

Die Open-Source-Edition ist der Einstieg in die kommerzielle Edition: Werbung und
Urheberrechtslinks in der Fußzeile verweisen auf kommerzielle Demo- und
Implementierungsleistungen. Die Werbung lässt sich deaktivieren, bitte behalten Sie jedoch
die AGPL-Lizenz und den Urheberrechtshinweis bei.

### Muss die Zeilenberechtigung konfiguriert werden?

Nein. Es können ausschließlich Datenbereichsberechtigungen verwendet werden;
Zeilenberechtigungen (Organisationsbaum/eigene Person/Kategorie) werden nach Bedarf
aktiviert. Bei Bedarf die Tabelle `dim_scope_month` vorbereiten und unter
„Berechtigungsregeln“ konfigurieren; Einzelheiten siehe
[configuration.de.md](configuration.de.md).

### Wie kann man beitragen?

Siehe [CONTRIBUTING.md](../CONTRIBUTING.md). Sicherheitsprobleme bitte über einen
vertraulichen Kanal melden, siehe [SECURITY.md](../SECURITY.md).
