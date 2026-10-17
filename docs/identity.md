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
Les clients minimaux réels résident dans characters12 et codex13 : POST start
avec Origin/CSRF, state/verifier PKCE aléatoires dans SQLite locale privée,
cookie opaque host-only HttpOnly, callback consommé atomiquement avant échange,
JWT uniquement côté serveur, expiration locale et logout CSRF. Les pages métier
complètes restent characters09 et codex10 ; aucun domaine codex/characters
n'est implémenté artificiellement par hub03.

Sans session hub, GET authorize valide d'abord client/URI/PKCE puis redirige
vers `/login?next=…`. React reprend uniquement `/oauth/authorize` de même origine.
Le consentement utilise Referrer-Policy same-origin et form-action limité au
hub et à l'origine du callback enregistrée : les navigateurs exigent ce réglage
pour conserver Origin sur POST et autoriser la redirection SSO. Les callbacks
et réponses de redirection restent no-referrer et aucun JWT n'entre dans une URL.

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
