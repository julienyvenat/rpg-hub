# Identité de production et SSO

Provisionnement local explicite : `rpg-hub identity-rotate` crée une première
clé ou effectue une rotation. Aucun matériel secret n'est créé au démarrage.
PKCS8 RSA 2048 bits, fichiers mode600 et dossier700 dans identity-private,
hors Git et hors routes publiques. Sauvegarder séparément avec accès restreint.
Anciennes clés publiques conservées 20 minutes ; au plus8 clés simultanées,
rotation trop fréquente refusée. Pas de retrait automatique des clés privées
historiques ; la rétention et leur destruction relèvent de l'exploitation.
JWKS public /.well-known/jwks.json : jamais de composant RSA privé.
Clés privées relues par `rpg_kit.secrets.read_private_file` : fichier régulier
600/400 appartenant à l'utilisateur du processus, dans un dossier lui appartenant
non modifiable par d'autres (sinon `issuer_unavailable`, 503 inchangé).

Vérification des jetons du hub (REST, MCP, présence) : `rpg_kit.identity.verify_token`
contre le JWKS local (aucun JWKS distant), puis contrôle des claims de présence
table propres au hub (`rpg_hub/identity/claims.py`). L'émission et la publication
du JWKS restent dans le hub ; le JWKS publié est accepté tel quel par
`rpg_kit.jwks` (document entier : `kid` chaînes distinctes, aucune partie privée).

POST /api/v1/auth/token : session hub, Origin exact et X-CSRF-Token ; audience
unique demandée, identité issue du compte courant. Durée15min, typ at+jwt,
RS256, UUID jti, scopes audience uniquement. Autorisations d'accès restent
contrôlées par chaque destination, aucun privilège de campagne via admin.
Le fournisseur d’appartenances lit les campagnes actives du ticket04 ; aucune
campagne déclarée par le client ne peut être incorporée aux claims.

Admin connecté crée/renouvelle clients via POST /api/v1/admin/service-clients
avec service connu, grants par audience, campagnes gm autorisées et booléen
global_membership. Secret aléatoire256bits retourné une seule fois, hash SHA256
stocké. Jetons POST /api/v1/auth/service-token : secret backend, scope demandé
sous-ensemble enregistré, TTL5min, sub service/<nom>, roles[service]. Requête
avec Origin navigateur refusée. Client désactivé/secret renouvelé bloque les
nouvelles émissions ; contrôles membership04 invalident ses actions en cours.

Admin enregistre UI characters/codex/table via /api/v1/admin/ui-clients :
URI HTTPS exacte, pas wildcard, query ni fragment, audience fermée. HTTP
loopback seulement si hub développement explicite. GET /oauth/authorize
valide session/client/URI/PKCE et affiche confirmation ; aucune écriture GET.
POST confirmation avec Origin et CSRF lié à la session crée code opaque60s et
redirection303 URI exacte + code + state. Variante JSON POST /oauth/authorize
avec même contrôle Origin/X-CSRF-Token. State aléatoire >=32char, PKCE S256.
Échange backend POST /oauth/token : client/URI/code/verifier, sans Origin de
navigateur. Consommation atomique unique, appartenance relue à émission,
révocation session/désactivation compte/expiration empêchent l'échange.
Aucun token d'accès dans l'URL ou navigateur ; pas de refresh token.

Le client UI doit lier state/verifier à sa propre session serveur et consommer
le callback une seule fois. L'intégration UI complète est suivie dans les
tickets UI09 characters, UI10 codex et les tickets UI table ; l'émetteur seul ne
prouve pas un SSO bout en bout entre interfaces. Les clients backend minimaux characters12/codex13 sont livrés et validés dans
hub03 ; les pages métier complètes demeurent dans leurs tickets UI. Services media/characters attendent issuer et URL JWKS
hub par défaut ; mode dev doit être désactivé lors de la bascule réelle.

Erreurs/logs : enveloppe commune sans jeton, mot de passe, clé ou exception
amont. En-têtes no-store sur réponses privées et de jetons. Bootstrap admin
reste interactif ; aucun compte/secret réel provisionné dans cette tâche.

## Bascule et client local SSO validés

Le fournisseur d'appartenances est branché depuis hub04. Les tokens utilisateurs
émis et échangés reflètent les adhésions actives au moment de l'émission.
Les clients réels résident dans characters12 et codex13 : entrée automatique
GET auth/login et entrée manuelle POST start Origin/CSRF, state/verifier PKCE
aléatoires dans SQLite locale privée,
cookie opaque host-only HttpOnly, callback consommé atomiquement avant échange,
JWT uniquement côté serveur, expiration locale et logout CSRF. Les pages métier
complètes restent characters09 et codex10 ; aucun domaine codex/characters
n'est implémenté artificiellement par hub03.

Sans session hub, GET authorize valide d'abord client/URI/PKCE puis redirige
vers `/login?next=…`. React reprend uniquement `/oauth/authorize` de même origine.
Pour les quatre clients UI enregistrés actifs (`characters`, `codex`, `table`,
`table-presence`), GET authorize émet désormais le code puis redirige sans page
« Continuer ». Callback exact, cookie Hub, PKCE/state à usage unique et contrôles
du compte restent obligatoires. Il ne crée jamais de participation à une partie :
l’intention demeure le POST Table Origin/CSRF après clic Rejoindre. Les redirections
et callbacks sont no-store/no-referrer ; aucun JWT n’entre dans une URL.
L’ancienne route POST de confirmation conserve ses contrôles Origin/CSRF.


Preuves : `tests/test_identity_integration.py` utilise le vrai issuer/JWKS hub,
les véritables clients backend et validateurs media/characters en mode production,
rotation avec clés précédentes, mauvais issuer/dev/audience, callback/rejeu,
state/PKCE/URI/expiration/logout et contrôle membership media réel après exclusion,
retrait d'allocation et révocation de client machine. Le transport HTTP relie les
ASGI locales sans réseau externe ; aucune clé de dev n'est utilisée comme preuve.
Les consommateurs conservent leurs configurations production hub/JWKS par défaut.

`npm run --prefix frontend test:e2e:sso` démarre hub, characters et codex sur
8765/8766/8767 et prouve la navigation navigateur vers les deux services, échanges
backend et JWKS via HTTP réel loopback explicitement en développement, cookies
locaux distincts, déconnexion locale/reconnexion hub et absence de JWT dans le
navigateur. Installer l'extra Python `.[integration]` et disposer des dépôts
frères. Les tests intégration Python sont ignorés si ces dépôts manquent.

## Enregistrer les clients après un déploiement

Un hub neuf n'a aucun client : `GET /oauth/authorize` répond `403 invalid_client`
et aucun service machine ne peut obtenir de jeton. Deux commandes d'opérateur
(l'accès au conteneur vaut autorité, comme `bootstrap-admin`) évitent l'API admin
(cookie + CSRF). Elles réutilisent exactement les validations des routes admin
(`Issuer.provision_ui` / `provision_service`), sont idempotentes, et n'affichent
ni ne journalisent jamais un secret. Prérequis : `identity-rotate` fait,
`bootstrap-admin` n'est pas nécessaire. Notation : `HUB=<projet>-rpg-hub-1`.

### Clients UI (navigateur)

URI exactes, HTTPS, sans wildcard/query/fragment ; `table-presence` doit avoir
la même origine que `table` donc se déclare après lui. Callbacks lus dans
`rpg-characters/.../core/sso.py`, `rpg-codex/.../core/sso.py` (`<origine>/auth/callback`)
`rpg-rules/rpg_rules/web/sso.py` (`<origine>/auth/callback`, page du gardien des règles)
et `rpg-table/rpg_table/browser.py` (`/auth/callback`, `/auth/presence/callback`).

```
docker exec $HUB rpg-hub register-ui-client characters https://characters.jdr.yvenat.eu/auth/callback
docker exec $HUB rpg-hub register-ui-client codex https://codex.jdr.yvenat.eu/auth/callback
docker exec $HUB rpg-hub register-ui-client rules https://rules.jdr.yvenat.eu/auth/callback
docker exec $HUB rpg-hub register-ui-client table https://table.jdr.yvenat.eu/auth/callback
docker exec $HUB rpg-hub register-ui-client table-presence https://table.jdr.yvenat.eu/auth/presence/callback
```

Rejouer la commande met à jour l'URI et réactive le client. Si un service utilise
une origine autre (`CHARACTERS_UI_ORIGIN`, `CODEX_UI_ORIGIN`, `TABLE_UI_ORIGIN`),
enregistrer cette origine.

### Clients machine

`register-service-client <service> --grants <JSON|fichier> [--campaigns campaign/<uuid> ...]
[--global-membership] [--all-campaigns] [--secret-file <chemin>] [--rotate]`.

- **Création** (client inconnu) : `--secret-file` obligatoire. Le secret (256 bits) est écrit
  dans le fichier (mode 600, création exclusive) ; fichier existant : refus sauf `--rotate`.
- **Mise à jour** (client déjà enregistré, sans `--rotate`) : grants, `--campaigns`,
  `--global-membership` et `--all-campaigns` sont remplacés par les valeurs de la commande
  (rejouer la définition complète : un flag omis repasse à faux) ; le secret n'est **pas**
  touché, donc rien à redistribuer, et aucun `--secret-file` n'est demandé (il est même
  refusé, pour qu'un chemin différent ne puisse plus faire tourner le secret en silence).
  Un client révoqué se réenregistre uniquement avec `--rotate --secret-file`.
- **Rotation** : `--rotate` avec `--secret-file` est la seule façon de renouveler le
  secret (l'ancien cesse de fonctionner ; redistribution nécessaire).

Écrire dans le tmpfs du conteneur puis le lire vers l'hôte avec `docker exec … cat`
redirigé (`docker cp` ne lit pas les montages tmpfs). Procédure recommandée pour
gm-agents, table, media, codex et characters : `--global-membership --all-campaigns`
avec leurs grants (voir plus bas pourquoi) :

```
docker exec $HUB rpg-hub register-service-client table --secret-file /tmp/table.secret \
  --global-membership --all-campaigns \
  --grants '{"rpg-hub":["hub:read","hub:membership","hub:append"],"rpg-media":["media:read"],"rpg-characters":["characters:read"],"rpg-codex":["codex:read","codex:write","codex:reveal"],"rpg-rules":["rules:read"],"rpg-gm-agents":["gm-agents:run"]}'
(umask 077; docker exec $HUB cat /tmp/table.secret > /chemin/prive/table-hub.secret) && docker exec $HUB rm /tmp/table.secret
sudo chown $TABLE_UID /chemin/prive/table-hub.secret   # le service lit son fichier (mode 600)

docker exec $HUB rpg-hub register-service-client gm-agents --secret-file /tmp/gm-agents.secret \
  --global-membership --all-campaigns \
  --grants '{"rpg-hub":["hub:read","hub:membership","hub:append"],"rpg-rules":["rules:read","rules:write"],"rpg-characters":["characters:read","characters:state"],"rpg-codex":["codex:read","codex:write","codex:prepare"],"rpg-media":["media:read","media:generate","media:prepare"],"rpg-table":["table:read","table:state","table:write"]}'
# puis copier le secret vers GM_AGENTS_HUB_SECRET (.env) et supprimer /tmp/gm-agents.secret

docker exec $HUB rpg-hub register-service-client media --secret-file /tmp/media.secret \
  --global-membership --all-campaigns --grants '{"rpg-hub":["hub:membership"]}'

docker exec $HUB rpg-hub register-service-client codex --secret-file /tmp/codex.secret \
  --global-membership --all-campaigns --grants '{"rpg-hub":["hub:membership"],"rpg-media":["media:read","media:prepare"]}'

docker exec $HUB rpg-hub register-service-client characters --secret-file /tmp/characters.secret \
  --global-membership --all-campaigns \
  --grants '{"rpg-hub":["hub:membership","hub:read"],"rpg-codex":["codex:read"],"rpg-media":["media:read","media:generate"]}'
# characters : les audiences codex/media sont celles que ses fichiers jeton CODEX/MEDIA demandent réellement.
# media:generate permet à characters de dépenser si le budget media est > 0.
```

Changer ensuite un client sans toucher à son secret (ex. ajouter `--all-campaigns` à un
client déjà déployé) : rejouer la commande **sans** `--secret-file` ni `--rotate` :

```
docker exec $HUB rpg-hub register-service-client codex --global-membership --all-campaigns \
  --grants '{"rpg-hub":["hub:membership"]}'      # « Service client updated: codex (secret unchanged) »
```

Chaque enregistrement est journalisé (événement `service_client_registered` : client, voie
`cli`/`admin`, création, secret renouvelé, `all_campaigns`, `global_membership`, nombre de
campagnes ; jamais le secret). L'API admin `POST /api/v1/admin/service-clients` accepte le même
champ `all_campaigns` (booléen, défaut `false` ; admin + CSRF) mais renouvelle toujours le
secret et le renvoie, contrairement à la mise à jour CLI sans `--rotate`.

Grants retenus (déduits des demandes réelles de chaque service) :

- **table** (`rpg-table/rpg_table/hub.py`, `sources.py`, `agent_client.py`) : hub `read`,
  `membership`, `append` (membres, journal) ; `media/characters/codex/rules:read`
  (lectures de sources) ; `gm-agents:run` (relais d'actions).
- **gm-agents** (`mcp_clients/registry.py`, `auth.py`, `table_bridge.py`, `table_dice.py`) :
  hub `read`, `membership`, `append` (mémoire de campagne : `record_memory`) ; `rules:read|write` (proposer des traductions, lot 7) ; `characters:read|state` ; `codex:read|write|prepare` (`prepare` : agent de préparation du scénario, file du
  Studio de tous les univers ; scope réservé aux services, jamais émis à un humain ni à un client d'interface) ;
  `media:read|generate` ; `table:read|state|write`. `characters:grant` n'est pas demandé
  par le code : non accordé (principe du moindre privilège).
- **media** (`core/membership.py`) : uniquement `hub:membership` (contrôle d'appartenance
  courante, avec et sans campagne, d'où `--global-membership`). media lit un jeton déjà
  émis dans `hub.token` et n'utilise pas le secret : ce secret sert à l'émission du jeton
  par l'opérateur, aucune commande n'automatise encore ce renouvellement (TTL 5 min).

### Allocation par campagne et `--all-campaigns`

Un contrôle `identity/check` ou une lecture de campagne portant un `campaign_ref` n'est
accepté pour un client machine que s'il est « alloué gm » sur cette campagne :

- soit par la liste `--campaigns` (rôle gm uniquement ; le jeton doit aussi porter la
  campagne, donc un jeton émis avant l'allocation reste refusé) ;
- soit par `--all-campaigns` (champ `all_campaigns`, défaut faux) : le client est alloué
  gm sur toute campagne, existante ou **créée plus tard**, sans renouveler les secrets à
  chaque campagne. L'état courant du client en base fait foi.

`--global-membership` est un droit distinct : il autorise seulement les contrôles `identity/check`
**sans** `campaign_ref` (« ce compte est-il actif ? »). Il ne couvre aucune campagne ;
sans `--campaigns` ni `--all-campaigns`, tout contrôle avec `campaign_ref` répond 403
`forbidden` (codex, media, characters, gm-agents, table passent alors en 503/hub_unavailable).

`--all-campaigns` n'ajoute rien d'autre : mêmes grants, mêmes audiences, mêmes scopes que la
définition du client (jamais plus) ; aucun droit utilisateur ; le client ne peut ni agir en tant
qu'utilisateur ni élever un rôle humain (ses jetons restent `token_use=service`, `roles=[service]`).
Son rôle est « gm de service », identique à l'allocation par campagne. Un client sans le flag se
comporte exactement comme avant ; il n'existe pas de wildcard implicite. Conséquence à accepter
consciemment : un client compromis avec `--all-campaigns` voit **toutes** les campagnes dans la
limite de ses scopes : `hub:read` ouvre, sur toutes les campagnes, la lecture des campagnes et
des membres, des séances, de la route d'engagement d'une fiche et du **journal, y compris les
entrées réservées au MJ (`gm`) et au propriétaire (`owner`), et son export** ; `hub:membership`
permet les contrôles d'appartenance de n'importe quel utilisateur ; `hub:append` permet d'écrire
dans le journal de **n'importe quelle** campagne. Le rayon d'un secret compromis est donc global.
N'accorder le flag qu'aux services de confiance listés ci-dessus, limiter leurs grants au strict
nécessaire, et rappeler que revenir en arrière sur l'image du hub après la migration 0003
exige une restauration de sauvegarde (la révision `0003` est inconnue des anciennes images :
`db-upgrade` échouerait).

### Instantané des campagnes dans les jetons machine

Avec `--all-campaigns`, chaque émission embarque les campagnes existantes avec rôle gm, sans modifier la définition persistée du client. Une campagne créée après émission apparaît au prochain jeton (TTL300s, renouvellement automatique). Les contrôles courants du hub restent requis et peuvent refuser un ancien jeton après retrait de droits. Aucun scope ni audience supplémentaire. Un JWT dépassant la limite commune de16384caractères est refusé503 (`token_too_large`), sans troncature de campagnes.
