# FAQ

> [中文](faq.md) · [English](faq.en.md) · [日本語](faq.ja.md) · [Español](faq.es.md) · [Français](faq.fr.md) · [Deutsch](faq.de.md)

### Pourquoi le dépôt open source n'inclut-il pas de base de démonstration ?

Les bases de démonstration des 8 grands domaines de données de gestion sont des actifs de
démonstration commerciaux et ne sont pas distribuées avec l'édition open source. Le dépôt
ne conserve que les captures d'écran et les descriptions des méthodes d'analyse (voir
[demo-showcase.fr.md](demo-showcase.fr.md)). L'édition open source démarre avec une base
système vide ; il suffit de connecter votre propre base de données.

### Pourquoi le portail Web d'interrogation des données utilise-t-il un compte administrateur pour la connexion ?

L'édition open source n'inclut pas de SSO tiers et réutilise le système
`sys_admin_user` nom d'utilisateur + mot de passe. Le compte doit être lié à un utilisateur
métier (`sys_admin_user.user_id` ou correspondance par numéro de téléphone avec
`sys_user`), sinon il ne peut que se connecter à la console d'administration et ne peut pas
interroger les données. Le rôle `web_user` ne peut se connecter qu'au portail
d'interrogation des données, pas à la console d'administration.

### Comment créer un utilisateur d'interrogation des données ?

```bash
cd backend
U_PW='<口令>' python scripts/create_admin.py \
  --username analyst --password-env U_PW --role web_user --full-access
```

`--full-access` crée/réutilise et lie aussi l'utilisateur métier. Les permissions plus
fines se règlent dans « Règles de permissions » de la console d'administration.

### Quelles bases de données sont prises en charge ?

Source de requête : MySQL/MariaDB, PostgreSQL, Oracle, SQL Server, SQLite (fichier en
lecture seule).
Écriture par téléversement : MySQL/PostgreSQL/Oracle/SQL Server ; SQLite ne prend pas en
charge le téléversement.
Base système : SQLite (par défaut), MySQL, PostgreSQL.

### Quels grands modèles sont pris en charge ?

Points de terminaison compatibles OpenAI et Anthropic Messages. Enregistrez-les dans
« Sécurité et audit → Grand modèle » de la console d'administration ; la clé n'est stockée
que comme nom de variable d'environnement. Si aucun n'est activé, l'analyse/la reconnaissance
est indisponible.

### Comment désactiver la publicité du pied de page ?

Définissez `SPONSOR_ENABLED=false` dans `.env` et redémarrez le backend. La ligne de
copyright reste affichée ; le contrat de contenu publicitaire est décrit dans
[sponsor-api.fr.md](sponsor-api.fr.md).

### Pourquoi le pied de page affiche-t-il wakeon.cn ?

L'édition open source est un point d'entrée d'acquisition pour l'édition commerciale : la
publicité du pied de page et le lien de copyright renvoient vers la démonstration
commerciale / les services d'implémentation. Vous pouvez désactiver la publicité, mais
veuillez conserver la licence AGPL et la mention de copyright.

### La permission au niveau des lignes est-elle obligatoire ?

Non. Vous pouvez utiliser uniquement les permissions par domaine de données ; la permission
au niveau des lignes (arbre d'organisation / soi-même / catégorie) s'active selon les
besoins. Si nécessaire, préparez la table `dim_scope_month` et configurez-la dans
« Règles de permissions » ; voir
[configuration.fr.md](configuration.fr.md).

### Comment contribuer ?

Voir [CONTRIBUTING.md](../CONTRIBUTING.md). Pour les questions de sécurité, utilisez un
canal privé, voir
[SECURITY.md](../SECURITY.md).
