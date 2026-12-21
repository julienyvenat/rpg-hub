# Rôle observateur (contrat partagé, lots 0 et 3)

CDC « JDR 4.0 - CDC Rôle observateur » v1.0 (OB-3 à OB-7, OB-11, OB-12, §9). Le hub tient les observateurs ; rpg-table (lot 1)
les admet en lisant `GET /api/v1/sessions/{id}/observer`. Les autres services n'ont rien à faire : un observateur n'a aucun
rôle dans leurs jetons.

## Principe

- Un observateur **n'est jamais membre** de la campagne : ni `Membership`, ni siège (`LobbySeat`), ni présence
  (`SessionParticipant`), ni `character_ref`. Il n'est donc compté nulle part comme joueur (sièges, progression du salon,
  présence, XP, vote) et toutes les lectures réservées aux membres lui restent fermées (salon, contexte de séance,
  journal, mémoire, limites, membres, fiches de rpg-characters, MCP).
- **Jeton** : aucun changement. Le claim `campaigns` d'un observateur ne contient pas la campagne observée (jamais
  `player`, jamais `observer`) ; rpg-table, qui n'admet aujourd'hui que `gm` et `player`, le refuse tant qu'elle n'appelle
  pas le contrôle ci-dessous.
- **Rôle `observer`** : il n'existe que dans la réponse du contrôle, lue par rpg-table à **chaque** autorisation (REST et
  re-contrôle WebSocket). Un retrait est donc effectif à la lecture suivante.
- Compte du hub obligatoire (OB-7) ; **5 observateurs au plus** par campagne, invitations en attente comprises (OB-12).

## Données (`observer`, migration 0018)

| Champ | Sens |
|---|---|
| `id` | `observer/<uuid>` |
| `campaign_id`, `session_id` | la campagne ; la partie (séance avec salon) depuis laquelle l'hôte a invité |
| `code` | 12 caractères Crockford base 32 (60 bits), à usage unique ; montré à l'hôte tant qu'il n'est pas accepté |
| `user_id` | le compte qui a accepté (nul avant) |
| `status` | `invited` (en attente d'acceptation ou du début de séance) · `admitted` · `refused` (opposition) · `removed` (hôte, ou siège de joueur pris) |
| `summary_access` | accès au résumé de la campagne (OB-11), faux par défaut ; l'hôte l'ouvre ou le ferme (lot 3) |
| `invited_at`, `accepted_at`, `admitted_at`, `closed_at` | horodatages UTC ; `closed_at` pour un retrait seulement (l'heure d'un refus n'est pas gardée) |

L'opposant n'est **jamais enregistré**, ni l'heure du refus : aucune réponse ne peut le désigner. Le hub n'émet pas
d'événement de journal à l'opposition, et la ligne `http_request` de cette requête ne porte ni chemin, ni corps, ni
séance (le compte n'y est relié à aucune partie). Limite : avec un seul joueur dans la partie, l'hôte déduit qui s'est
opposé ; aucun code ne l'empêche.

## Hypothèse du lot (CDC muet)

L'opposition est ouverte tant que la séance n'a pas commencé. Quand une séance de la campagne passe en cours
(`Sessions.update`, `state=running`), les observateurs **ayant accepté** et non refusés passent `admitted`, et
l'opposition est close pour eux (409 `opposition_closed`). Un observateur qui accepte pendant une séance en cours reste
`invited` (les joueurs peuvent encore s'y opposer) et n'est admis qu'au début de la séance suivante. Un admis le reste
pour les séances suivantes de la campagne, jusqu'à son retrait. Un refus vaut pour la campagne : le même compte ne
peut pas accepter une nouvelle invitation de l'hôte (403 `invitation_invalid`).

## Routes REST (`/api/v1`, enveloppe d'erreur commune)

| Route | Qui | Effet |
|---|---|---|
| `POST /games/{uuid}/observers` | hôte seul (`hub:state`, cookie + CSRF) | 201 `{id, status:"invited", accepted:false, username:null, code:"ABCD-EFGH-JKMN", invite_url:"<hub>/observe/ABCDEFGHJKMN", invited_at, admitted_at, summary_access}`. Joueur ou observateur → 403 ; non-membre → 404 ; partie close → 409 `invalid_transition` ; 6ᵉ → 409 `observer_limit` |
| `GET /games/{uuid}/observers` | hôte : tout sauf retirés, code et lien des invitations non acceptées ; joueur : comptes ayant accepté `{id, username, status, can_oppose}` | `{items, limit:5}` ; jamais l'opposant |
| `DELETE /games/{uuid}/observers/{uuid}` | hôte seul | 200, liste à jour de l'hôte ; `removed`, code invalide ; déjà retiré → 404 ; refusé → 409 `observer_refused` (un refus reste visible et définitif) |
| `POST /games/{uuid}/observers/{uuid}/opposition` | joueur de la campagne | 200, liste à jour du joueur ; `refused` ; idempotent ; admis → 409 `opposition_closed` ; hôte → 403 ; non-membre → 404 |
| `POST /observe` `{code}` | tout compte actif (`hub:write`) | même forme que `GET /observing` ; casse, espaces, tirets indifférents ; code inconnu, utilisé par un autre, retiré ou refusé → 403 `invitation_invalid` ; membre actif → 409 `already_member` ; déjà observateur de la campagne → 409 `already_observer` ; même compte → idempotent |
| `GET /observing` | le compte | `{items:[{id, session_id, status, name, state, admitted_at, summary_access, table_url}]}` (sans les retraits) ; `table_url` : séance en cours de la campagne, pour un admis seulement |
| `PUT /games/{uuid}/observers/{uuid}/summary` `{open}` | hôte seul (`hub:state`, cookie + CSRF) | 200, liste à jour de l'hôte ; `summary_access` posé ; joueur ou observateur → 403 ; non-membre → 404 ; retiré → 404 ; refusé → 409 `observer_refused` |
| `GET /observing/{uuid}/summary` | l'observateur de cette place (`hub:read`) | 200 `{session_ref, lang, text, created_at}` (tout nul s'il n'y a pas encore de résumé) ; place d'un autre, retirée ou refusée → 404 ; pas admis ou résumé fermé → 403 `summary_closed` ; gm-agents injoignable → 503 |
| `GET /sessions/{uuid}/observer?subject=user/<uuid>` | **jeton machine de la table** allouée à la campagne (`hub:read`) | 200 `{session_ref, campaign_ref, subject, role:"observer", state, admitted_at, summary_access}` seulement si `admitted`, compte actif et non membre ; sinon 404. Autre appelant → 403 ; sujet mal formé → 422 |

Le lien du salon des joueurs (`join_token`) reste distinct : un code d'observateur n'y donne pas de siège et
inversement. Un observateur qui prend un siège par le lien du salon devient joueur et sa place d'observateur est
libérée (`removed`) ; de même s'il accepte une invitation de campagne.

## Résumé de la campagne (lot 3, OB-11)

Le passé de la campagne reste fermé à un observateur, sauf le **résumé joueurs** si l'hôte le lui ouvre (par
observateur, réversible à tout moment). C'est le texte « Précédemment… » de rpg-gm-agents
(`GET /api/v1/campaigns/{id}/recap`, docs/campaign-memory.md côté gm-agents), celui que la table montre aux joueurs ;
jamais la mémoire du MJ (résumés MJ, PNJ, secrets, notes), qui reste dans le hub et n'est lue ici par aucune route.
gm-agents n'admet que les membres : le hub lit ce résumé avec un jeton frais de **l'hôte** de la partie d'invitation
(`gm-agents:turn`, audience `rpg-gm-agents`, jamais transmis au navigateur), seulement après avoir vérifié que l'appelant
est l'observateur admis de cette place et que l'accès est ouvert. Seuls `session_ref`, `lang`, `text` et `created_at`
sont renvoyés. Le texte n'est pas journalisé. Côté gm-agents, la lecture est attribuée à l'hôte ; le `X-Request-ID`
la relie à la requête de l'observateur dans les journaux du hub. Hôte qui n'est plus MJ actif de la campagne → 403
`summary_closed`. C'est le dernier résumé joueurs de la campagne : celui que lit une table de MJ humain ; une table de MJ
IA lit le résumé de la séance close précédente, en principe le même texte (à vérifier par la recette, lot 4). La table n'affiche pas ce résumé (v1) : l'observateur le lit sur sa page
`/observe/<code>` du hub.

## Lecture par rpg-table (lot 1)

Dans `authorize`, quand `campaigns[campaign]` est absent : appeler le contrôle avec le `sub` de la session navigateur
(jamais une valeur du client). 200 → contexte `role: "observer"`, lecture seule (liste blanche), audience et vue de la
télé, rien d'antérieur à `admitted_at` ; 404 → refus et fermeture du socket ; toute autre réponse → 503.

## Interface du hub

- Salon de l'hôte : « Inviter un observateur » (lien et code), liste avec statut, « Retirer ».
- Place du joueur : liste des observateurs et bouton « Je m'y oppose » (anonyme).
- Tableau de bord : « Observer une partie », saisie du code (mène à `/observe/<code>`).
- `/observe/<code>` : acceptation (connexion d'abord, retour sur le lien après la connexion), puis statut : en attente, admis (lien vers la table quand la
  séance est en cours), refusé ; pour un admis, le résumé de la campagne quand l'hôte l'a ouvert.
- Liste de l'hôte : « Ouvrir le résumé » / « Fermer le résumé » par observateur.
