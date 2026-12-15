# Sessions et lobby

Une campagne peut contenir plusieurs sessions. Le MJ humain courant planifie
une session (nom FR/EN, date ISO8601 avec fuseau), puis effectue les transitions
`planned → open → running → closed`. Chaque PATCH exige `expected_version` et
incrémente la version ; une transition concurrente ou invalide répond409.
Une session fermée est immuable. La date se modifie uniquement à l'état planned.
La voix reste désactivée par défaut et exige une activation explicite du MJ.
Les comptes admin et clients machine n'obtiennent pas ce droit automatiquement.

Les membres courants peuvent consulter la liste et le contexte de session.
Le contexte contient uniquement des références : campagne, univers, édition,
rôle du lecteur et participants actuellement présents ; aucun contenu privé de
fiche ni secret MJ du codex n'y est copié. Les permissions des services de
contenu restent nécessaires pour dereférencer leurs données.

Pour une partie lancée depuis le hub, le contexte porte aussi `host` : `{user_id, substitute_id}`, l'hôte et le
remplaçant qu'il a désigné au salon (`PUT /api/v1/games/{uuid}/substitute` `{user_id | null}`, hôte seul, un joueur
actif de la partie, sinon 422 `invalid_substitute`). La table donne les boutons de l'hôte à ce remplaçant quand l'hôte
se déconnecte, au premier joueur arrivé s'il n'y en a pas (messages d'erreur guidés, lot 3, rpg-table
`docs/guided-messages.md`).

`PUT /api/v1/sessions/{uuid}/presence` est autorisé aux humains membres actifs
sur une session open/running, par cookie avec Origin+CSRF ou JWT hub:state.
Le joueur doit avoir un personnage assigné ; le MJ peut participer sans fiche.
Une fiche renseignée est revalidée auprès de characters (propriétaire, campagne,
univers et édition), puis l'assignation actuelle est revérifiée en transaction.
Une dépendance indisponible échoue503 avant toute écriture de présence.

La présence expire après90secondes sans heartbeat. Le contexte filtre en SQL
utilisateurs et adhésions actifs, participants actifs et présence récente avant
calcul du total et pagination (maximum200). GET n'écrit pas pour expirer les
présences. Une exclusion désactive immédiatement les participants correspondants
dans toutes les sessions ; le journal et les références historiques restent
conservés. Changer de fiche pendant une participation à une session open/running
est refusé409, même après expiration de présence ; la fermeture libère ce verrou.

Engagement d'une fiche (tâche 11) : `GET /api/v1/campaigns/{uuid}/character-engagement?character_ref=characters:character/<id>`
(outil MCP `get_character_engagement`) répond `{campaign_ref,character_ref,engaged}`.
`engaged` vaut vrai si un participant actif, membre actif de la campagne, porte cette
fiche dans une session `open`/`running` de cette campagne : exactement la règle du
verrou d'assignation, sans filtre de présence à90 s (le contexte, lui, l'applique).
Une fiche inconnue du hub, une session planned/closed ou un participant exclu donnent
faux. Autorisation : scope `hub:read`, jeton machine uniquement, service alloué `gm`
sur la campagne (jeton et base) ; campagne non allouée ou inconnue = 404, utilisateur
humain = 403, référence invalide = 422. Aucune donnée d'une autre campagne.

Une session running fournit un lien de lancement construit exclusivement depuis
`HUB_TABLE_ORIGIN` (HTTPS fixe ; HTTP loopback en développement seulement) et son
UUID : `/sessions/{uuid}`. Aucun lien externe client ni JWT n'entre dans l'URL.
Le frontend table et son SSO restent à implémenter ; ce ticket expose le contrat
de lancement et le lobby HTTP avec polling, sans prétendre une intégration live.

Routes : liste/planification sous `/api/v1/campaigns/{uuid}/sessions`, PATCH sous
`/api/v1/sessions/{uuid}`, puis `/context` et `/presence`. Les réponses privées
sont no-store et corrélées. REST/MCP métier global et interface React sont
couverts par les tickets08 et07.

Association et présence utilisent la même référence canonique
`characters:character/<identifiant>`, validée par characters ; le préfixe
service est conservé dans le roster et le contexte.

`GET /api/v1/sessions/{uuid}/attendance` (XP et montée de niveau, XP-6) : fiches présentes
au moins une fois à la séance (`character_refs`, triées), lues dans les lignes de présence,
qui restent après la clôture. MJ humain de la campagne ou service alloué (`hub:read`) ;
404 pour un joueur. rpg-characters en déduit les absents d'une attribution d'XP.

## Accès rapide : parties en cours et « Reprendre » (CDC Accès rapide aux tables, lot 0)

`GET /api/v1/games/current` (session hub ou jeton utilisateur `hub:read` ; jeton machine 403) liste les sessions
`open`/`running` des campagnes dont le compte est **membre actif**, en cours d'abord puis par dernière présence :
`{session_id, campaign_id, name, state, gm_type, role, host, character_ref, last_seen, table_url, resume_url}`.
Rien d'une campagne dont on n'est pas membre actif ; un membre exclu ne voit plus la partie. `table_url` (session
`running`) est le **lien direct** de la partie, construit depuis `HUB_TABLE_ORIGIN` comme le lien de lancement ;
`resume_url` (« Reprendre », ART-2) vaut ce lien quand la partie tourne (sauf pour un joueur encore sans personnage,
envoyé à sa place sur le hub), sinon le salon de l'hôte `/games/<uuid>`, la
place du joueur `/games/<uuid>/seat` ou le lobby `/sessions/<uuid>/lobby` (séance sans salon, ou MJ qui n'est pas
l'hôte). Sans presse-papiers (HTTP simple, vieux navigateur intégré), « Copier » sélectionne le lien et le dit. L'accueil
(`/dashboard`) affiche ces parties en tête, FR + EN, avec le lien direct à copier (favori, écran d'accueil du
téléphone, ART-3). La table exige toujours une session : sans elle, le lien passe par la connexion du hub puis revient
à la partie (rpg-table `docs/browser.md`, « Accès rapide »).

**Préchargement de la table (lot 2, ART-4).** Tant qu'une partie lancée (`table_url` non nul) figure dans cette liste,
l'accueil pose `<link rel="prefetch" as="script">` vers `<origine de la table>/static/play/app.js` et
`<link rel="prefetch" as="style">` vers `…/app.css` : « Reprendre » ouvre alors une table dont le code est déjà dans le
cache du navigateur (servi `public, max-age=300` par rpg-table). Seuls ces fichiers statiques publics sont préchargés,
jamais une adresse d'API ni une donnée de compte (ART-17) ; une partie pas encore lancée ne précharge rien. En
CSP niveau 3, une requête de préchargement (initiateur `prefetch`, quel que soit `as`) relève de `default-src`, pas
de `script-src` ni de `style-src` : l'origine de la table (`HUB_TABLE_ORIGIN`) y figure, et
`frame-src`, `worker-src`, `media-src`, `manifest-src` restent explicitement limitées au hub.
