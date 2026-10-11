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
