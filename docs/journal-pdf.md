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
Le journal souvenir de fin de campagne (lot 3) sera le seul PDF conservé.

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
