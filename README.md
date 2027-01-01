# rpg-hub

[![tests](https://github.com/julienyvenat/rpg-hub/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/julienyvenat/rpg-hub/actions/workflows/tests.yml) [![verifications](https://github.com/julienyvenat/rpg-hub/actions/workflows/verifications.yml/badge.svg?branch=main)](https://github.com/julienyvenat/rpg-hub/actions/workflows/verifications.yml)

Comptes, identité/SSO, campagnes, sessions et journal : FastAPI/SQLModel,
frontend React intégré, MCP HTTP `/mcp` et stdio.

Image construite et exécutée localement avec SQLite et PostgreSQL16 : frontend,
migrations, bootstrap, rotation, durcissement et persistance vérifiés par le
[smoke Docker reproductible](docs/docker-smoke.md). Aucun déploiement effectué ;
HTTPS/Traefik et raccordement aux services de production restent à valider par Julien.

## Préparer la production

Traefik doit déjà fournir HTTPS/certificats sur `websecure` et partager le réseau
externe `net-multimedia`. Configurer les DNS et conserver `HUB_DEVELOPMENT=false`
et l'inscription publique désactivée. Ce dépôt ne déploie pas Traefik.

```sh
cp -n .env.example .env
chmod 600 .env
# Adapter HUB_HOST, HUB_ORIGIN et les origines des services dans .env.
# HUB_HOST = hostname de HUB_ORIGIN, avec HTTPS valide.
```

Compose impose les chemins internes `/var/hub` et `/app/frontend`, utilisateur
UID/GID10001 (HUB_UID/HUB_GID configurables), rootfs readonly et volume `hub_data`.
Ce volume conserve les clés privées et, en variante SQLite, la base.
Le frontend est compilé par Node22 ; le runtime Python3.11 n'embarque pas Node.

## Construire, migrer et démarrer

PostgreSQL recommandé : générer un mot de passe URL-safe dans `.env` privé,
sans l'afficher. Cette commande ne remplace qu'une ligne vide du modèle :

```sh
python3 - <<'PY'
from pathlib import Path
import secrets
p = Path('.env')
s = p.read_text()
if '\nHUB_POSTGRES_PASSWORD=\n' not in '\n'+s:
    raise SystemExit('La ligne de mot de passe doit être vide')
p.write_text(s.replace('HUB_POSTGRES_PASSWORD=\n', 'HUB_POSTGRES_PASSWORD='+secrets.token_urlsafe(32)+'\n'))
p.chmod(0o600)
PY
compose_hub() { docker compose -f compose.yaml -f compose.postgres.yaml "$@"; }
compose_hub config --quiet
compose_hub build hub
compose_hub up -d --wait hub-db
compose_hub run --rm hub rpg-hub db-upgrade
compose_hub run --rm -it hub rpg-hub bootstrap-admin
compose_hub run --rm hub rpg-hub identity-rotate
compose_hub up -d --wait hub
```

Les autres comptes : `rpg-hub create-user` (idem). Voir `docs/accounts.md` pour
`HUB_TRUSTED_PROXIES` (IP client derrière Traefik) et `HUB_INVITATIONS_ENABLED`.
`HUB_PROVIDER_KEY_FILE` : clé maître Fernet (fichier 0600 hors base) des clés d'IA des membres, partagée avec
rpg-media ; voir `docs/ai-providers.md`.
`HUB_DEMO_UNIVERSE_REF` et `HUB_DEMO_SCENARIO_REF` : univers et scénario de démo du codex ; sans eux, l'assistant de l'hôte
masque l'option « démo » (`docs/onboarding.md`).
`HUB_DEMO_PREPARE` (`true` par défaut, `false` pour couper) : prépare l'univers de démo dans le codex au démarrage du hub,
en arrière-plan (`docs/campaigns.md`).
`HUB_SANTE_URL` et `HUB_SANTE_API_TOKEN` : collecteur de la page santé (voyant des membres, page admin `/admin/sante`) ;
sans eux, le voyant affiche « état inconnu » (`docs/health.md`).
L'admin saisit le mot de passe au terminal privé. `identity-rotate` crée la
première clé puis sert aux rotations explicites. PostgreSQL est sur un réseau
interne sans port publié ; sauvegarder `hub_postgres` **et** `hub_data`.
Les écritures v1 restent sérialisées par verrou transactionnel partagé.

Pour SQLite, définir `compose_hub() { docker compose -f compose.yaml "$@"; }`,
omettre la génération du mot de passe et la commande `up ... hub-db`, puis
exécuter les autres commandes. Une seule instance hub sur ce volume SQLite.

Mises à jour : sauvegarder, arrêter hub, reconstruire, exécuter `db-upgrade`,
puis `up -d --wait hub`. Le schéma Alembic baseline0001 est inclus dans le wheel.
Une ancienne base non versionnée est refusée : **après sauvegarde**, exécuter
`compose_hub run --rm hub rpg-hub db-upgrade --baseline-existing` uniquement
si son schéma est identique. Cette option vérifie le schéma et conserve les
lignes ; divergence refusée, migration dédiée nécessaire. Aucun downgrade
ou effacement automatique.

## Services requis et SSO

Régler les origines HTTPS fixes HUB_RULES_ORIGIN, HUB_CODEX_ORIGIN,
HUB_CHARACTERS_ORIGIN, HUB_TABLE_ORIGIN et HUB_GM_AGENTS_ORIGIN. Une panne/non-conformité requise
rend503/422 ; healthz ne prouve pas la disponibilité de ces fonctions externes.
État des dépôts locaux vérifié le 15 octobre 2026 ; leur présence locale ne
prouve ni leur déploiement ni leur compatibilité effective en production.

Le MJ d'une campagne IA peut choisir son modèle depuis la page campagne.
Le catalogue gratuit et le choix sont conservés par gm-agents ; le hub utilise
une origine fixe (`HUB_GM_AGENTS_ORIGIN`, HTTPS), un jeton utilisateur dédié à
l'audience `rpg-gm-agents` et les scopes `gm-agents:read` / `gm-agents:write`.
Les routes `GET/PUT /api/v1/campaigns/{uuid}/model` contrôlent le rôle MJ courant
et la protection CSRF avant tout appel sortant. Le PUT transmet `model_id`
(null pour le défaut serveur) et `expected_version` ; un conflit 409 recharge
le réglage courant. Ce choix concerne les prochains tours, sans clé personnelle
ni reconfiguration du serveur depuis le navigateur.

| Service | Prérequis réel |
|---|---|
| rules | API éditions disponible pour l'édition choisie |
| codex | Client SSO, API `/api/v1/universes/{slug}` et Studio `/studio` livrés localement ; tickets codex08 et codex10 `done` après revue |
| characters | Client SSO et API fiches présents localement ; pages métier partielles, ticket characters09 `blocked` sur les écrans avancés et intégrations restants |
| table | UI `/sessions/{uuid}` et contrôle membership à livrer dans les tâches table |
| gm-agents | Orchestration externe, tokens dédiés et allocation MJ ; aucun agent lancé implicitement |
| media | Facultatif pour hub ; configuration et déploiement propres au service |

Sur characters/codex, définir `<SERVICE>_DEVELOPMENT=false`, `<SERVICE>_UI_ORIGIN`
à l'origine publique locale, `<SERVICE>_HUB_ORIGIN` et `<SERVICE>_JWT_ISSUER` à
HUB_ORIGIN, `<SERVICE>_JWKS_URL` à `HUB_ORIGIN/.well-known/jwks.json`, où SERVICE
vaut CHARACTERS ou CODEX. Ne pas utiliser JWKS_FILE/issuer dev en production.
Chaque service conserve son volume privé et cookie host-only HttpOnly/Secure.

Enregistrer les callbacks exacts avec l'admin, en adaptant les deux URI avant
exécution. Aucun mot de passe/cookie n'entre dans les arguments :

```sh
compose_hub exec -it hub python -c '
from getpass import getpass
from rpg_hub.api.app import create_app
app = create_app()
cookie = None
try:
    user, cookie = app.state.accounts.login(input("Admin: "), getpass("Password: "), "local-provisioning")
    for name, uri in [("characters", "https://characters.jdr.yvenat.eu/auth/callback"), ("codex", "https://codex.jdr.yvenat.eu/auth/callback")]:
        app.state.issuer.register_ui(user.id, cookie, name, uri)
    print("SSO clients registered")
finally:
    if cookie:
        app.state.accounts.logout(cookie)
    app.state.accounts.close()
'
```

Les échanges PKCE restent backend ; aucun JWT navigateur/URL. Le Studio codex10
est livré et revu localement ; characters09 reste partiel malgré des revues PASS
limitées aux écrans livrés. Avant mise en production, valider déploiement, SSO
réel et contrats avec hub sur les origines configurées, notamment l’univers
codex et ses données. Enregistrer table après livraison de son client.
Pour les machines, utiliser l'API admin `/api/v1/admin/service-clients` avec
Origin/CSRF, grants par audience et allocations `campaign/<uuid>: gm` ; conserver
le secret retourné une fois hors Git/logs. `/api/v1/auth/service-token` s'appelle
backend uniquement. Tokens utilisateur15min/machine5min : l'exploitation doit
renouveler les fichiers de token stdio/media avant expiration. Ne jamais
transmettre un token rpg-hub à une autre audience ni afficher ces secrets.

## Contrôles à effectuer par Julien

```sh
compose_hub ps
compose_hub exec hub id
curl --fail http://127.0.0.1:8004/healthz
curl --fail https://hub.jdr.yvenat.eu/healthz
curl --fail https://hub.jdr.yvenat.eu/.well-known/jwks.json
curl --fail -I https://hub.jdr.yvenat.eu/login
```

Attendre healthy, vérifier UID non root, assets locaux, JWKS uniquement public,
cookie Secure/HttpOnly sans Domain, refus CSRF et SSO réel sur les deux hôtes.
Tester les fonctions métier seulement après disponibilité des fournisseurs.
Transmettre les résultats si une revue nécessite l'exécution Docker réelle.

## Sauvegarder et restaurer

Exemple PostgreSQL : arrêter hub pour sauvegarder base et clés cohérentes.

```sh
umask 077
mkdir -p backups
compose_hub stop hub
compose_hub exec -T hub-db pg_dump -U hub -d hub -Fc > backups/hub.dump
compose_hub run --rm --no-deps --entrypoint tar hub czf - -C /var hub > backups/hub-data.tar.gz
compose_hub up -d --wait hub
```

SQLite : omettre pg_dump et sauvegarder hub_data avec hub arrêté. Conserver les
archives dans une sauvegarde privée distincte ; ne pas exécuter `down -v`.
Restaurer sur une installation isolée, avec mêmes UID/GID et base PostgreSQL
vide, avant de remplacer une installation existante :

```sh
compose_hub stop hub
compose_hub run --rm --no-deps --entrypoint tar hub xzf - -C /var < backups/hub-data.tar.gz
compose_hub exec -T hub-db pg_restore --no-owner -U hub -d hub < backups/hub.dump
compose_hub run --rm hub rpg-hub db-upgrade
compose_hub up -d --wait hub
```

En SQLite, omettre pg_restore. Refaire les contrôles de lancement.

## Validation locale Docker

```sh
docker build --tag rpg-hub:smoke09 .
python3 scripts/docker-smoke.py --image rpg-hub:smoke09
```

Python3 standard et accès Docker requis. Le script télécharge `postgres:16-bookworm`
si nécessaire, utilise des noms uniques, des ports loopback aléatoires, puis supprime
ses conteneurs, volumes et réseau. Il conserve les images. Si le groupe Docker
vient d'être attribué : `sg docker -c 'python3 scripts/docker-smoke.py --image rpg-hub:smoke09'`.
Ne pas utiliser les volumes ou secrets de production pour ce contrôle.

## Identité et rpg-kit

Le hub **émet** les jetons (clés locales, `rpg_hub/identity/issuer.py`) et publie
le JWKS ; cette partie reste dans le hub. La **vérification** de ses propres jetons
vient de la bibliothèque partagée [rpg-kit](../rpg-kit/README.md) :
`rpg_kit.identity.verify_token`/`validate_claims` contre le JWKS local (aucun JWKS
distant), et les fichiers privés (jeton MCP stdio `RPG_TOKEN_FILE`, clés de
signature) sont lus par `rpg_kit.secrets`. Le hub garde ses dépendances FastAPI,
scopes, politiques métier, contrôle des claims de présence table
(`rpg_hub/identity/claims.py`), SSO, codes d'erreur et logs.

Changements de comportement (codes et messages clients inchangés) : vérification
plus stricte héritée de rpg-kit (en-têtes `jwk`/`x5c` refusés, `iss`/`aud`
comparés à l'identique, issuer `urn:rpg:dev:` refusé hors développement quelle
que soit la casse) ; fichiers privés stricts (propriétaire = utilisateur du
processus, dossier contenant sûr, chemin sans `.`/`..`, jeton ASCII). Un fichier
de clé ou de jeton qui ne respecte pas ces règles donne `issuer_unavailable` (503)
ou `unauthorized` (401), comme avant pour un fichier invalide.

La roue est vendue dans `vendor/` et épinglée par sha256 ; `rpg-kit` n'est
**jamais** déclaré dans les dépendances de `pyproject.toml` (nom libre sur PyPI :
risque de confusion de dépendances). Après `pip install -e`, installer la roue par
son chemin exact (ci-dessous) ; `tests/test_rpg_kit_origin.py` vérifie que la
distribution installée est exactement cette roue. Mise à jour :
`../rpg-kit/scripts/vendor.sh .` (nouvelle version de rpg-kit), puis reporter le
sha256 dans ce README, le Dockerfile et ce test.

## Tests sans Docker

```sh
python -m pip install -e '.[dev,integration]'
echo "1cba45d139ae7a4abb571dd66b20755260de1303f5260f0f0e3c799684e835b1  vendor/rpg_kit-0.1.1-py3-none-any.whl" | sha256sum -c -
python -m pip install --no-index --no-deps --force-reinstall vendor/rpg_kit-0.1.1-py3-none-any.whl
python -m pytest -q
HUB_TEST_POSTGRES_URL='postgresql+psycopg://utilisateur@127.0.0.1:5432/base_de_test' python -m pytest tests/test_postgres.py -q
npm ci --prefix frontend
npm run --prefix frontend build
npm run --prefix frontend test
```

Les tests PostgreSQL créent/suppriment des schémas dans une base de test dédiée,
jamais la production ; sans URL ils sont skip. E2E SSO : [identité](docs/identity.md).
Contrats : [spec](docs/spec-v1.md), [comptes](docs/accounts.md),
[campagnes](docs/campaigns.md), [assistant de l'hôte](docs/onboarding.md), [sessions](docs/sessions.md),
[journal](docs/journal.md), [frontend](docs/frontend.md), [MCP](docs/mcp.md).
