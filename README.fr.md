# GuanXiang · GuanXiang Open

> [中文](README.md) · [English](README.en.md) · [日本語](README.ja.md) · [Español](README.es.md) · [Français](README.fr.md) · [Deutsch](README.de.md)

> 主仓库 / Repository: [GitHub](https://github.com/wakeoncn/guanxiang) · Gitee 镜像 / Mirror: [gitee.com/wakeon/guanxiang](https://gitee.com/wakeon/guanxiang) · 文档 / Docs: [www.wakeon.cn/docs](https://www.wakeon.cn/docs/)

**Posez une question à vos données en une phrase et obtenez un rapport d'analyse directement transférable.**

GuanXiang est une plateforme d'interrogation des données par IA d'entreprise, déployable
en privé : connectez vos bases de données existantes, posez vos questions en langage
naturel et générez automatiquement des KPI, des graphiques et des rapports transférables.
Toutes les requêtes sont en lecture seule, les permissions sont injectées côté serveur et
l'ensemble du processus est auditable.

[English](README.en.md) · [Démarrage rapide](docs/getting-started.fr.md) · [Tutoriel de configuration](docs/configuration.fr.md) ·
[Démonstration des 8 domaines de données](docs/demo-showcase.fr.md) · [Édition commerciale / démonstration en ligne](https://www.wakeon.cn/)

![Page d'accueil du portail Web d'interrogation des données](docs/assets/screens/web-home.webp)

## Capacités clés

- **Interrogation des données en langage naturel** : après avoir choisi un domaine de données, posez directement votre question ; la plateforme génère le SQL en lecture seule, l'exécute et synthétise les conclusions.
- **Rapports et graphiques** : les résultats d'analyse génèrent automatiquement des graphiques et un rapport transférable ; les fragments du rapport sont nettoyés selon une liste blanche et rendus dans un iframe `sandbox="allow-scripts"`, les chiffres étant uniquement dérivés des lignes du résultat de requête.
- **Connexion à toute base de données** : MySQL/MariaDB, PostgreSQL, Oracle, SQL Server ; SQLite prend en charge les requêtes de démonstration/fichier en lecture seule. Les sources de données sont enregistrées dans « Intégration des données » de la console d'administration ; les mots de passe ne sont pas stockés en base.
- **Couche sémantique et permissions** : quatre couches de défense — liste blanche des tables/colonnes, validation de l'AST SQL, injection de la permission au niveau des lignes, audit complet ; l'arbre d'organisation prend en charge une profondeur arbitraire, l'identité étant « Nœud d'organisation / Soi-même / Intégral », avec en plus une autorisation par catégorie.
- **Console d'administration** : domaines de données, couche sémantique, approbation des propositions IA, utilisateurs et organisation, règles de permissions, clés API, configuration des grands modèles, mémoire métier, journal d'audit.
- **Skill d'analyse en lecture seule** : `skills/db-analysis` fournit à l'assistant IA une boucle minimale via `dq.py` pour appeler l'API d'analyse (la clé ne passe ni dans la conversation ni dans le code).
- **Accès à l'édition commerciale** : le pied de page contient un lien vers l'édition commerciale et les services d'implémentation de wakeon.cn.

> L'édition open source **n'inclut pas** de SSO tiers, ni les 8 grandes bases de démonstration privées.
> Les captures d'écran et descriptions des 8 grands domaines de données sont dans [docs/demo-showcase.fr.md](docs/demo-showcase.fr.md) ;
> pour l'environnement de démonstration complet et les services d'implémentation, voir [wakeon.cn](https://www.wakeon.cn/).

## Architecture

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

- **Deux plans d'identité, deux points d'entrée** : la console d'administration utilise un JWT Bearer ; le portail Web d'interrogation des données utilise un JWT en cookie HttpOnly (`typ=web`, `aud=web`). Aucun ne donne accès à l'autre.
- **La connexion Web réutilise un compte administrateur** : le compte doit être lié à un utilisateur métier (`sys_admin_user.user_id` ou correspondance par numéro de téléphone avec `sys_user`). Le rôle `web_user` ne peut se connecter qu'au portail d'interrogation des données, pas à la console d'administration.
- **Les permissions sont injectées uniquement côté serveur** : sans identité → `WHERE 1=0` ; la permission au niveau des lignes est générée selon le nœud d'organisation / soi-même / intégral et les règles de catégorie ; le SQL de l'appelant n'est jamais fiable.
- **La production de l'IA est une proposition** : les métadonnées et résultats de reconnaissance des téléversements produits par l'IA ne prennent effet qu'après approbation de l'administrateur.

## Démarrage rapide

Prérequis : Python 3.11+, Node.js 20+.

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

Ouvrez un autre terminal :

```bash
cd admin && npm install && npm run dev   # http://127.0.0.1:5174
cd web   && npm install && npm run dev   # http://127.0.0.1:5175
```

Connectez-vous à la console d'administration avec `admin` et le mot de passe de l'étape
précédente. Le portail Web utilise le même compte (identité métier déjà liée) ; pour un
utilisateur d'interrogation distinct :

```bash
cd backend
U_PW='<问数用户口令>' python scripts/create_admin.py \
  --username analyst --password-env U_PW --role web_user --full-access
```

## Première configuration

1. **Intégration des données** : dans « Intégration des données » de la console d'administration, enregistrez une source MySQL/PostgreSQL/Oracle/SQL Server ou un fichier SQLite en lecture seule ; après l'enregistrement, testez la connexion et associez le domaine de données. Le mot de passe peut utiliser la variable d'environnement `secret_ref` ou être stocké chiffré dans la console d'administration (nécessite `GUANXIANG_SECRET_KEY`).
2. **Couche sémantique** : dans « Domaines de données et couche sémantique », maintenez les métadonnées des tables/colonnes et les définitions d'indicateurs ; les résultats d'extraction IA passent d'abord par le « Centre d'approbation » et prennent effet après approbation.
3. **Grand modèle** : console d'administration « Sécurité et audit → Grand modèle » pour enregistrer un point de terminaison compatible OpenAI ou Anthropic Messages ; la clé n'est stockée que comme nom de variable d'environnement `LLM_<CODE>_API_KEY`.
4. **Permissions** : dans « Règles de permissions », configurez la portée des utilisateurs par nœud d'organisation / soi-même / intégral ; si vous avez besoin de la permission au niveau des lignes, préparez la table `dim_scope_month` (structure dans le [tutoriel de configuration](docs/configuration.fr.md)).
5. **Interrogation des données** : portail Web → choisir un domaine de données → poser une question → consulter graphiques/rapport → question complémentaire ou transfert.

Documentation détaillée : [Tutoriel de configuration](docs/configuration.fr.md) · [Démarrage depuis zéro](docs/getting-started.fr.md).

## Démonstration des 8 grands domaines de données

Les captures proviennent de l'environnement de démonstration commercial ; toutes les données sont simulées et servent uniquement à illustrer les méthodes d'analyse ; les bases de démonstration ne sont pas distribuées avec l'édition open source.

| # | Domaine de données | Description |
|---|---|---|
| 01 | Efficacité e-commerce | GMV, commandes, panier moyen, structure des plateformes, réachat et concentration par catégorie/marque |
| 02 | Chaîne d'approvisionnement | Achats, concentration des fournisseurs, stocks/DSI, stocks dormants, ruptures et exécution |
| 03 | Efficacité commerciale | Atteinte par organisation/équipe, segmentation clients, entonnoir de prospects, visites et conclusion des ventes |
| 04 | Production industrielle | Volume de production, OEE, taux de rendement, arrêts, maintenance et coûts matières |
| 05 | Marché et marque | ROI des dépenses, part de marque, SOV, prix concurrents et efficacité des campagnes |
| 06 | Efficacité du travail | Durée d'approbation, points de blocage des processus, respect des délais, coûts de personnel et turnover |
| 07 | Finance et recouvrement | Balance âgée, retards, DSO, attribution de la marge brute, charges et trésorerie |
| 08 | Canaux et magasins | Production par magasin/ventes au m², ouvertures et fermetures, rotation des ventes, promotions et conflits de canaux |

**Voir les captures complètes et les descriptions détaillées par domaine : [docs/demo-showcase.fr.md](docs/demo-showcase.fr.md)**.
Pour la base de démonstration complète des 8 domaines, le déploiement privé et le support d'implémentation, visitez [wakeon.cn](https://www.wakeon.cn/).

![Tableau de bord de la console d'administration](docs/assets/screens/admin-dashboard.webp)

## Modèle de sécurité (résumé)

- Les sources de requête sont en lecture seule ; le SQL doit passer la validation AST et la liste blanche des tables/colonnes.
- La permission au niveau des lignes est imposée côté serveur ; sans identité valide → `WHERE 1=0`.
- Les rapports sont du contenu non fiable : nettoyage par liste blanche + nonce CSP + iframe en bac à sable.
- Les clés n'entrent ni dans le frontend, ni dans le dépôt, ni dans les journaux, ni dans les fichiers exportés, ni dans les réponses API ; les mots de passe des sources de données peuvent être stockés chiffrés.
- Les réponses d'erreur incluent systématiquement un `detail` en chinois, un `error_code` et un `request_id` pour faciliter le traçage.
- Pour signaler une vulnérabilité, voir [SECURITY.md](SECURITY.md).


## Développement et vérification

```bash

# Build check
cd admin && npm run build
cd web   && npm run build

# 发布前配置体检（退出码 1 = 有阻断项）
cd backend && .venv/Scripts/python scripts/preflight.py --production
```

Guide de contribution : [CONTRIBUTING.md](CONTRIBUTING.md). Index de la documentation : [docs/README.md](docs/README.md).

## Licence

[GNU Affero General Public License v3.0](LICENSE) (AGPL-3.0).
Vous pouvez utiliser, modifier et déployer en privé le logiciel librement ; si vous
fournissez une version modifiée en tant que service réseau, vous devez fournir le code
source correspondant conformément à la licence. Le logiciel est gratuit ; les services
d'implémentation (installation et déploiement, intégration des données, modélisation
sémantique, configuration des permissions et support continu) sont fournis à la demande
([wakeon.cn](https://www.wakeon.cn/)).

Copyright (C) 2026 GuanXiang (wakeon.cn).
