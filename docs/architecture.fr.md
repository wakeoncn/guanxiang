# Architecture

> [中文](architecture.md) · [English](architecture.en.md) · [日本語](architecture.ja.md) · [Español](architecture.es.md) · [Français](architecture.fr.md) · [Deutsch](architecture.de.md)

## Composants

| Répertoire | Responsabilité |
|---|---|
| `backend/` | FastAPI : API d'analyse (pour les skills), API d'administration, API d'interrogation des données Web ; injection des permissions, audit, mémoire métier |
| `admin/` | Console d'administration React : domaines de données/couche sémantique, intégration des données, téléversement et approbation des propositions, permissions, comptes, clés, grands modèles, mémoire, audit |
| `web/` | Portail d'interrogation des données React : choix du domaine de données, questions, progression en temps réel, graphiques, rapports, requête rapide, mémoire métier |
| `skills/db-analysis/` | Skill d'analyse en lecture seule : `dq.py` appelle 4 points de terminaison figés |

## Chaîne de requête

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

## Quatre couches de défense

1. **Identité** : trois points d'entrée — console d'administration, portail d'interrogation des données et skill ;
   la clé de skill n'est liée qu'à un utilisateur métier et ne porte jamais une identité d'administrateur.
2. **Liste blanche** : le SQL ne peut référencer que les tables et colonnes enregistrées dans le domaine courant ;
   tout élément non enregistré est refusé.
3. **Validation SQL** : un seul SELECT/WITH ; opérations d'écriture, base système, références inter-bases et fonctions
   dangereuses interdites ; tout échec d'analyse syntaxique entraîne un refus.
4. **Injection des permissions** : le serveur ajoute obligatoirement les contraintes au niveau des lignes au SQL
   final ; sans identité → `WHERE 1=0` ; restriction uniquement, jamais d'élargissement.

## Routage des sources de données

- L'extraction ne se connecte qu'aux lignes enregistrées dans `sys_datasource`.
- Un domaine peut être associé à une source de requête indépendante ; les domaines non associés retombent sur la
  source de la plateforme avec `is_default=1`.
- La résolution est centralisée dans `app/datasource/routing.py` ; le nom de base et le dialecte sont stockés dans
  `contextvars`, de sorte que les requêtes concurrentes ne s'affectent pas.
- Pilotes : MySQL/MariaDB, PostgreSQL, Oracle, SQL Server, SQLite (fichier en lecture seule).

## Modèle d'identité

- Console d'administration : `sys_admin_user` nom d'utilisateur + mot de passe → JWT Bearer (`typ=admin`).
- Portail Web : même compte + utilisateur métier lié → JWT en cookie HttpOnly (`typ=web`, `aud=web`).
  Le rôle `web_user` ne peut se connecter qu'au portail Web.
- Skill : clé API émise par l'administrateur (SHA-256 stocké en base, texte en clair renvoyé une seule fois à
  l'émission).
- Identité au niveau des lignes : nœud de l'arbre d'organisation / soi-même / intégral ; un nœud peut inclure tous
  ses descendants ; autorisation supplémentaire possible par catégorie.

## IA et rapports

- Le grand modèle ne reconnaît que la ligne `is_default=1` de `sys_llm_config` ; la clé n'est stockée que comme nom
  de variable d'environnement.
- Les métadonnées IA et les résultats de reconnaissance des téléversements sont des propositions ; elles ne sont
  écrites dans la couche sémantique qu'après approbation de l'administrateur.
- Les fragments de rapport sont reconstruits selon une liste blanche, avec nonce CSP, et rendus côté frontend dans
  un iframe `sandbox="allow-scripts"` ; les chiffres et graphiques sont uniquement dérivés des lignes du résultat de
  requête.

## Mémoire métier

Question/correction → table d'observation → extraction périodique en mémoire au niveau
utilisateur → après validation par plusieurs utilisateurs du même domaine, synthèse en
mémoire globale.
La mémoire n'alimente que le prompt ; elle n'est pas écrite dans la couche sémantique, ne
participe pas à la liste blanche des tables, n'injecte pas de permissions et ne compose pas
de SQL.
