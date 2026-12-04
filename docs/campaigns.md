# Campagnes et appartenance actuelle

API /api/v1/campaigns : création humaine, univers codex + édition rules
validés par API avant insertion. Origines fixes HTTPS HUB_RULES_ORIGIN,
HUB_CODEX_ORIGIN, HUB_CHARACTERS_ORIGIN (HTTP loopback dev uniquement).
Timeout5s,256KiB, aucun redirect/proxy env, JWT dédié côté serveur et UUID
corrélé ; un service manquant entraîne503. Pas d'accès aux bases distantes.
Réponses dépendantes attendues : edition data.id, universe id/edition_id,
character id/owner_sub/campaign_ref/edition_id/universe_ref.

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
Il délègue aussi au codex, pour cette campagne : lecture à `service/gm-agents` et `service/characters`, lecture et
écriture à `service/table`, qui réintègre dans la version de la campagne ce que le MJ improvise depuis sa vue (PNJ, lieu,
scène, marqués « improvisé ») et suit l'usage du scénario (préparation du scénario, lot 6). Une campagne existante reçoit
cette délégation à sa prochaine préparation ; le client de service `table` doit porter `codex:write` (voir identity.md).

Réglages de la partie (refonte de la table v1.2, H-7) : `POST /api/v1/games` accepte
`return_delay_minutes` (5 à 120, 15 par défaut), le délai avant que le MJ IA ramène les joueurs vers le
scénario principal (PS-17), et `player_assistance` (booléen, `true` par défaut), l'aide du joueur pour tous
(CM-24). Ils sont gardés dans `gamelobby.settings` (migration 0006, `NULL` pour les salons existants) et
envoyés à la table dans le corps de « prépare-toi » (`settings`). La table ne les applique qu'une fois ; l'hôte
les modifie ensuite, pour tous ou par joueur, dans sa console sur la table.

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
- la fiche du joueur est créée par characters (`POST /api/v1/characters/pregen`, profil du paquet), puis la séance passe
  en cours et la table est préparée ;
- une démo pas encore close où le joueur est assis est reprise au lieu d'en créer une autre.

Le contexte de séance porte `demo` (`true` pour les seules campagnes de `@demo`). gm-agents le lit avec son jeton machine
et ne sert le faux fournisseur, en production, qu'à ces parties (exception à FIP-4).
