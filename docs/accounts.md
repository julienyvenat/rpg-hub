# Comptes et invitations

Installer `python3 -m venv .venv` puis `.venv/bin/python -m pip install -e '.[dev]'`.
Lancer `.venv/bin/rpg-hub serve`. Santé `/healthz`, API docs `/api/docs`.
`/healthz` (toujours 200) rend `status` (`degraded` si la base ne répond pas), `version` (`RPG_VERSION`,
argument de construction de l'image, `null` sinon), `started_at` et `dependencies.database` (`SELECT 1`,
résultat gardé 10 s). Avec l'en-tête `X-Sante-Token` égal à `RPG_SANTE_TOKEN` (vide = jamais), la réponse
ajoute `metrics` (`sessions` : parties en cours `[{session_id, name, last_seen}]`, nom tronqué à 100 caractères, cité
dans les alertes urgentes de la page santé, lot 4 ; `last_seen` = dernière présence d'un participant, relayée par le
battement de la table, ISO UTC ou `null` : rpg-media ne génère pas de musique pendant une partie où quelqu'un a été vu
récemment, CDC Musique générée en local, MG-3) et `/healthz/journaux?after=&limit=` rend les 5 000 dernières lignes de
log déjà filtrées, numérotées `seq`, sans les accès à `/healthz` (sinon 404). Contrat : rpg-platform
`docs/conventions-inter-services.md`, « Point de santé enrichi et collecte ».
Pour un navigateur local HTTP, activer explicitement `HUB_DEVELOPMENT=true`
et `HUB_ORIGIN=http://127.0.0.1:8000`. Le cookie de dev porte un autre nom ;
le cookie production reste `__Host-rpg-session`, Secure, HttpOnly, host-only.

Créer le premier administrateur via `.venv/bin/rpg-hub bootstrap-admin` :
username sur entrée standard, mot de passe et confirmation via getpass ;
aucun secret en argument ou sortie. Un second bootstrap est refusé.
Un terminal interactif privé est obligatoire ; la validation ne renvoie
jamais l'exception brute ni le mot de passe saisi.
Créer un compte utilisateur (rôle non admin) en ligne de commande :
`rpg-hub create-user` (mêmes garde-fous que `bootstrap-admin` : terminal privé,
mot de passe par getpass avec confirmation, erreur générique, refus d'un nom existant).
`HUB_INVITATIONS_ENABLED` (`true` par défaut, valeurs strictes `true`/`false`) :
à `false`, `/api/v1/auth/register` répond toujours 403 (`invitation_invalid`,
même avec un jeton émis avant) et `/api/v1/admin/account-invitations` répond 403 ;
les comptes ne naissent plus que de `bootstrap-admin` / `create-user`.

## Proxys de confiance (`HUB_TRUSTED_PROXIES`)

Derrière Traefik, sans configuration, toutes les requêtes semblent venir de l'IP
du proxy et les compteurs par IP (login, reset, register, service-token,
`/oauth/token`) deviennent globaux. `HUB_TRUSTED_PROXIES` : IP ou CIDR séparés
par des virgules (vide par défaut = en-têtes `X-Forwarded-*` ignorés ; `*`
refusé ; valeur invalide = échec au démarrage). Renseignée, uvicorn
(`proxy_headers` + `forwarded_allow_ips`) ne lit `X-Forwarded-For` que si
l'appel direct vient d'un proxy de confiance, et retient l'adresse la plus à
droite non fiable : des valeurs forgées en tête sont sans effet. Recommandé :
le sous-réseau docker du réseau Traefik (`docker network inspect proxy-rpg`,
ex. `172.18.0.0/16`), jamais une plage plus large, et le hub ne doit pas être
joignable sans passer par Traefik.

Risque résiduel : tant que la plage de confiance est un sous-réseau, tout
service de ce réseau peut forger `X-Forwarded-For` en appelant le hub
directement. Utiliser la plage la plus étroite possible : le /32 de Traefik
si son IP est fixée, jamais plus large que le réseau dédié au proxy. Les
CIDR avec bits d'hôte (ex. `172.18.0.5/16`) sont refusés au démarrage.
Si `HUB_TRUSTED_PROXIES` est vide hors dev, un avertissement est journalisé. `/oauth/token` ne compte que les échanges
refusés, par (client_id, IP) et par IP.

Inscription publique désactivée par défaut. L'administrateur connecté crée
une invitation avec Origin exact et X-CSRF-Token, et remet manuellement le
token à son destinataire. Pas d'envoi mail ni communication automatique.

Mots de passe 12–128 caractères, Argon2id (64 MiB, trois passes, quatre lanes).
Deux calculs de mot de passe simultanés au maximum dans un processus.
Usernames ASCII normalisés NFKC/casefold, 3–64 caractères alphanumériques,
point, tiret, underscore. Aucune migration AIGM effectuée ; vérification de
hashes bcrypt historiques éventuels relève d'une migration ultérieure.

Les cookies et tokens invitation/reset sont aléatoires 256 bits ; seul SHA-256
est conservé. Sessions huit heures ; invitations deux jours ; reset trente
minutes. CSRF dérivé par HMAC du cookie opaque avec contexte fixe, puis haché
en base ; `/auth/me` retrouve le CSRF sans stocker de secret réutilisable en
clair. Chaque mutation par cookie contrôle Origin et CSRF. Invitations/reset
administratifs revérifient la session et le compte sous le verrou transactionnel.

Une invitation n'est consommée qu'une fois, atomiquement avec la création du
compte. Le reset administratif exige un utilisateur courant admin, est rendu
une fois en réponse no-store ; un reset plus récent invalide les liens précédents.
La consommation d'un reset change le hash et révoque toutes les sessions.
`/auth/reset-requests` rend toujours accepted sans signaler l'existence du
compte et sans créer de lien public. Une désactivation de compte invalide ses
sessions et sa connexion. Toutes les erreurs sont génériques et corrélées.

Limites persistantes : dix tentatives par username/action et trente par
IP/action sur quinze minutes ; compteurs consommés atomiquement avant calcul
coûteux. L'adresse vient du pair HTTP, sans confiance automatique envers
X-Forwarded-For. Un reverse proxy nécessite une configuration de confiance
explicite à l'étape déploiement. Les compteurs périmés sont purgés à l'usage.

SQLite est l'implémentation locale à cette étape. Migrations et validation
PostgreSQL restent nécessaires avant déploiement (contrat de spec) ; aucune
bascule de données actuelle. JWT/JWKS/SSO appartiennent à la tâche 03, React
à 07 et MCP métier à 08. Les routes comptes possèdent déjà les sessions et
protections utilisées par ces futures intégrations.

Tests : `.venv/bin/python -m pytest -q`. Les fixtures créent uniquement des
comptes fictifs et des bases temporaires ; aucun compte réel n'est créé.
