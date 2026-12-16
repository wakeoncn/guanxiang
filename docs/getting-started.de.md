# Start von null

> [中文](getting-started.md) · [English](getting-started.en.md) · [日本語](getting-started.ja.md) · [Español](getting-started.es.md) · [Français](getting-started.fr.md) · [Deutsch](getting-started.de.md)

Dieser Leitfaden beschreibt den kürzesten Weg von „leerer Server → Anmeldung an der
Administrationskonsole möglich → Datenabfrage möglich“. Produktivbereitstellung und
Sicherheitshärtung finden Sie in [deployment.de.md](deployment.de.md) und
[configuration.de.md](configuration.de.md).

## 1. Voraussetzungen

- Python 3.11+
- Node.js 20+ (von Vite 7 vorausgesetzt)
- Optional: MySQL-/PostgreSQL-Systemdatenbank; MySQL/PostgreSQL/Oracle/SQL Server/
  SQLite als geschäftliche Abfragequelle

## 2. Backend

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Legen Sie in `backend/.env` mindestens fest:

```ini
SESSION_SECRET=<64 位十六进制随机串>
GUANXIANG_SECRET_KEY=<64 位十六进制随机串>
```

Erzeugen:

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

Systemdatenbank initialisieren (standardmäßig SQLite, beginnend mit leerer Struktur):

```bash
python scripts/init_system_db.py --driver sqlite --source none
```

Ersten Administrator anlegen (`--full-access` erstellt und verknüpft zugleich eine
Geschäftsidentität, damit die Anmeldung am Datenabfrageportal möglich ist):

```bash
ADMIN_PW='<强口令>' python scripts/create_admin.py \
  --username admin --password-env ADMIN_PW --full-access
```

Starten:

```bash
python -m uvicorn app.main:app --host 127.0.0.1 --port 8001
```

Zustandsprüfung:

```bash
curl http://127.0.0.1:8001/healthz
# {"status":"ok"}
```

## 3. Administrationskonsole und Datenabfrageportal

```bash
# 另开命令行窗口
cd admin && npm install && npm run dev
# http://127.0.0.1:5174

# 再开一个命令行窗口
cd web && npm install && npm run dev
# http://127.0.0.1:5175
```

Melden Sie sich an der Administrationskonsole mit `admin` und dem Passwort an. Am
Datenabfrageportal melden Sie sich mit demselben Konto an (`--full-access` hat bereits
eine Geschäftsidentität verknüpft). Für einen eigenständigen Datenabfragebenutzer:

```bash
cd backend
U_PW='<问数用户口令>' python scripts/create_admin.py \
  --username analyst --password-env U_PW --role web_user --full-access
```

`web_user` darf sich nur am Datenabfrageportal anmelden und nicht auf die
Administrationskonsole zugreifen.

## 4. Erste Daten anbinden

1. Administrationskonsole → „Datenanbindung“ → neue Datenquelle.
   - MySQL/PostgreSQL/Oracle/SQL Server: schreibgeschütztes Konto angeben; als Passwort
     kann der Name einer Umgebungsvariablen `secret_ref` oder direkt ein verschlüsselter
     Geheimtext gespeichert werden (erfordert `GUANXIANG_SECRET_KEY`).
   - SQLite: absoluten Pfad einer lokalen schreibgeschützten Datei angeben (der Treiber
     öffnet sie mit `mode=ro`).
2. Verbindung testen → Datenbereich binden.
3. Unter „Datenbereiche & Semantikschicht“ Tabellen-/Spaltenmetadaten und
   Kennzahldefinitionen pflegen.
4. Unter „Berechtigungsregeln“ den Bereich Organisationsknoten/eigene Person/alle für
   Benutzer konfigurieren (optional, nach Bedarf).
5. Im Web-Portal einen Datenbereich auswählen → Frage stellen.

## 5. LLM konfigurieren

Administrationskonsole → „Sicherheit & Audit → LLM“ → Neu:

- Anbieter: OpenAI-kompatibel / Anthropic Messages
- Base URL, Modellname
- Name der Umgebungsvariablen für den Schlüssel (standardmäßig `LLM_<CODE>_API_KEY`),
  Wert in `backend/.env` eintragen
- Nach dem Speichern „Verbindung testen“ und anschließend „Aktivieren“ anklicken

Ist kein LLM aktiviert, stehen Upload-Erkennung, semantische Extraktion und Web-Analyse
nicht zur Verfügung; Administrationskonsole und schreibgeschützte Abfragen funktionieren
jedoch weiterhin.

## 6. Häufige Fragen

- **Web-Anmeldung meldet fehlende Datenabfrageberechtigung**: Das Konto ist nicht mit
  einem Geschäftsbenutzer verknüpft. Verwenden Sie
  `create_admin.py --role web_user --full-access` oder tragen Sie am Administratorkonto
  eine Mobilfunknummer ein, die mit `sys_user.phone` übereinstimmt.
- **Abfrage liefert 503**: Es ist noch keine Abfragequelle registriert, oder die
  Abfragequelle ist deaktiviert bzw. die Umgebungsvariable für das Passwort fehlt.
  Prüfen Sie „Datenanbindung“.
- **Bericht enthält keine Diagramme**: Stellen Sie sicher, dass die Chart.js-Ressourcen
  unter `backend/app/web_agent/assets/` vorhanden sind.
- **Portkonflikt**: Backend 8001, Administrationskonsole 5174, Datenabfrageportal 5175;
  anpassbar in `.env` und `vite.config.ts`.

Nächster Schritt: [Konfiguration](configuration.de.md) · [Demo der 8 Datenbereiche](demo-showcase.de.md).
