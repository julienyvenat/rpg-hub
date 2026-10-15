# Revue indépendante runtime Docker — 15 octobre 2026

Verdict actuel : **PASS runtime local**, reviewer distinct du développeur.
Commit Dev `3bd2848acd87f7718d02ef9a81aaa36ed3854fab` relu avant validation.
Ce complément lève l'exemption Docker historique sur le périmètre local.

Relance indépendante complète :

```sh
sg docker -c 'python3 scripts/docker-smoke.py --image rpg-hub:smoke09'
```

- Image `sha256:2e090d6ed6ef1ba35fa584cee8cf29cc41c511daf24fb350545511e83177ef6b`.
- SQLite : **PASS**. PostgreSQL16 réel : **PASS**.
- Health Docker et HTTP, frontend/assets, migrations CLI, bootstrap interactif,
  UID10001 et rootfs readonly réellement vérifiés.
- Deux rotations, JWKS public et permissions clés privées ; login et attributs
  cookie, refus des routes privées sans session, données privées absentes logs.
- Conflits de version, idempotence et séquences journal concurrentes vérifiés
  dans les services core installés de l'image, avec fixture locale documentée.
- Compte/journal/clés conservés après restart et suppression/recréation du hub,
  et après restart/recréation du serveur PostgreSQL sur son volume conservé.
- Nettoyage des seuls conteneurs, volumes et réseau dédiés : **PASS**.
- `git show --format= --check 3bd2848` : **PASS**. Aucun défaut bloquant identifié.

Aucun code applicatif modifié par ce commit ; les validations applicatives
précédentes restent applicables sans répétition complète. Le smoke vérifie
auth/cookie et routes privées ; CSRF reste prouvé par les tests applicatifs
précédents, sans nouvelle revendication de test CSRF dans l'image.
Le build réel et les configurations Compose sont documentés dans
[docker-smoke.md](docker-smoke.md). Le reviewer a exécuté l'image identifiée,
sans prétendre une seconde construction indépendante.

Aucun Compose up, déploiement Traefik/HTTPS, fournisseur métier externe ni
publication effectué. Cookies Secure rejoués manuellement sur HTTP loopback :
ce contrôle ne prouve pas TLS/navigateur en production. Les tests utilisent
uniquement secrets et volumes éphémères dédiés. Les images restent disponibles.

Ticket09 done et Objectif auto-doc actualisé ; revue10 réévaluée séparément.

---

## Preuve historique du 13 octobre — revue statique sous exemption

# Revue indépendante — tâche09

Résultat : **PASS statique et documentaire**, le2026-10-13.
Commit Dev revu : `dcbb8fea7ed2898982bc013a959dbea1e03469bc`.
Reviewer distinct du développeur ; aucun défaut bloquant identifié.

Julien a explicitement confié le lancement Docker à ses propres soins et
a demandé les commandes de production dans README. Aucun build/run Docker,
déploiement, test Traefik ou image PostgreSQL16 exécuté par l'agent.
Cette exemption permet de valider le packaging sans revendiquer son runtime.

Dockerfile multiétapes frontend/Python, runtime nonroot, resources locales,
healthcheck et volume privé relus. Compose : rootfs readonly, caps retirées,
port loopback, réseau Traefik externe, PostgreSQL sans port publié sur réseau
interne, mot de passe externe requis. Context excludes secrets/bases/backups.
README fournit migration/démarrage, admin/rotation/JWKS, callbacks SSO,
prérequis externes, contrôles utilisateur et sauvegarde/restauration.

Support SQLite/PostgreSQL et migration baseline0001 relus : adoption ancienne
base explicite après sauvegarde, divergence refusée, lignes conservées,
verrou transactionnel PG partagé pour conserver sérialisation v1 et contraintes
uniques journal. Migration limitée aux tableshub et incluse dans le wheel.

Validation indépendante horsDocker :

- Suite complète avec HUB_TEST_POSTGRES_URL local :62 PASS en77,60s, zéro skip.
- MigrationsSQLite et PostgreSQL réel :5 PASS en5,18s.
- PostgreSQL14.24 local : versions sessions concurrentes, séquences et
  déduplication journal, visibilité/exclusion, invitations consommées une fois.
- `uv build --wheel` et contenu migrations du wheel :PASS.
- YAML Compose et flags/réseaux/secretbindings :PASS.
- Frontend construit dans copie source sans fichiers exclus par dockerignore :PASS.
- Sept blocs shell du README vérifiés par bash-n :PASS.
- `git show --format= --check dcbb8fe` :PASS.

Le serveur PG de test était loopback55439, sansDocker ni installation système.
Les modifications préexistantes des dépôts frères restent intactes.
Ticket09 done et Objectif updated/Historique/Dernier état connu actualisés,
avec définitionfini adaptée à l'exemptionDocker ; revuefinale10 restante.
