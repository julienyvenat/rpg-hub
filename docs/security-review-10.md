# Revue sécurité finale ciblée — tâche 10

Date : 2026-10-13. Verdict : **PASS sur le périmètre revu**, sans déploiement.
Agent sécurité indépendant du coder et du reviewer fonctionnel.

La revue identité/SSO précédente reste applicable :
[preuve 03](security-review-03.md), commit `e014d6a`. Cette revue examine les
changements suivants et leurs chemins d'autorisation :

- `58b4302` : façade MCP HTTP/stdio et identité commune REST/MCP.
- `dcbb8fe` : migrations versionnées, PostgreSQL et packaging production.
- Documents de revue fonctionnelle `08fe558` et `e1daa4b` disponibles au dépôt.

Aucun défaut bloquant identifié dans les changements examinés. Aucun code,
statut de tâche ou Objectif global modifié par cet agent.

## Autorisations et secrets

REST et MCP utilisent `HubIdentity` pour la signature, l'audience `rpg-hub`, les
claims et l'état actuel du compte/client. Le scope est vérifié avant chaque
opération ; adhésion, exclusion et allocation courantes restent contrôlées dans
les services métier. Une machine doit disposer à la fois de son allocation
actuelle et du claim correspondant. Seules `gm-agents` et `table` peuvent ajouter
un événement machine au journal, avec `hub:append` et allocation MJ. Les mutations
REST par cookie conservent Origin/CSRF ; MCP HTTP exige Bearer même si un cookie
hub valide existe. Aucun outil admin, compte ou émission de token n'est exposé.

HTTP MCP borne le body à 256 KiB et active la protection DNS rebinding : Host
configuré/loopback et Origin hub autorisé. Le transport stdio relit le fichier
à chaque invocation ; ouverture sans suivi de symlink, refus des FIFO/fichiers
non réguliers et permissions publiques, lecture bornée à 16 KiB. Les erreurs
SDK sont normalisées et les logs utilisent des champs fermés ; les tokens,
arguments et textes de journal ne sont pas retournés dans les erreurs/logs.

## Migrations et concurrence

Baseline `0001` explicite et immuable, tables du hub uniquement, contraintes
uniques et clés étrangères conservées. Une base historique non versionnée est
refusée par défaut ; adoption uniquement explicite après comparaison du schéma.
Une divergence est refusée ; aucune suppression de données ou downgrade
silencieux. La migration et les écritures PostgreSQL partagent un verrou advisory
transactionnel ; SQLite utilise `BEGIN IMMEDIATE`. Les verrous restent actifs
jusqu'au commit/rollback, y compris entre processus distincts. Le verrou Python
sépare aussi les environnements Alembic concurrents d'un même processus.

La lecture métier des adhésions/allocations et l'ajout journal restent sous
transaction d'écriture ;
idempotence `(session_id,event_id)` et séquences `(session_id,sequence)` disposent
de contraintes SQL en complément. Les invitations consommées une seule fois et
les versions concurrentes sont validées sur PostgreSQL réel.

## Packaging et exploitation : revue statique

Dockerfile multi-stage avec runtime non root, frontend local compilé et sans
Node dans l'image finale. Compose hub : rootfs readonly, capabilities retirées,
`no-new-privileges`, volume de données persistant et port publié loopback.
Traefik cible le service sur `websecure` avec TLS ; PostgreSQL reste sur réseau
interne sans port publié. `.dockerignore` exclut `.env`, clés, tokens, bases,
backups et artefacts locaux. Aucun secret réel n'est fourni dans le modèle.

README : `.env` mode 0600, génération du mot de passe hors affichage,
bootstrap interactif, clé explicitement provisionnée, production sans mode dev
ni inscription ouverte, callbacks exacts et tokens par audience. Sauvegarde base
et clés avec hub arrêté, restauration isolée et conservation des volumes
prévues. CSP du frontend reste limitée à l'origine et aux assets locaux ; le
consentement SSO conserve les destinations validées dans la preuve 03.

**Aucune commande Docker, build, exécution de conteneur, sudo ou déploiement
n'a été réalisée.** Validation effective de l'image, PostgreSQL 16 conteneurisé,
Traefik/TLS et domaines publics à effectuer par Julien selon le README. Ces
contrôles d'exploitation ne sont pas couverts par ce PASS de code/configuration.

## Vérifications indépendantes exécutées

Environnement `/tmp/rpg-hub-ticket06-env`, serveur PostgreSQL de test local :

```sh
HUB_TEST_POSTGRES_URL=postgresql+psycopg://hubtest@127.0.0.1:55439/postgres \
python -m pytest tests/test_mcp.py tests/test_database.py tests/test_postgres.py -q
# 11 passed in 15.50s ; aucun skip
```

Ces tests ciblent identité/scopes REST-MCP, cookie seul refusé, Host/Origin,
allocation/grants/révocation, erreurs sans sentinelle, protocole stdio réel,
relecture du token, permissions/symlink/FIFO, idempotence et limites. Ils vérifient
également adoption legacy SQLite, refus de dérive, écritures et invitations
concurrentes PostgreSQL et filtrage des événements secrets après exclusion.

Suite adversariale supplémentaire hors dépôt
`/tmp/test_rpg_hub_security10.py` : **2 passed in 3.01s**.

- Quatre processus Python indépendants appliquent simultanément la migration
  au même schéma PostgreSQL temporaire : tous réussissent, exactement les tables
  attendues et version unique `0001` après migration.
- Base PostgreSQL historique avec compte et hash privé sentinelle plus table
  tierce : refus sans adoption explicite ; adoption puis migration répétée
  conservent exactement le hash et la ligne tierce, avec version `0001`.

Les schémas PostgreSQL temporaires ont été supprimés par les fixtures. Aucune
suite complète ni preuve SSO précédemment acquise n'a été répétée sans changement
pertinent. Ce document complète les revues fonctionnelles et la preuve 03.
