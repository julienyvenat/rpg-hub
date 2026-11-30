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
