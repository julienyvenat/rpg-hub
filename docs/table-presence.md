# Grant humain de présence table

L'administrateur enregistre d'abord `table` (callback SSO existant), puis
`table-presence` avec `POST /api/v1/admin/ui-clients`, cookie humain administrateur,
Origin hub et X-CSRF-Token. Corps du second enregistrement :

```json
{"client_id":"table-presence","redirect_uri":"https://table.jdr.yvenat.eu/auth/presence/callback"}
```

Les deux callbacks doivent partager exactement scheme et autorité. Les URI sont
exactes, sans wildcard, query, fragment ou credentials. HTTPS obligatoire hors
loopback explicitement en développement. Aucun scope ni audience n'est fourni
par le navigateur : `table-presence` reçoit toujours `rpg-hub` / `hub:state`.
Les clients `table`, `characters` et `codex` conservent leur audience existante.

Le BFF table conserve son authentification `table` normale et un parcours séparé :

1. Créer côté serveur un verifier PKCE aléatoire et state aléatoire à usage unique,
   liés à la session locale, au sujet table actuel et au UUID hub choisi. Le
   navigateur est redirigé vers `GET /oauth/authorize` avec `client_id=table-presence`,
   `redirect_uri`, `code_challenge`, `code_challenge_method=S256`, `state`, et
   **`session_ref=session/<uuid>`**. Hub réutilise sa session humaine et son
   consentement avec protection CSRF. Le GET ne crée aucun code.
2. Le callback backend reçoit seulement code et state. Valider/consommer state
   avant tout échange. Ne jamais accepter une session_ref de retour navigateur :
   relire la liaison conservée dans la session serveur.
3. POST backend `/oauth/token` sans Origin avec JSON `client_id`, `redirect_uri`,
   `code`, `code_verifier`, **`session_ref` identique**. Les codes sont valables60s,
   atomiquement à usage unique, liés au cookie humain, client, URI et PKCE.
   L'échange revérifie compte, session hub ouverte et appartenance actuelle.
4. Vérifier signature JWKS, issuer configuré, aud `rpg-hub`, token_use `user`,
   scope exactement `["hub:state"]`, purpose `table_presence`, session_ref exacte,
   exp ; comparer **sub au sujet de la session SSO table existante**. Une
   différence détruit le parcours et le token, sans remplacer l'identité locale.
5. Garder le JWT exclusivement dans le stockage privé serveur. Appeler toutes
   les30s `PUT /api/v1/sessions/<uuid>/presence` avec Bearer et JSON
   `{"character_ref":"characters:character/<id>"}` pour un joueur, ou `{}` pour
   un MJ sans personnage. L'assignation doit correspondre au membre courant et
   à celle liée au grant. Le hub vérifie le personnage via son vrai service.

Aucun JWT, verifier, cookie hub ou refresh token n'est transmis au JS, HTML,
localStorage, URL, logs ou erreurs. Les réponses privées sont no-store. Le JWT
porte aussi `browser_ref` (empreinte serveur de session hub) et `character_ref`,
qui permettent la révocation au logout et le refus d'une réassignation. Il ne
permet ni lecture de contexte, ni journal, ni autre mutation hub, ni présence
d'une autre session. Les outils MCP le refusent également. Les JWT hub:state
ordinaires conservent leurs autorisations existantes ; aucune présence machine
n'est autorisée.

Le TTL maximal est900s ; aucun refresh/token exchange n'est ajouté. Avant
expiration, refaire le parcours humain PKCE ci-dessus. Le cookie hub vivant peut
éviter une ressaisie du mot de passe, mais le consentement, state, sujet et UUID
sont toujours revalidés. Un logout table détruit les deux JWT serveurs et leurs
parcours ; un logout hub révoque immédiatement ce grant au heartbeat suivant.
Le BFF ne doit ni prolonger exp ni utiliser un token machine en remplacement.

Erreurs JSON usuelles (code public dans error.code, précision dans error.details) :
401 unauthorized (JWT expiré/session hub révoquée/compte désactivé), 403 forbidden
(route/but/session/code/PKCE/URI incorrects), 404 not_found (session inaccessible
ou exclusion), 409 conflict / lobby_closed (session fermée), 422 validation_error /
character_assignment_required (assignation changée), 503 service_unavailable
(vérification de personnage impossible). Le BFF suspend la présence en échec,
retire ses secrets selon leur validité, et propose un nouveau SSO humain ; aucune
identité locale n'est remplacée sur mismatch.

Migration0002 ajoute `ssocode.session_ref` nullable, conserve les codes existants
et leur unicité. Les bases versionnées migrent automatiquement ; l'adoption
explicite d'une ancienne base reconnaît la baseline0001 et la structure courante.

Validation émetteur : `tests/test_table_presence.py` exerce vrai issuer, JWKS,
cookies humains, OAuth, deux sujets et deux sessions, heartbeat après95s sans
lobby, refus de routes, révocation et ancien SSO. Cela ne valide pas encore le
SSO navigateur table complet. Pour le scénario table10 à deux joueurs, créer deux
comptes/invitations et assignations via les vraies API hub/characters, puis ouvrir
deux contextes navigateur isolés. Chacun effectue son SSO table puis son parcours
présence pour le même UUID ; fermer les pages lobby hub, avancer95s ou attendre,
et vérifier via service/table que les deux participants restent actifs. Intervertir
les cookies hub au second parcours doit produire un mismatch côté BFF, sans
mutation du sujet local. Une exclusion ou fermeture doit arrêter le jeu au
prochain contrôle. Inspecter les réponses JS et stockages navigateur pour vérifier
l'absence de JWT. `tests/test_table_presence.py::test_browser_consent_exchange_binding_state_no_token_and_replay`
fournit le scénario HTTP consent/callback/backend reproductible sans faux token.
