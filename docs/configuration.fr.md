# Tutoriel de configuration

> [中文](configuration.md) · [English](configuration.en.md) · [日本語](configuration.ja.md) · [Español](configuration.es.md) · [Français](configuration.fr.md) · [Deutsch](configuration.de.md)

Ce document présente dans l'ordre « base système → source de données → grand modèle →
comptes → permissions → publicité → production ».
Toutes les clés passent uniquement par des variables d'environnement ou par un stockage
chiffré dans la console d'administration ; elles ne sont jamais écrites dans le code
source, les journaux ou les réponses API.

## 1. Base système

La base système `guanxiang_sys` stocke les métadonnées, les permissions, les sessions,
l'audit, la mémoire métier et les tâches Web.

| Pilote | Description |
|---|---|
| `sqlite` (par défaut) | Fichier unique ; adapté au local et aux petits volumes. En production, placez-le dans un répertoire persistant et sauvegardez-le régulièrement. |
| `mysql` | Nécessite les informations de connexion complètes ; structure via `scripts/apply_base_schema.py` + `scripts/apply_migrations.py`. |
| `postgresql` | Nécessite host/user/db/password ; structure via `scripts/init_system_db.py --driver postgresql`. |

Initialisation (base SQLite vide) :

```bash
cd backend
python scripts/init_system_db.py --driver sqlite --source none
```

Entrées clés de `backend/.env` :

```ini
GUANXIANG_SYS_DRIVER=sqlite
GUANXIANG_SYS_PATH=            # 空=backend/dev/guanxiang_sys.sqlite
SESSION_SECRET=<随机串>
GUANXIANG_SECRET_KEY=<随机串>
```

## 2. Sources de données métier

À l'exécution, la plateforme ne se connecte qu'aux sources de requête enregistrées dans
« Intégration des données » ; elle **ne retombe pas** sur les anciennes variables de
connexion de `.env`.

Pris en charge :

| Pilote | Usage | Remarque |
|---|---|---|
| MySQL / MariaDB | distant, lecture seule | compte en lecture seule recommandé |
| PostgreSQL | distant, lecture seule | `sslmode` configurable |
| Oracle | distant, lecture seule | mode thin |
| SQL Server | distant, lecture seule | pymssql |
| SQLite | fichier local en lecture seule | `mode=ro`, téléversement non pris en charge |

Opérations :

1. Console d'administration → « Intégration des données » → Nouveau.
2. Renseignez host/port/user/nom de base ; pour le mot de passe, deux options :
   - **Référence à une variable d'environnement** : renseignez `secret_ref` (par exemple `DS_SALES_PASSWORD`) et
     définissez la variable du même nom dans `.env` ;
   - **Chiffrement dans la console d'administration** : saisissez directement le mot de passe ; le serveur le
     chiffre en AES-256-GCM avec `GUANXIANG_SECRET_KEY` avant de le stocker en base.
3. Tester la connexion → Enregistrer → associer le domaine de données (peut être défini comme source par défaut de
   la plateforme).
4. Chaque domaine peut être associé à une source de requête indépendante ; les domaines non associés retombent sur
   la source de la plateforme avec `is_default=1`.

## 3. Grand modèle

Console d'administration → « Sécurité et audit → Grand modèle » :

- Plusieurs configurations peuvent être enregistrées, une seule est activée globalement.
- Fournisseur : `openai` (compatible OpenAI) ou `anthropic` (Messages).
- La clé n'est stockée que sous forme de nom de variable d'environnement, par défaut `LLM_<CODE>_API_KEY`.
- Avant l'activation, cliquez sur « Tester la connexion » ; si rien n'est activé ou si la clé manque, l'échec est
  explicite, sans repli silencieux.

## 4. Comptes et connexion

### Console d'administration

`sys_admin_user` : nom d'utilisateur + mot de passe (PBKDF2-SHA256). Rôles :

| Rôle | Capacités |
|---|---|
| `system_admin` | Tous les droits, y compris les comptes administrateurs et l'export d'audit |
| `business_admin` | Domaines de données / couche sémantique / approbation / permissions / audit |
| `data_admin` | Intégration des données / téléversement / exécution des propositions de métadonnées |
| `web_user` | **Ne peut se connecter qu'au portail d'interrogation des données**, sans droits d'administration |

Création de compte :

```bash
cd backend
ADMIN_PW='<强口令>' python scripts/create_admin.py \
  --username admin --password-env ADMIN_PW --full-access
```

### Portail Web d'interrogation des données

La connexion Web réutilise un compte administrateur, mais exige la liaison à un utilisateur
métier :

- `sys_admin_user.user_id` pointe vers un `sys_user` actif ; ou
- `sys_admin_user.phone` est identique au téléphone d'un unique `sys_user` actif.

Le jeton émis est un cookie HttpOnly `typ=web`, `aud=web`, sans identité administrateur,
et ne peut pas appeler les API d'administration. Un compte `web_user` ne peut pas se
connecter à la console d'administration.

## 5. Arbre d'organisation et permission au niveau des lignes

### Arbre d'organisation

`sys_org_node` est un arbre de profondeur arbitraire :

- `org_id` : clé métier du nœud
- `parent_id` : nœud parent
- `level` : profondeur (1..N)
- `node_type` : 1=organisation 2=poste 3=personne
- `hierarchy_path` : chemin matérialisé

Après l'ajout ou le déplacement d'un nœud, reconstruisez la fermeture :

```bash
cd backend
python scripts/rebuild_org_closure.py
```

`sys_org_closure` sert à étendre « nœud + tous les descendants » ; avec
`include_descendants=0`, seul le nœud courant est pris en compte.

### Identité

`sys_user_org_role` :

- `scope_type=all` : intégral
- `scope_type=node` + `node_id` : nœud d'organisation (`include_descendants` contrôle l'inclusion des descendants)
- `scope_type=self` : soi-même (par nom + numéro de téléphone)

### Table de portée au niveau des lignes `dim_scope_month`

Dans la source de données métier, elle associe « objet métier × année-mois » à une
organisation / un responsable / une catégorie :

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

Si les noms de colonnes de vos tables métier diffèrent, surchargez-les dans `.env` :

```ini
PERMISSION_SCOPE_TABLE=dim_scope_month
PERMISSION_SCOPE_COLUMN=entity_name
PERMISSION_SCOPE_RESOLVE_COLUMN=entity_name
PERMISSION_ORG_NODE_COLUMN=org_node_id
PERMISSION_OWNER_NAME_COLUMN=owner_name
PERMISSION_OWNER_PHONE_COLUMN=owner_phone
PERMISSION_CATEGORY_COLUMN=category
```

Si vous n'utilisez pas la permission au niveau des lignes, définissez la dimension
d'identité comme non restreinte (`governed=0`), ou configurez uniquement les permissions
par domaine de données.

## 6. Publicité et droits d'auteur

La publicité du pied de page provient par défaut de `https://www.wakeon.cn/ads.json`. Le
backend `/api/public/sponsor` la récupère, la valide, la met en cache et gère le repli ;
le navigateur n'accède jamais directement au domaine externe, ce qui évite les problèmes
CORS/CSP/contenu mixte.

```ini
SPONSOR_ENABLED=true
SPONSOR_ADS_URL=https://www.wakeon.cn/ads.json
SPONSOR_CACHE_SECONDS=600
SPONSOR_TIMEOUT_SECONDS=3
COMMERCIAL_URL=https://www.wakeon.cn/
COPYRIGHT_HOLDER=观象问数
REPO_URL=https://github.com/wakeoncn/guanxiang
```

Pour désactiver la publicité : `SPONSOR_ENABLED=false` (la ligne de copyright reste
affichée). Contrat : voir [sponsor-api.fr.md](sponsor-api.fr.md).

## 7. Configuration de production

```ini
APP_ENV=production
SESSION_SECRET=<强随机>
COOKIE_SECURE=true
WEB_BASE_URL=https://your.domain
CORS_ORIGINS=https://your.domain
```

Avant publication :

```bash
cd backend
python scripts/preflight.py --production
```

Un code de sortie 1 indique un point bloquant : ne mettez pas en ligne. Recommandations de
production :

- Terminaison TLS au niveau du reverse proxy ; `WEB_BASE_URL` en https.
- Montez le build de la console d'administration sous `/console/` et celui du portail d'interrogation des données
  sous `/data/`.
- Sauvegardez régulièrement la base système ; sauvegardez `GUANXIANG_SECRET_KEY` séparément.
- Utilisez un compte en lecture seule pour les sources de données ; pour l'écriture lors des téléversements,
  utilisez un compte distinct avec les privilèges minimaux.
