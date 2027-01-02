# Campagnes et appartenance actuelle

API /api/v1/campaigns : création humaine, univers codex + édition rules
validés par API avant insertion. Origines fixes HTTPS HUB_RULES_ORIGIN,
HUB_CODEX_ORIGIN, HUB_CHARACTERS_ORIGIN (HTTP loopback dev uniquement).
Timeout5s,256KiB, aucun redirect/proxy env, JWT dédié côté serveur et UUID
corrélé ; un service manquant entraîne503. Pas d'accès aux bases distantes.
Réponses dépendantes attendues : edition data.id, universe id/edition_id/editions,
character id/owner_sub/campaign_ref/edition_id/universe_ref.

Système de la campagne (CDC « Systèmes de règles multiples », lot 3) : l'hôte choisit
l'édition parmi les systèmes compatibles de l'univers (`editions` du codex, SR-6 ;
`[edition_id]` pour un codex antérieur), refus 422 sinon (SR-7). `/ui/universes` et
`/games/universes` rendent `editions` ; le tableau de bord et « Lancer une partie »
proposent le choix quand l'univers en a plusieurs. L'assistant de première séance
(`/prepare`) garde l'édition principale de l'univers. Le système ne change plus
ensuite (PATCH sans `edition_id`) et aucun personnage n'est converti (SR-8).

Propriétaire MJ fixé ; admin global sans appartenance ne lit ni ne modifie.
JWT hub:read/write + membership actuel ou cookie hub/Origin/CSRF pour React.
Machines seulement lecture dans campagne explicitement allouée gm, avec
claims et enregistrement actuels ; pas création/invitations/choix personnage.
Listes campagnes/membres filtrées avant total/pagination, tri identifiant,
limit1..200 défaut50, offset>=0, langue en/fr ; modèles réponse explicites.
Noms bilingues conservés, repli EN signalé content_lang.

Invitations player256bits hashées,7jours, une consommation atomique même
sous concurrence ; MJ invitant et compte doivent être encore actifs.
Accepter ne rétrograde jamais un MJ existant. MJ propriétaire ne quitte pas
sa campagne ; joueur se retire, MJ exclut. Droits invalidés immédiatement
sur nouvelles requêtes et contrôle identité, même avec JWT encore valide.
La désactivation des participants de session sera raccordée dans hub05.
Univers/édition non modifiables après création. PATCH names/gm_type exige
expected_version ; conflit409. Sélection personnage limitée à son propre
personnage déjà lié à cette campagne, mêmes univers/édition ; validation
characters obligatoire avant écriture, indisponibilité refusée.

GET /api/v1/identity/check : JWT machine hub:membership exclusivement.
Client courant actif, scope encore alloué, campagne gm dans jeton ET base.
Sans campagne, client doit avoir global_membership=true. Réponse minimale
subject,campaign_ref,active,role ; aucune clé, compte complet ou liste.
Une cible user désactivée/exclue donne false/null. Cible service :
enregistrement actuel/allocation explicite gm. Révocation client appelant
refuse le contrôle même avant expiration JWT. Aucune vérification permissive
quand hub indisponible. Claims JWT émis se fondent maintenant sur Membership.

L'intégration codex/characters réelle reste nécessaire avant revue finale ;
les doubles de dépendances sont injectés exclusivement par les tests.

Version d'univers (mémoire de campagne, lot 4, MC-13) : `universe_version` vaut
`base` (défaut) ou l'identifiant d'une campagne précédente du même univers et
de la même édition dont l'hôte est encore MJ actif ; sinon 422
`invalid_universe_version`. `GET /api/v1/games/universe-versions` liste ces
points de départ (lecture locale). À la préparation de la partie, le hub
rattache la campagne au codex avec `version_from` ; une campagne créée avant la
migration 0005 (`NULL`) reçoit une version copiée de la base.
Il délègue aussi au codex, pour cette campagne : lecture à `service/gm-agents` et `service/characters`, lecture,
écriture et révélation à `service/table`, qui réintègre dans la version de la campagne ce que le MJ improvise depuis sa vue
(PNJ, lieu, scène, marqués « improvisé »), suit l'usage du scénario (préparation du scénario, lot 6) et note, pour le MJ
humain comme pour le MJ IA, les lieux entendus ou visités (carte du monde, lot 4). Une campagne existante reçoit cette
délégation à sa prochaine préparation ; le client de service `table` doit porter `codex:write` et `codex:reveal` (voir
identity.md).

Réglages de la partie (refonte de la table v1.2, H-7) : `POST /api/v1/games` accepte
`return_delay_minutes` (5 à 120, 15 par défaut), le délai avant que le MJ IA ramène les joueurs vers le
scénario principal (PS-17), et `player_assistance` (booléen, `true` par défaut), l'aide du joueur pour tous
(CM-24). Ils sont gardés dans `gamelobby.settings` (migration 0006, `NULL` pour les salons existants) et
envoyés à la table dans le corps de « prépare-toi » (`settings`). La table ne les applique qu'une fois ; l'hôte
les modifie ensuite, pour tous ou par joueur, dans sa console sur la table.

**Mes limites (garde-fous de table, GF-1 à GF-4).** Chaque joueur fixe en privé ses **lignes** (thème jamais présent
dans l'histoire) et ses **voiles** (thème présent mais jamais décrit), à partir de la liste de thèmes de
`rpg_hub/core/limits.py` (`GET /api/v1/limits/themes?lang=fr|en`, identifiants partagés avec les thèmes sensibles
des scénarios de rpg-codex) ou en texte libre (200 caractères). `GET/PUT /api/v1/me/limits` garde les limites par
défaut du profil ; `GET/PUT/DELETE /api/v1/me/campaigns/{id}/limits` les remplace pour une campagne (`source` :
`profile` tant que le joueur ne les a pas changées pour elle, `DELETE` y revient). Ces routes n'acceptent que le
cookie du joueur, jamais un jeton Bearer ni un service : personne d'autre, l'hôte compris, ne relit ses limites.
Le MJ IA (service gm-agents alloué MJ) lit `GET /api/v1/campaigns/{id}/limits/table` ou l'outil MCP
`get_table_limits` : les limites de tous les membres actifs, regroupées sans nom ni compte, une ligne l'emportant
sur un voile du même thème. Pour les tables aléatoires (TA-9), les services gm-agents et table (alloués MJ) lisent
`GET /api/v1/campaigns/{id}/limits/lines` : `{"lines": [...]}`, les seuls identifiants des thèmes sur la ligne d'un
membre actif, dans l'ordre du catalogue (ni voile, ni texte libre) ; la table en écarte les lignes avant le tirage du
MJ humain. Table `playerlimits` (migration 0014) ; les journaux ne portent ni thème, ni texte, ni
joueur. Exception acceptée par Julien (YVE-177) : le Claude MJ tourne dans le compte d'un membre,
souvent l'hôte, qui lit les résultats de ses outils ; son outil de limites rend les thèmes de la table au moment de
l'appel (jamais les textes libres), si bien que ce membre peut déduire les thèmes d'un joueur arrivé entre deux
lectures. La page « Mes limites » le dit.

**Avertissement au lancement (GF-6, GF-7).** Dans le salon « Lancer une partie », l'hôte lance le contrôle
(`POST /api/v1/games/{id}/limits-check`, au plus tard au démarrage de la partie) et en relit le verdict
(`GET`, qui ne relance rien). Le hub demande à gm-agents (`POST /api/v1/campaigns/{id}/launch-check`, jeton
utilisateur frais `gm-agents:launch_check`, que `/auth/token` n'émet jamais) quels thèmes sensibles du scénario, encore traités normalement, heurtent la ligne
d'un membre actif de la campagne, y compris une ligne en texte libre jugée par un petit modèle. Réponse : `status`
(`waiting`, `checked`, `unavailable`, `no_scenario`), `warnings` (thème et libellé seulement : « Un joueur a une ligne
sur ce thème »), `complete` (le contrôle a tout vérifié) et `stale` (le groupe a changé depuis). Jamais un nom, un
compte ou un texte libre ; gm-agents en panne ou trop lent (15 s) : `unavailable`, et la partie peut quand même
commencer. Le verdict est gardé dans `gamelobby.limits_check` (migration 0014) avec l'empreinte du groupe contrôlé : il
n'est refait que pour le même groupe (après que l'hôte a adapté le scénario dans le Studio), car un contrôle refait
après une arrivée ou un départ désignerait ce joueur ; un contrôle en panne peut toujours être refait. Limite connue :
avec un seul joueur en plus de l'hôte, l'avertissement le désigne forcément.

Progression (CDC XP et montée de niveau, lot 0, XP-1, XP-6, XP-9) : chaque campagne porte
`progression = {mode: xp|milestones, absents_included: bool, hit_points: average|roll}`
(défauts : XP, absents compris, moyenne ; migration 0016). L'hôte la choisit à la création
(`POST /api/v1/campaigns` ou `POST /api/v1/games`, champ facultatif `progression`).
`PUT /api/v1/campaigns/{uuid}/progression` (`mode`, `absents_included`, `hit_points`,
`expected_version`) la modifie entre deux séances : MJ humain de la campagne (l'hôte l'est
toujours), jeton utilisateur, 409 `conflict` sur version périmée, 409 `session_in_progress`
tant qu'une séance est ouverte ou en cours. La projection de campagne (REST et MCP
`get_campaign`) expose `progression` : rpg-characters la lit pour attribuer XP et jalons.

## Fin de la campagne (CDC « Exports PDF », lot 3)

`POST /api/v1/campaigns/{uuid}/end` (MJ seul) pose `ended_at` une fois pour toutes (exposé par la vue de la campagne) et
déclenche le journal souvenir : voir [journal-pdf.md](journal-pdf.md#journal-souvenir-de-fin-de-campagne-lot-3--pdf-9-pdf-10).
La fin ne ferme rien d'autre : la campagne reste lisible et jouable.

## Démo en deux clics (CDC « Parcours jusqu'à la première séance », lot 4)

« Essayer une démo » sur l'accueil (`/demo`, en anglais `/demo/en`), puis un personnage prêt : la table s'ouvre et le MJ
IA joue « Le Phare des Brumes » sans clé (PRS-6, PRS-7). `GET /api/v1/demo?lang=fr|en` (`hub:read`) rend le scénario et
les personnages prêts du paquet de démo du codex (`GET /api/v1/demo` du codex). `POST /api/v1/demo`
`{character, lang}` (`hub:write`, CSRF) rend `{session_id, state, table_url}` (201) :

- l'hôte est le compte système `@demo` (« MJ de la démo », créé au premier usage, nom refusé à l'inscription, mot de
  passe aléatoire jamais gardé) : la table exige un MJ du hub comme hôte d'une partie MJ IA, et le débutant n'est que
  joueur, si bien qu'aucune donnée de ses vraies campagnes n'entre dans la démo ;
- l'univers `demo-<empreinte du contenu>` appartient à `@demo`, semé depuis le paquet (une fois par version du contenu,
  comme `preprod seed`) ; chaque partie a sa campagne et sa version d'univers ;
- l'univers est **préparé à l'avance** (YVE-549) : au démarrage du hub (`HUB_DEMO_PREPARE`, vrai par défaut), en arrière-plan,
  avec de nouveaux essais espacés de 5 s tant que le codex ne répond pas (le démarrage n'est jamais bloqué), et à l'affichage
  de `GET /api/v1/demo` si ce n'est pas fait. Le hub note dans `demouniverse` (migration 0023) qu'un univers est complet,
  une fois toutes ses entités créées : `POST /api/v1/demo` ne resème alors rien, sinon il sème (idempotent) puis note ;
  deux préparations simultanées sont sans danger (409 accepté) ;
- la fiche du joueur est créée par characters (`POST /api/v1/characters/pregen`, profil du paquet), puis la séance passe
  en cours et la table est préparée ;
- une démo pas encore close où le joueur est assis est reprise au lieu d'en créer une autre.

Le contexte de séance porte `demo` (`true` pour les seules campagnes de `@demo`). gm-agents le lit avec son jeton machine
et ne sert le faux fournisseur, en production, qu'à ces parties (exception à FIP-4).

## Ordre de la liste (YVE-572)

`GET /api/v1/campaigns` trie les campagnes de la plus récente à la plus ancienne (`created_at`, colonne ajoutée par la
migration 0024, reprise de la première partie pour les campagnes existantes) et place en dernier les campagnes terminées.
Chaque élément porte `finished` (additif) : la fin de la campagne est posée, ou elle a des parties et toutes sont
terminées. Le tableau de bord range ces dernières dans le groupe replié « Parties terminées (N) ».

## Thème de l'univers (CDC « Direction artistique par univers », lot 6)

`GET /api/v1/campaigns/{id}/theme` et `GET /api/v1/sessions/{id}/theme` (membres, `hub:read`) renvoient
`{"theme": {"accent", "accent_strong", "accent_soft", "on_accent", "title_font"}}` ou `{"theme": null}`. Le hub le lit
au codex (`GET …/art-direction/theme?campaign_ref=…`) avec le jeton de l'utilisateur. Sans fiche, valeur invalide ou
codex injoignable, c'est `null`, donc la charte ; un compte de service reçoit toujours `null`. Les pages d'une campagne
et d'une séance (campagne, salon, journal, salon de la partie, siège) posent ces valeurs sur les variables de la charte
(`--da-gold…`, `--da-font-title`) et les retirent en les quittant. Les polices de titres sont servies par le hub
(`frontend/src/title-fonts.css`, identique dans rpg-table et rpg-characters).
