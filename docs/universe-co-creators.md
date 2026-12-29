# Co-créateurs d'univers et jetons du codex par univers

CDC « Créer un univers par chat », lot 1 (UC-2 à UC-4). Migration **0009**, appliquée au démarrage.

## Rôle co-créateur (UC-4)

Le codex garde l'univers et son créateur (`owner_sub`). Le hub garde les **co-créateurs** que le
créateur invite, comme il garde les membres des campagnes (tables `universecocreator` et
`universeinvitation`).

- **Invitation.** `POST /api/v1/universes/{slug}/invitations` crée un code à usage unique, valable
  7 jours. Seul le créateur peut le faire : le hub le vérifie auprès du codex (`studio-context`),
  avec un jeton utilisateur neuf du créateur. Pour tout autre membre, ou un univers inconnu, la
  réponse est `404`.
- **Acceptation.** `POST /api/v1/universe-invitations/accept {token}`. Le code n'est valable que si
  son auteur est **toujours** le créateur de l'univers. Le créateur qui ouvre son propre lien ne
  devient pas co-créateur. Limites : 20 co-créateurs par univers, 100 univers co-créés par membre.
- **Liste et retrait.** `GET /api/v1/universes/{slug}/co-creators` (créateur seulement),
  `DELETE /api/v1/universes/{slug}/co-creators/{user_uuid}`. Le créateur retire un co-créateur ; un
  co-créateur peut se retirer lui-même. `GET /api/v1/me/universes` liste les univers créés et
  co-créés du membre.
- **Interface.** La page « Co-création » (`/profile/universes`) couvre ces actions : code
  d'invitation, retrait, rejoindre avec un code, quitter.

Un co-créateur a les droits du créateur sur le contenu de l'univers : Studio et Claude. Il n'a pas
accès aux réglages : droits des MJ, campagnes, délégations de service.

## Ce que voit le codex

- Les jetons utilisateur d'audience `rpg-codex` portent le claim `universes`
  (`{"universe/x": "co_creator"}`) quand le membre co-crée des univers. Les jetons des autres
  services ne le portent jamais.
- Le codex revérifie le rôle **courant** à chaque accès, via
  `GET /api/v1/identity/universe-check?subject=&universe_id=`. Cet appel est réservé à un service
  qui a `hub:membership` et l'appartenance globale. Un retrait prend donc effet immédiatement.

## Profil « créateur d'univers » de la passerelle Claude (UC-2)

- La page de consentement OAuth mentionne ce pouvoir. Chaque connexion garde ce consentement
  (`claudegrant.creator`). L'introspection (`/api/v1/claude/introspect`) ne renvoie `creator: true`
  que pour les connexions autorisées depuis ce profil. Une connexion antérieure à la migration 0009
  doit être refaite pour l'obtenir.
- Un créateur peut avoir au plus 10 codes ouverts par univers. Retirer un co-créateur annule les
  codes ouverts de l'univers, pour qu'il ne revienne pas avec un code déjà transmis.
- `POST /api/v1/claude/codex-token {token, universe_id?}` est réservé à `service/gm-agents` avec
  `hub:membership`. Pour une connexion Claude valable, il émet un jeton utilisateur du codex :
  - **5 min au plus**, jamais au-delà de la connexion ;
  - **aucune campagne** (`campaigns: {}`), rôle `user` ;
  - avec `universe_id` : lecture et écriture, **limité à cet univers** (claim `universe`) ;
  - sans `universe_id` : lecture seule, pour lister les univers du membre.

  Une connexion révoquée ou expirée, ou l'option coupée, donne un `403`.

Tests : `tests/test_universe_creators.py`, `frontend/src/pages/CoCreation.test.tsx`.

## Partage d'univers (CDC « Partage d'univers, monde partagé et co-création », lot 0)

Le codex garde le niveau de partage (privé, personnes choisies, public) et les personnes qui reçoivent l'univers ou un
de ses scénarios, partagé à part ([rpg-codex docs/sharing.md](https://github.com/julienyvenat/rpg-codex/blob/main/docs/sharing.md)).
Le hub, migration **0020**, règle ce partage pour le créateur et porte les liens de partage.

- **Réglages** (créateur seul, vérifié auprès du codex comme pour les invitations ; sinon `404`) :
  `GET /api/v1/universes/{slug}/sharing` (personnes avec leur nom), `PUT /api/v1/universes/{slug}/sharing
  {level, scenario_id?}`, `DELETE /api/v1/universes/{slug}/sharing/recipients/{user_uuid}?scenario_id=`. Retirer une
  personne annule les liens ouverts de l'univers.
- **Lien de partage** : `POST /api/v1/universes/{slug}/share-links {scenario_id?}` crée un lien à usage unique, valable
  7 jours (10 ouverts au plus par univers), seulement si l'univers ou le scénario visé est déjà partagé (`people` ou
  `public`) : sinon `409` (`sharing_private`), le lien ne donnerait rien. `POST /api/v1/share-links/accept {token}` le consomme. Si son auteur est
  toujours le créateur, le hub ajoute la personne dans le codex avec un jeton neuf de ce créateur. Le créateur qui
  ouvre son propre lien ne s'ajoute pas.
- **Interface** : la page « Co-création » montre, pour chaque univers créé, le niveau de l'univers et de chacun de ses
  scénarios, les personnes qui l'ont reçu et le bouton « Créer un lien de partage ». Le lien envoyé ouvre
  `/profile/universes?partage=…`, où la section « Recevoir un univers partagé » est déjà remplie. L'univers reçu
  apparaît ensuite dans le choix de l'univers d'une nouvelle partie, avec les seuls scénarios partagés à part.

Tests : `tests/test_universe_sharing.py`, `frontend/src/pages/CoCreation.test.tsx`.

## Co-création : contributeurs et crédits (CDC « Partage d'univers, monde partagé et co-création », lot 2)

Migration **0021** : colonne `role` des co-créateurs et des invitations (`co_creator`, par défaut, ou `contributor`).

- **Rôles (PU-17).** `POST /api/v1/universes/{slug}/invitations {role?}` : le créateur invite un **co-créateur**
  (modifie tout directement) ou un **contributeur** (propose ; le codex met chacune de ses écritures en attente de la
  validation du créateur ou d'un co-créateur, onglet « À confirmer » du Studio). L'acceptation donne le rôle de
  l'invitation. Les listes (`co-creators`, `me/universes`), le claim `universes` (`{"universe/x": "contributor"}`) et
  `identity/universe-check` portent le rôle. Mêmes limites et même retrait que les co-créateurs.
- **Nom affiché.** Les jetons utilisateur d'audience `rpg-codex` portent aussi le claim `name` (nom du membre), pour que
  le Studio montre qui modifie quoi et l'auteur de chaque modification (PU-18, PU-19).
- **Crédits (PU-20).** `GET /api/v1/universes/{slug}/credits` → `{creator, co_creators, contributors}` (noms). Pour
  quiconque lit l'univers dans le codex (le hub le lui demande avec un jeton neuf du membre) : créateur, invités,
  membres qui ont reçu l'univers ; sinon `404`. La page « Co-création » affiche ces crédits sous chaque univers.
  Le créateur d'origine reste seul propriétaire : partage, rôles et réglages.

Le codex doit être déployé avec ou avant ce hub : un ancien codex refuse un jeton dont le claim `universes` contient
`contributor`.

Tests : `tests/test_universe_creators.py`, `frontend/src/pages/CoCreation.test.tsx`.

## Bibliothèque publique (CDC « Partage d'univers… », lot 4 : PU-22 à PU-25)

Migration **0022** (tables `universepublication`, `universereview`, `universereport`). Page « Bibliothèque » (`/bibliotheque`),
modération dans la page admin (`/admin/sante`, section « Bibliothèque publique : signalements »).

- **Publier (PU-23).** Passer l'univers, ou un de ses scénarios, en `public` (`PUT /universes/{slug}/sharing`) exige
  `rights_declaration: true` (« à moi ou libre de droits »), sinon `422` (`rights_declaration_required`) et rien ne change
  dans le codex. Le hub garde la déclaration : date et membre (`universepublication`). Repasser hors `public` dépublie ;
  republier demande une nouvelle déclaration. Le créateur lit l'état de ses publications (statut, avertissement) dans
  `GET /universes/{slug}/sharing` (`publications`).
- **Parcourir (PU-22).** `GET /api/v1/library?genre=&limit=&offset=` lit `GET /api/v1/library` du codex avec le jeton du
  membre (contrat du codex : fiche d'aperçu `genre`, `cover`, `recommended_level`, `share_level`, scénarios publics avec
  `sensitive_themes`) et ne garde que ce que le codex dit `public` **et** que le hub a publié avec une déclaration non
  retirée. Chaque fiche est reconstruite champ par champ : un champ inconnu du codex ne sort jamais. Les scénarios
  publics d'un univers non public sortent à part (`orphan_scenarios`). Les genres filtrent côté codex.
- **Avis et campagnes jouées (PU-25).** `PUT/DELETE /library/{slug}/review {rating 1-5, comment ≤ 1000}` : un avis par membre
  et par univers, jamais sur son propre univers ; `GET /library/{slug}/reviews`. La fiche porte la note moyenne, le nombre
  d'avis et le nombre de campagnes du hub rattachées à l'univers.
- **Signaler (PU-24).** `POST /library/{slug}/reports {reason: rights|content|other, comment ≤ 500, scenario_id?}` : sans
  doublon (réponse identique), 50 signalements ouverts au plus par membre. Seule l'admin (session navigateur, jamais un jeton)
  les lit : `GET /admin/library/reports?status=`. Ni le créateur ni les autres membres n'y ont accès.
- **Modérer.** `POST /admin/library/reports/{uuid}/decision {decision: withdraw|warn|dismiss, note?}`. `withdraw` retire
  la publication (l'univers et ses scénarios publics, ou le seul scénario signalé), la bibliothèque ne la montre plus tout
  de suite, et le hub la retire dans le codex (`PUT /universes/{slug}/withdrawal`, avec le jeton de l'admin qui décide,
  rôle `admin`) : le niveau y repasse en `private` et le codex refuse ensuite tout retour en `public` (`codex_private` dit
  si le codex a répondu). Le hub refuse aussi toute nouvelle publication. `warn` pose un message que le créateur lit dans sa page « Co-création ».

Tests : `tests/test_library.py`, `frontend/src/pages/Library.test.tsx`, `CoCreation.test.tsx`, `AdminHealth.test.tsx`.
