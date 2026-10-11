# rpg-hub — contrat v1

## Périmètre et décisions

Hub gère comptes, invitations, identité/SSO, campagnes, sessions et journal.
Frontend **React 19 + TypeScript + Vite + Tailwind**, backend **FastAPI + SQLModel**.
Les contrats [conventions](../../docs/conventions-inter-services.md) et
[identité](../../docs/identity-v1.md) sont normatifs. Dépôt local indépendant,
aucun remote ni push à cette étape.

Reprise AIGM : `auth/`, `User`, `GameSession`, `SessionParticipants`,
`ChatMessage`, pages Login/Register/Dashboard/Home. Les mots de passe seront
hachés Argon2id ; des comptes importés bcrypt pourront être vérifiés puis
rehachés après connexion. Les anciennes sessions JWT/localStorage ne sont
pas reprises ; les identifiants de comptes peuvent être mappés lors d'une
migration ultérieure explicite. L'inscription publique reste désactivée par
défaut ; les invitations à usage unique permettent l'accès.

Les entités d'univers restent codex, les fiches restent characters, le
plateau, les jets et combat restent table, l'orchestration IA reste gm-agents,
les fichiers restent media, et les règles restent rules. Hub conserve des
références externes, aucune table métier partagée ni copie du catalogue SRD.

Stockage v1 : SQLite local pour développement/tests, PostgreSQL via URL
SQLAlchemy pour déploiement plateforme. Migrations versionnées, contraintes
identiques et tests d'intégration PostgreSQL avant déploiement. UTC et clés
stables `user/<uuid>`, `campaign/<uuid>`, `session/<uuid>`, `log/<uuid>`.
Les références inter-services portent leur service, par exemple
`codex:universe/<slug>` ou `characters:character/<uuid>` ; une référence rules
comprend `edition_id`. Dans les JWT, les clés de campagnes sont les identifiants
locaux `campaign/<uuid>`, conformément au contrat identité.

## Modèle de données

| Entité | Champs et contraintes |
|---|---|
| User | id, username unique normalisé, password_hash, active, global_role user/admin, created_at ; aucun mot de passe en clair |
| BrowserSession | hash du cookie aléatoire, user_id, expires_at, revoked_at, hash CSRF ; serveur uniquement |
| AccountInvitation | hash du token, auteur admin, expires_at, used_at ; usage atomique unique |
| PasswordReset | hash du token, user_id, expires_at, used_at ; révocation sessions lors de consommation |
| SigningKey | kid, algorithme RS256, chemin privé hors données publiques, dates activation/retrait ; clé >=2048 bits |
| SSOCode | hash du code, client_id, redirect_uri exacte, challenge S256, user_id, expires_at (60 s), used_at |
| ServiceClient | service connu, hash du secret, active, audiences/scopes/campagnes autorisés ; aucune délégation utilisateur |
| Campaign | id, owner_id, noms FR/EN, universe_ref, rules_ref+edition_id, gm_type ai/human, gm_user_id, version |
| Membership | campaign_id+user_id unique, rôle gm/player, active ; propriétaire = MJ actif, pas de transfert en v1 |
| CampaignInvitation | hash token, campaign_id, rôle player, expirations/usage ; invitant MJ ; accepte un utilisateur connecté |
| Session | id, campaign_id, noms FR/EN, scheduled_at, état planned/open/running/closed, voice_enabled false, version |
| SessionParticipant | session_id+user_id unique, character_ref facultative, présence last_seen ; membre actif obligatoire |
| LogEntry | id, session_id, sequence monotone, event_id unique par session, sender_ref, type, texte, données bornées, visibilité public/gm/owner, owner_sub facultatif, created_at |

La création de campagne établit son propriétaire comme MJ. Une campagne IA
conserve ce MJ humain administrateur ; les agents machine ne deviennent pas
propriétaires. Les rôles globaux admin gèrent comptes et clients, sans accès
automatique aux données de campagne. Une exclusion désactive Membership et
SessionParticipant immédiatement, sans supprimer le journal historique.
Le MJ ne peut se retirer ni s'exclure tant qu'il possède la campagne.

Choisir un personnage exige validation characters de son propriétaire et de
son appartenance à la campagne ; univers et édition de règles doivent être
compatibles. Indisponibilité du service requis = 503, aucune validation
silencieuse. Tout PATCH versionné exige la version attendue ; conflit = 409.

## Identité et contrôles

Connexion hub : session serveur opaque `__Host-rpg-session`, Secure, HttpOnly,
SameSite=Lax, Path=/, sans Domain. React charge `/auth/me` avec credentials de
même origine ; aucun JWT ni secret dans localStorage/sessionStorage. Actions
par cookie : Origin exact et token CSRF lié à la session. GET n'écrit pas.
Inscription et acceptation d'invitation sont atomiques ; token haché en base,
jamais listé ni journalisé. Connexion et demandes reset limitées par identifiant
normalisé et IP (proxies explicitement approuvés), réponses génériques ; reset
consommé une seule fois, toutes les sessions révoquées.

En v1, reset par invitation administrative : l'administrateur authentifié
crée un lien remis manuellement à l'utilisateur ; aucune intégration mail ni
message automatique. Les réponses publiques n'indiquent pas si un compte existe.
Le premier admin est créé via commande locale explicite, mot de passe lu sur
entrée privée, jamais argument/log ; aucun admin ou mot de passe par défaut.

JWT RS256 `typ=at+jwt`, issuer hub configuré, audience unique par service,
claims stricts et UUID jti du contrat identité ; 15 min utilisateurs / 5 min
machines. JWKS public à `/.well-known/jwks.json`. Rotation : signer avec nouveau
kid et conserver la clé publique ancienne jusqu'à expiration maximale + marge
d'horloge ; ne publier aucune clé privée. Secrets service fournis par fichiers
privés/env, hash en base, clients/scopes/audiences/campagnes enregistrés.

SSO UI characters/codex : redirection `/oauth/authorize`, code unique 60 s,
PKCE S256 et échange backend `/oauth/token`. Liste fermée de clients/URI exactes,
state et PKCE liés à la session locale du client ; pas de wildcard/redirection
libre. Le hub émet selon les appartenances actuelles, pas des rôles fournis par
le demandeur. Chaque UI possède son cookie host-only propre. Logout local
révoque sa session ; logout global révoque celle du hub ; JWT existants peuvent
rester valides jusqu'à expiration. Pas de refresh JWT en v1.

Chaque route protégée vérifie JWT audience rpg-hub et scope exact, ou session
hub pour React, puis les droits actuels en base. Scopes hub : `hub:read`,
`hub:write`, `hub:state`, `hub:append`, `hub:membership`, `hub:admin` ; aucune
portée seule ne confère un rôle. Les mutations et lectures de campagnes
vérifient Membership actuel, y compris après révocation d'un ancien JWT.

Contrôle inter-services pour media/characters/table/gm-agents :
`GET /api/v1/identity/check?subject=user/<uuid>&campaign_ref=campaign/<uuid>`.
Authentifier le client avec un JWT machine audience rpg-hub,
`hub:membership`, sub service enregistré et campagne explicitement autorisée.
Retour minimal `{subject,campaign_ref,active,role}` ; compte désactivé ou membre
exclu donne active=false et role=null. Sans campagne, vérifier uniquement un
compte actif, via client explicitement autorisé à cette opération globale.
Pour une cible machine, vérifier son enregistrement actif et l'allocation de
campagne/scopes dans ServiceClient ; rôle gm seulement si explicitement alloué.
Aucun client ne peut lister les membres avec ce contrôle, ni obtenir d'email,
de secrets ou JWT. Clients révoqués refusés ; panne hub = refus du demandeur.

## API REST et façades

Base `/api/v1`, `/healthz`, docs `/api/docs`, OpenAPI `/api/openapi.json`.
Listes `{items,total,limit,offset}` ; limit 1–200 défaut 50, offset >=0,
lang en/fr défaut en. Noms et textes libres conservés FR/EN sans traduction
inventée. Identifiant UUID validé avant lookup ; route inaccessible = 404.
Erreurs communes `{error:{code,message,details:[]},request_id}` et statut
401/403/404/409/422/429/503 ; détails sans corps fournisseur, token ni mot de
passe. Logs JSON UTC stderr, request_id UUID HTTP et chaque appel stdio,
aucun contenu de journal ni secret ; appels entre services corrélés.

| Routes | Droits et résultat |
|---|---|
| POST /auth/register | invitation compte obligatoire si inscription désactivée ; données bornées, consommation atomique |
| POST /auth/login, POST /auth/logout, GET /auth/me | session cookie et contrôle CSRF/Origin selon mutation ; utilisateur public minimal |
| POST /auth/logout-all | utilisateur courant, révoque ses sessions hub |
| POST /auth/reset-requests | réponse générique, aucune émission/communication de lien public |
| POST /auth/reset | token privé valide à usage unique + nouveau mot de passe, révoque sessions |
| POST /admin/account-invitations, POST /admin/password-resets | admin humain et hub:admin ; token rendu une fois, réponse no-store |
| POST /auth/access-token | cookie+CSRF : audience enregistrée et scopes sous-ensemble des droits actuels ; réponse no-store |
| POST /auth/service-token | secret machine et allocation enregistrée ; audience/scopes autorisés ; réponse no-store |
| GET /identity/check | client machine et hub:membership, contrôle minimal défini ci-dessus |
| GET, POST /campaigns ; GET, PATCH /campaigns/{uuid} | liste filtrée par membre ; créer = humain actif ; modifier = MJ ; hub:read/write |
| POST /campaigns/{uuid}/invitations | MJ actif, rôle player, jeton rendu une fois ; hub:write |
| POST /campaign-invitations/accept | utilisateur courant, jeton unique ; hub:write |
| GET /campaigns/{uuid}/members ; DELETE /campaigns/{uuid}/members/{user_uuid} | membre peut lire roster minimal ; départ soi ou exclusion MJ ; hub:read/write |
| GET, POST /campaigns/{uuid}/sessions ; PATCH /sessions/{uuid} | membre peut lire ; MJ planifie et transitions autorisées ; hub:read/state |
| GET /sessions/{uuid}/context | membre courant ; projection adaptée gm/player et aux fiches autorisées ; hub:read |
| PUT /sessions/{uuid}/presence | membre actif, personnage validé ; présence expire après 90 s ; hub:state |
| GET /sessions/{uuid}/journal ; GET /sessions/{uuid}/journal.md | membre, filtrage public/gm/owner avant pagination et export ; hub:read |
| POST /sessions/{uuid}/journal | humain MJ ou service gm-agents/table alloué MJ ; hub:append ; idempotence event_id |

Ordre sessions : planned→open→running→closed, sans réouverture implicite.
Seul le MJ change l'état, le mode IA/humain et l'opt-in voix. Lobby : polling
hub borné pour roster/présence, sans WebSocket doublon ; table gère le WebSocket
pendant le jeu. URL de lancement construite depuis origine table enregistrée
et session UUID, jamais à partir d'un lien externe envoyé par un client.
Le navigateur table utilise son propre flux SSO/backend, sans JWT dans l'URL.

Journal : sequence allouée atomiquement par session, event_id déduplique les
écritures gm-agents/table. Données bornées (texte <=16 000 caractères, JSON
<=32 KiB). Visibilité gm uniquement pour MJ ; owner pour son propriétaire ou
MJ ; public pour membres actifs. Export Markdown applique la même projection,
échappe le contenu brut et limite le volume (pas de HTML exécutable).
Une session/campagne étrangère ne doit affecter ni total ni curseur ni export.
Aucun journal n'est public anonymement ; source_ref/attribution/provenance
présentes dans les événements sont conservées, sans licence inventée.

Frontend utilise un proxy backend hub avec liste fixe de services et routes.
Pas de proxy URL arbitraire. Le proxy émet le JWT audience cible côté serveur,
vérifie membership, et applique CSRF aux mutations. rules public accessible
sans jeton ; les autres services appliquent leurs politiques et JWKS propres.

## MCP

SDK MCP officiel, HTTP `/mcp` et stdio avec `RPG_TOKEN_FILE` privé relu et
vérifié par appel. Corps/outils bornés, mêmes core/autorisations que REST,
CallToolResult isError + envelope commun avec request_id, logs JSON stderr.
Outils : `get_campaign` et `get_session_context` (hub:read, projection selon
identité), `append_log` (hub:append, MJ humain ou services gm-agents/table
alloués). Aucun outil admin/token/reset en v1, aucune lecture anonyme.

## Organisation React et phases

`frontend/src/pages/{Login,Register,Dashboard,Campaign,Lobby,Journal}.tsx`,
`context/AuthContext.tsx` contient utilisateur/session/CSRF et charge me ;
`utils/api.ts` centralise fetch credentials/error/corrélation, `components/`
contient formulaires et navigation, `hooks/` contient état/polling annulable.
Routes : /login, /register (invitation), /dashboard, /campaigns/:id,
/sessions/:id/lobby, /sessions/:id/journal. Les liens characters, codex et rules
sont configurés par origines approuvées. Studio reste codex ; Play reste table.
Ressources locales, pas de CDN, polices distantes ou clé navigateur ; 390 px
et clavier utilisables, état chargement/erreur clair, console sans erreurs.
Tests React/mock API puis Playwright multi-utilisateur et CSRF/SSO réels.

Backend `core/` modèles, dépôts, politiques et transactions ; `identity/`
signatures/JWKS/SSO ; `api/` et `mcp/` façades ; aucune logique métier dupliquée.
Référence JWT copiée depuis plateforme, sans paquet partagé. Fausses intégrations
injectées uniquement pour les tests ; services indisponibles refusés en prod.

Phases des tickets : 02 comptes/invitations/rate limit ; 03 émetteur/JWKS/SSO
et tickets de bascule explicites par service ; 04 campagnes/contrôle membership ;
05 sessions/lobby ; 06 journal/export ; 07 React ; 08 REST/MCP métier et tests de
cohérence ; 09 Docker multi-étapes non root + PostgreSQL ; 10 revue finale.
La route identité inter-services est mise en place à 04, avec usage des sessions
et clients créés à 02/03 ; media est câblé à cette route dans sa tâche REST.

Preuves avant clôture : invitations/reset consommés une fois sous concurrence,
limitation login sans fuite ; clé tournée et ancien jeton encore vérifiable
jusqu'à expiration ; SSO code/PKCE/Origin/CSRF négatifs ; exclusion invalide le
contrôle membership ; sessions et journaux isolés, export filtré ; mutations
MCP/REST équivalentes ; front 390 px et deux comptes ; image construite/testée.

## Questions ouvertes et hors v1

Aucune décision Julien indispensable à la spec : les paramètres d'exploitation
(origines clients, clients machine, quotas, secrets, durées de sessions serveur)
sont configurables et validés au démarrage. Durée session serveur par défaut
8 h, sans prolongation au-delà de 7 jours ni renouvellement après révocation.
SMTP, récupération publique automatisée, OAuth tiers, MFA, transfert du
propriétaire, suppression définitive de campagne, analytics et migration des
données AIGM hors v1. Publication/NAS et clés réelles relèvent des tâches de
déploiement autorisées explicitement, aucune action distante à cette étape.
