# Assistant « Préparer ta première partie » (parcours, lot 3)

CDC « Parcours jusqu'à la première séance et démo de recette », lot 3 (PRS-1 à PRS-5). Migration **0012**, appliquée au
démarrage. Le hub ne change aucun contrat d'un autre service : l'assistant réutilise « Lancer une partie »
(`docs/campaigns.md`), les invitations par lien du salon et les fournisseurs d'IA (`docs/ai-providers.md`).

## Progression (PRS-1)

Table `hostonboarding` : une ligne par compte, avec l'étape (`universe`, `gm`, `invites` ; l'étape « compte » est faite
dès l'inscription), les choix (univers, scénario, MJ, fournisseur, nombre de joueurs) et la partie créée. La progression
est côté hub : on quitte l'assistant (« Quitter pour plus tard ») et on le reprend depuis un autre navigateur.

L'inscription (`POST /api/v1/auth/register`) ouvre l'assistant. Au tableau de bord, un hôte dont l'assistant est actif y est
conduit **une fois par session de navigateur** ; ensuite un encadré « Reprendre » reste affiché. Un compte créé avant le
lot (ou hors inscription) le démarre avec « Préparer ma première partie ».

| Route (cookie ; écritures avec Origin et CSRF ; pas de jeton machine) | Effet |
|---|---|
| `GET /api/v1/onboarding` | `{status: none\|active\|dismissed\|done, step, universe_source, universe_ref, edition_id, scenario, gm_type, ai, expected_players, session_id, demo, game}` |
| `POST /api/v1/onboarding` | ouvre ou reprend l'assistant (idempotent ; repart de zéro si le précédent est `done`) |
| `PUT /api/v1/onboarding` `{step?, universe_source?, universe_ref?, edition_id?, scenario?, gm_type?, ai?, expected_players?}` | enregistre l'étape et les choix. Une fois la partie créée, seule `step` change (409 `game_created`) ; `invites` sans partie : 409 `game_missing` |
| `POST /api/v1/onboarding/game` `{lang?}` | crée la partie avec les choix enregistrés (une seule fois, idempotent) ; 409 `choices_missing` s'il manque l'univers ou le MJ |
| `POST /api/v1/onboarding/launch` `{anyway?}` | « Lancer la partie » (`POST /games/{id}/start`) puis `status: done` |
| `POST /api/v1/onboarding/dismiss` | « plus tard » (`status: dismissed`) ; PUT ou POST le rouvrent |

## Univers (PRS-2) et MJ (PRS-3)

- `universe_source: existing` : un univers de `GET /api/v1/games/universes` (donc auquel l'hôte a accès) et, au choix, un
  scénario ou la partie libre.
- `universe_source: demo` : la démo prête à jouer. Elle n'est **offerte que si son scénario existe** : `demo` vaut `null`
  sinon, et le choix répond 409 `demo_unavailable`. Le hub cherche l'univers et le scénario de démo (lot 0) dans le codex ;
  leurs références se donnent par `HUB_DEMO_UNIVERSE_REF` et `HUB_DEMO_SCENARIO_REF` (`codex:universe/<slug>`,
  `codex:scenario/<slug>`). Sans ces variables, l'option reste masquée. Le lancement de la démo est le lot 4.
- « Créer un univers par chat » : lien vers « Co-création » (`/profile/universes`), puis retour à l'assistant.
- MJ humain, ou MJ IA avec `ai: {mode, model}` choisi parmi les fournisseurs que l'hôte a enregistrés ; sans fournisseur,
  l'assistant renvoie vers « Mes fournisseurs d'IA » (`/profile/ai`). Le contrat des fournisseurs est inchangé.

## Invitations et barre de progression (PRS-4, PRS-5)

La partie est créée à la fin de l'étape « MJ » : le lien et le QR d'invitation sont ceux du salon (`join_url`, `qr_url`).
L'invité crée son compte, suit le lien, puis choisit ou crée son personnage sur l'écran « Rejoindre ».

**Création en une phrase (PRS-10, lot 6).** `GET /api/v1/games/{id}/seat` porte `describe_url` (« Décris ton personnage
en une phrase », `/characters/describe` de rpg-characters, qui s'appuie sur rpg-gm-agents) et `create_url` (création
guidée, `/characters/new`), toutes deux avec `campaign_ref` et `return_to=/games/<uuid>/seat` ; le navigateur ajoute
`lang`. Le joueur vérifie et modifie la proposition dans l'assistant de rpg-characters, crée la fiche, puis revient sur
`/games/<uuid>/seat?character=<ref>` : son nouveau personnage est présélectionné, il confirme avec « Je suis prêt ». Si
la campagne n'est pas encore connue de rpg-characters, la fiche est privée et le hub la rattache au moment du choix.
Le bouton « une phrase » n'apparaît que tant que le joueur n'a pas de personnage ; pour en changer ensuite, le lien de
création guidée mène aussi à « Décrire mon personnage ».

`GET /api/v1/games/{id}` (salon de l'hôte, donc aussi `onboarding.game`) porte `progress` :

```json
{"accounts": {"done": 3, "expected": 4}, "characters": {"done": 3, "expected": 4}, "present": 3,
 "provider": {"required": true, "accepted": false}, "all_ready": false, "can_launch": true}
```

- `accounts` : joueurs ayant suivi le lien ; `characters` : joueurs ayant choisi ou créé leur personnage (`character_ref`) ;
  `present` : joueurs « prêts » (personnage choisi et vus depuis moins de 90 s).
- `provider` : `required` pour un MJ IA configuré dans le hub, `accepted` quand le fournisseur principal a donné son accord.
- `all_ready` : comptes, personnages et fournisseur complets ; `can_launch` : le démarrage est possible (un joueur prêt,
  fournisseur accepté), la règle de `POST /start`.

« Lancer la partie » s'allume quand `all_ready` et `can_launch`. L'hôte peut lancer quand même avec les présents
(`{anyway: true}`) tant que `can_launch` ; sans `anyway`, `launch` répond 409 `not_ready` si tout n'est pas prêt. Le fournisseur
non accepté bloque dans tous les cas (409 `ai_provider_pending`). Les retardataires rejoignent ensuite par le même lien.
`GET /api/v1/games/{id}/seat` porte `progress` (sans `present` ni `can_launch`) : chaque joueur voit sa part et celle du groupe.

## Langues

FR et EN pour tous les textes de l'assistant et de la barre : langue du navigateur, bouton « English / Français » (gardé
sur l'appareil dans `localStorage`, clé `hub-lang`). Le reste de l'interface du hub reste en français.

## Tests

`tests/test_onboarding.py` (API), `frontend/src/pages/Prepare.test.tsx` (vitest : quatre étapes, démo masquée ou
offerte, fournisseur, allumage du bouton, lancement avec les présents, FR/EN) et `tests/test_parcours_hote_browser.py`
(navigateur à 390 px : du compte au lancement avec 4 joueurs, durée mesurée ; 13,7 s en local, limite du CDC 15 min).
