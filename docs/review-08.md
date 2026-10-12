# Revue indépendante — tâche 08

Résultat : **PASS**, le2026-10-12. Reviewer distinct du développeur.
Commit Dev revu : `58b4302221806866492c3f7814740ee5a383512a`.
Aucun défaut bloquant identifié.

Les trois outils get_campaign, get_session_context et append_log utilisent
la même identité, le même domaine et les mêmes projections que REST.
HTTP exige Bearer rpg-hub ; stdio relit RPG_TOKEN_FILE privé à chaque appel.
Lifecycle SDK, transport HTTP à/mcp sans redirection, erreurs structurées,
limites et logs stderr corrélés relus. Aucun outil admin/token/reset exposé.

Validation exécutée indépendamment :

- `/tmp/rpg-hub-ticket06-env/bin/python -m pytest -q tests/test_mcp.py` :
  6 PASS en13,69s, incluant vrai protocole ClientSession stdio.
- Même environnement, suite complète :57 PASS en99,56s.
- `git show --format= --check 58b4302` :PASS.
- Sondes hors dépôt : appel anonyme refusé unauthorized, langue invalide
  refusée validation_error sans sentinelle privée ; discovery3outils,
  uniquement schémas et descriptions sans données de campagne.

Les tests couvrent équivalence REST/MCP, séquences/idempotence/conflit,
isolation sessions/campagnes, scopes et refus cookie seul, exclusion utilisateur,
retrait allocation/grants et révocation machine, paramètres extra-forbid,
Host/Origin et limite body, permissions/symlink/FIFO des fichiers de token,
corrélation UUID et absence de données privées dans erreurs/logs.
Le refactor identité/projections et la validation query REST passent la suite
complète incluant les intégrations SSO et consumers précédemment livrés.

Ticket08 done ; Objectif updated/Historique/Dernier état connu actualisés par
reviewer dans mémoire externalisée. Docker09 et revue finale10 restent à faire.
