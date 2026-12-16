# Démarrage depuis zéro

> [中文](getting-started.md) · [English](getting-started.en.md) · [日本語](getting-started.ja.md) · [Español](getting-started.es.md) · [Français](getting-started.fr.md) · [Deutsch](getting-started.de.md)

Ce document couvre le chemin le plus court de « serveur vide → connexion à la console
d'administration → interrogation des données ». Pour le déploiement en production et le
durcissement de la sécurité, voir [deployment.fr.md](deployment.fr.md) et
[configuration.fr.md](configuration.fr.md).

## 1. Prérequis

- Python 3.11+
- Node.js 20+ (requis par Vite 7)
- Facultatif : base système MySQL / PostgreSQL ; source de requête métier MySQL / PostgreSQL / Oracle / SQL Server /
  SQLite

## 2. Backend

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Dans `backend/.env`, définissez au minimum :

```ini
SESSION_SECRET=<64 位十六进制随机串>
GUANXIANG_SECRET_KEY=<64 位十六进制随机串>
```

Générer :

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

Initialiser la base système (SQLite par défaut, à partir d'une structure vide) :

```bash
python scripts/init_system_db.py --driver sqlite --source none
```

Créer le premier administrateur (`--full-access` crée et lie aussi une identité métier,
pour faciliter la connexion au portail d'interrogation des données) :

```bash
ADMIN_PW='<强口令>' python scripts/create_admin.py \
  --username admin --password-env ADMIN_PW --full-access
```

Démarrer :

```bash
python -m uvicorn app.main:app --host 127.0.0.1 --port 8001
```

Contrôle de santé :

```bash
curl http://127.0.0.1:8001/healthz
# {"status":"ok"}
```

## 3. Console d'administration et portail d'interrogation des données

```bash
# 另开命令行窗口
cd admin && npm install && npm run dev
# http://127.0.0.1:5174

# 再开一个命令行窗口
cd web && npm install && npm run dev
# http://127.0.0.1:5175
```

Connectez-vous à la console d'administration avec `admin` et le mot de passe. Le portail
d'interrogation des données utilise le même compte (l'identité métier a été liée par
`--full-access`). Pour un utilisateur d'interrogation indépendant :

```bash
cd backend
U_PW='<问数用户口令>' python scripts/create_admin.py \
  --username analyst --password-env U_PW --role web_user --full-access
```

`web_user` ne peut se connecter qu'au portail d'interrogation des données, pas à la
console d'administration.

## 4. Intégrer les premières données

1. Console d'administration → « Intégration des données » → Nouvelle source de données.
   - MySQL/PostgreSQL/Oracle/SQL Server : renseignez un compte en lecture seule ; le mot de passe peut être un nom
     de variable d'environnement `secret_ref`, ou être directement stocké sous forme chiffrée (nécessite
     `GUANXIANG_SECRET_KEY`).
   - SQLite : indiquez le chemin absolu d'un fichier local en lecture seule (le pilote l'ouvre avec `mode=ro`).
2. Tester la connexion → associer le domaine de données.
3. « Domaines de données et couche sémantique » : maintenir les métadonnées de tables/colonnes et les définitions
   d'indicateurs.
4. « Règles de permissions » : configurer pour l'utilisateur une portée nœud d'organisation / soi-même / intégral
   (facultatif, selon les besoins).
5. Portail Web → choisir un domaine de données → poser une question.

## 5. Configurer un grand modèle

Console d'administration → « Sécurité et audit → Grand modèle » → Nouveau :

- Fournisseur : compatible OpenAI / Anthropic Messages
- URL de base, nom du modèle
- Nom de la variable d'environnement de la clé (par défaut `LLM_<CODE>_API_KEY`), valeur à renseigner dans
  `backend/.env`
- Après enregistrement, cliquez sur « Tester la connexion », puis sur « Activer »

Lorsqu'aucun grand modèle n'est activé, la reconnaissance des téléversements, l'extraction
sémantique et l'analyse Web sont indisponibles, mais la console d'administration et les
requêtes en lecture seule continuent de fonctionner.

## 6. Questions fréquentes

- **Le portail Web indique que l'accès à l'interrogation des données n'est pas activé** : le compte n'est pas lié
  à un utilisateur métier. Utilisez
  `create_admin.py --role web_user --full-access`, ou renseignez dans la console d'administration un numéro de
  téléphone identique à `sys_user.phone`.
- **La requête renvoie 503** : aucune source de requête n'est enregistrée, ou la source de requête est désactivée /
  la variable d'environnement du mot de passe manque. Vérifiez dans
  « Intégration des données ».
- **Le rapport ne contient pas de graphiques** : vérifiez la présence des ressources Chart.js sous
  `backend/app/web_agent/assets/`.
- **Conflit de ports** : backend 8001, console d'administration 5174, portail d'interrogation des données 5175 ;
  modifiable dans `.env` et
  `vite.config.ts`.

Étape suivante : [Tutoriel de configuration](configuration.fr.md) · [Démonstration des 8 grands domaines de données](demo-showcase.fr.md).
