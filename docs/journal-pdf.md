# Journal de campagne en PDF (CDC « Exports PDF », lot 2)

Un membre exporte le journal de sa campagne en petit livre illustré (A5) : couverture, prologue, un chapitre par séance
jouée (close), puis les personnages rencontrés et les lieux. Code : `rpg_hub/core/journal_exports.py` (contenu, droits,
tâche), `rpg_hub/core/pdf/` (mise en page), `rpg_hub/api/journal_exports.py` (REST), bouton
`frontend/src/components/JournalExport.tsx` sur la page de la campagne. Tests : `tests/test_journal_exports.py`.

## Versions et droits (PDF-4, PDF-5)

| Version | Qui | Contenu |
|---|---|---|
| `players` | tout membre (MJ compris) | résumés joueurs des séances et PNJ et lieux des carnets automatiques, tels que rpg-gm-agents les tient à partir de la seule vue joueurs (MC-8) ; images **révélées** seulement |
| `gm` | MJ de la campagne seul ; un joueur reçoit **403** | résumés MJ, PNJ et lieux visités de la mémoire de campagne du hub ; toutes les images de la campagne ; « MJ seul » / « GM only » en tête de **chaque page** |

Contrôle côté serveur avant toute lecture : utilisateur humain seulement (un service : 403), non-membre : 404. Les droits
sont revérifiés au téléchargement. La version joueurs demandée par le MJ reste celle des joueurs : le hub n'envoie aucun
texte du MJ à gm-agents (qui refuse d'ailleurs tout texte pour cette version, 422) et demande à rpg-media `revealed=true`.

## REST

- `POST /api/v1/campaigns/{uuid}/journal-exports` (`hub:read`, CSRF pour le cookie) — corps
  `{"version": "players"|"gm", "ink": "normal"|"light", "lang": "fr"|"en"}` → **202** avec la tâche
  `{id: "journal-export/<uuid>", campaign_ref, version, ink, lang, status, progress, error}`. Une seule exportation en
  cours par utilisateur (**409** `export_in_progress`) ; une nouvelle exportation remplace celle jamais téléchargée.
- `GET /api/v1/journal-exports/{uuid}` → la tâche (`status` : `queued`, `running`, `ready`, `failed` ; `progress` de 0 à
  100 ; `error` : `dependency_unavailable`, `export_failed`). Celle d'un autre : 404. `Cache-Control: no-store`.
- `GET /api/v1/journal-exports/{uuid}/file` → le PDF (`application/pdf`, pièce jointe, `no-store`), **une seule fois** :
  il est retiré de la mémoire au téléchargement (404 ensuite). Pas prêt : 409.

Aucun PDF n'est écrit sur disque ; une exportation jamais téléchargée disparaît après 15 minutes (et au redémarrage).
Le journal souvenir de fin de campagne (lot 3, ci-dessous) est le seul PDF conservé.

## Déroulé (moins d'une minute, PDF-8)

1. Séances closes de la campagne, dans l'ordre de leur date (titre dans la langue demandée).
2. Textes de la version : `POST {HUB_GM_AGENTS_ORIGIN}/api/v1/campaigns/{uuid}/journal-texts` avec un jeton frais du
   membre, scope `gm-agents:journal` (signé par le hub seul, jamais par `/auth/token`). Contrat :
   [rpg-gm-agents `docs/campaign-journal.md`](../../rpg-gm-agents/docs/campaign-journal.md). gm-agents injoignable : la
   version joueurs échoue (`dependency_unavailable`), la version MJ sort sans les liaisons.
3. Illustrations : `GET {HUB_MEDIA_ORIGIN}/api/v1/assets?campaign_ref=…&type=cover|scene` (jeton `media:read` du membre,
   `revealed=true` pour la version joueurs), puis le fichier de chacune (URL relative `/api/v1/assets/<uuid>/file`
   seulement). La première `cover` fait la couverture ; jusqu'à 24 scènes, rangées dans le chapitre de la dernière séance
   commencée avant elles, 4 par chapitre au plus, réduites en JPEG 1400 px. rpg-media injoignable ou image illisible :
   le livre sort sans elle. Au-delà de 45 s, les images restantes sont laissées de côté.
4. Rendu fpdf2 en mémoire, deux livres au plus en même temps.

Une séance sans résumé joueurs n'a pas de chapitre dans la version joueurs. La progression est suivie par le bouton
(barre, puis téléchargement direct et notification du navigateur si elle est autorisée et l'onglet caché).

## Style et langue (PDF-6, PDF-7, PDF-10)

Charte de l'application (`core/pdf/style.py`, mêmes valeurs que rpg-characters, point unique que P13.6 branchera),
polices Cinzel / Spectral / Geist (OFL, `core/pdf/fonts/`). Encre normale (fond anthracite) ou légère (papier blanc,
aucun fond sombre). Textes fixes du livre en français ou en anglais selon la langue choisie sur l'appareil ; les résumés
gardent la langue dans laquelle ils ont été écrits (celle de la séance), seules les liaisons suivent la langue demandée.

## Journal souvenir de fin de campagne (lot 3 : PDF-9, PDF-10)

Code : `rpg_hub/core/souvenirs.py`, `rpg_hub/api/souvenirs.py`, `frontend/src/components/Souvenir.tsx` (page de la
campagne, avis sur le tableau de bord et pastille du lien « Campagnes »). Tests : `tests/test_souvenirs.py`.

**Signal « campagne terminée »** : le hub n'avait pas d'archivage de campagne ; c'est une action explicite du MJ,
« Terminer la campagne » (avec confirmation), qui pose `ended_at` sur la campagne une fois pour toutes.

- `POST /api/v1/campaigns/{uuid}/end` (`hub:write`, CSRF pour le cookie ; MJ de la campagne seul, 404 sinon) → `{ended_at}`.
  Idempotent : la première fois, le hub crée une ligne par version et langue (`players`/`gm` × `fr`/`en`, contrainte
  unique) et les écrit en arrière-plan, une à la fois ; redemandé, il ne réécrit **jamais** un livre prêt : il relance
  seulement ceux en échec ou coupés par un redémarrage. L'écriture en cours est suivie dans le processus du hub (une seule
  instance, comme aujourd'hui sur le NAS).
- `GET /api/v1/campaigns/{uuid}/souvenirs` (membre) → `{ended_at, items: [{version, lang, status, size}]}` ; `status` :
  `pending`, `ready`, `failed` (un `pending` sans écriture en cours, après un redémarrage, est montré `failed`). Un
  joueur ne voit que les versions `players`.
- `GET /api/v1/campaigns/{uuid}/souvenirs/{players|gm}/{fr|en}` → le PDF (pièce jointe, `no-store`), autant de fois que
  voulu. Droits revérifiés à chaque téléchargement : non-membre (ou exclu) 404, version `gm` demandée par un joueur 403,
  pas prêt 409.
- `GET /api/v1/me/souvenirs` → `{items: [{campaign_ref, name, names}], unseen}` : les souvenirs prêts que le membre n'a
  pas encore téléchargés.

**Contenu** : le livre du lot 2, encre normale, écrit **au nom du MJ** (jeton frais du MJ actif, le propriétaire d'abord) :
la version joueurs est donc exactement celle qu'un MJ exporte au lot 2 (résumés joueurs, images révélées seulement, aucun
texte du MJ envoyé à gm-agents) ; la version MJ porte « MJ seul » sur chaque page. gm-agents injoignable : la version
joueurs échoue (le MJ relance), la version MJ sort sans liaisons.

**Langue** (PDF-10) : le hub ne connaît pas la langue de chaque joueur (elle est choisie sur l'appareil) ; la plateforme
en a deux, le souvenir est donc écrit en français et en anglais, et chacun télécharge celui de la langue de son appareil.

**Avis aux membres** : dès qu'une version joueurs est prête, chaque membre actif reçoit un avis (table `souvenirnotice`),
effacé quand il télécharge un souvenir de la campagne.

**Stockage** : table `campaignsouvenir` (campagne, version, langue, statut, fichier PDF), migration `0017`, sauvegardée
avec la base du hub. Seul PDF conservé par le serveur.
