# Sécurité

> [中文](security.md) · [English](security.en.md) · [日本語](security.ja.md) · [Español](security.es.md) · [Français](security.fr.md) · [Deutsch](security.de.md)

## Clés

- `.env` n'est pas versionné, imprimé, ni collé dans les conversations ; il est injecté uniquement via des
  variables d'environnement.
- Les mots de passe des sources de données ont deux origines : la variable d'environnement `secret_ref`, ou un
  chiffré AES-256-GCM dans la console d'administration
  (clé maître `GUANXIANG_SECRET_KEY`). Le texte en clair n'est jamais stocké en base, exposé par une API ou inscrit
  dans l'audit.
- La clé du grand modèle n'est stockée que comme nom de variable d'environnement (par défaut `LLM_<CODE>_API_KEY`).
- Le texte en clair de l'API Key n'est renvoyé qu'une fois à l'émission ; seul le SHA-256 est stocké en base.

## Permissions

- Les permissions sont injectées uniquement côté serveur ; le SQL de l'appelant n'est jamais fiable.
- Sans identité valide → `WHERE 1=0` ; dimension à contrôle strict sans règle → résultat vide (fail-closed).
- Liste blanche des tables/colonnes, validation de l'AST SQL, exécution en lecture seule et audit : les quatre
  couches de défense sont identiques pour tous les pilotes.
- Les nœuds de l'arbre d'organisation sont étendus par fermeture ; si un nœud n'existe pas ou si l'extension est trop
  grande, la requête est refusée, sans ouverture silencieuse.

## Rapports

- Les rapports sont du contenu non fiable : le serveur les reconstruit selon une liste blanche et supprime toute la
  sous-arborescence des balises dangereuses.
- La coque du rapport utilise une CSP avec un nonce aléatoire, interdisant les ressources externes, les scripts
  inline et l'envoi de formulaires.
- Le frontend l'héberge dans un iframe `sandbox="allow-scripts"` (sans `allow-same-origin`).
- Les valeurs et les données des graphiques proviennent uniquement des lignes du résultat de requête ; le modèle ne
  recopie ni ne calcule de chiffres.
- La réponse du rapport inclut les en-têtes `Cache-Control: no-store`, `nosniff`, `no-referrer`, etc.

## Audit et erreurs

- Les opérations d'écriture d'administration sont consignées dans `sys_admin_audit_log` ; les requêtes dans
  `sys_audit_log`.
- Les réponses d'erreur incluent systématiquement un `detail` en chinois, un `error_code` et un `request_id`
  (`X-Request-Id`).
- Les messages d'erreur ne réaffichent ni les valeurs de la requête, ni le compte, ni l'hôte, ni la clé, ni la pile
  d'appels.

## Signalement de vulnérabilités

Voir [SECURITY.md](../SECURITY.md). Ne divulguez pas de détails de vulnérabilité ni de clé dans une issue publique.
