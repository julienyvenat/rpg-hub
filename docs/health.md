# Page santé : page admin, voyant des membres et message manuel

CDC « Page santé de la plateforme », lots 2 (SA-4 à SA-12, SA-10b, SA-10c) et 3 (SA-1 à SA-3). Le hub lit le collecteur `rpg-sante`
(rpg-platform `sante/README.md`), qui n'a aucune route publique ; il n'en garde rien en base, sauf le message manuel.

## Réglages

| Variable | Rôle |
|---|---|
| `HUB_SANTE_URL` | adresse interne du collecteur (`http://rpg-sante:8000`, réseau `sante`) ; vide = voyant « état inconnu » |
| `HUB_SANTE_API_TOKEN` | jeton de l'API du collecteur (`SANTE_API_TOKEN` du `.env`) ; jamais journalisé ni renvoyé |

Chaque lecture du collecteur est bornée à 1,5 s au total : la page admin s'affiche en moins de 2 s, collecteur muet
compris. Une lecture en échec arrête les suivantes.

## Voyant des membres (lot 3)

`GET /api/v1/health/status`, pour tout compte connecté (cookie) ou un jeton de service `hub:read` (la table) :

```json
{"level": "green|orange|red|unknown", "message": {"fr": "…", "en": "…"},
 "notice": {"text": "…", "ends_at": "2026-12-06T22:00:00.000Z"} | null, "computed_at": "…" | null}
```

Le voyant est gardé 10 s. Il vaut `unknown` (phrase « État de la plateforme inconnu pour le moment. ») si le collecteur
n'est pas configuré, ne répond pas, répond mal, ou si son calcul a plus de 90 s : jamais un faux vert. Le message manuel
reste affiché même collecte tombée, jusqu'à sa date de fin. Le hub montre le voyant sous l'en-tête de chaque page ; la
phrase n'apparaît en clair que hors du vert.

## Page admin (lot 2)

Page `/admin/sante`, en français, lien « Santé » visible du seul admin. Pour tout autre compte, la page affiche « Page
introuvable » et l'API répond 401 (sans compte) ou 403 (compte non admin, ou tout jeton `Authorization`, même celui de
l'admin : seule sa session navigateur ouvre la page). Aucun outil MCP ni événement de la table ne donne accès au détail.

| Route | Rôle |
|---|---|
| `GET /api/v1/admin/health/overview` | voyant et raison par service, services (en ligne, temps de réponse, version, dernier redémarrage, base, mesures : stockage des médias, files, carte graphique, fournisseurs d'IA, parties et connexions, temps d'ouverture des tables et de changement de vue de la dernière heure : nombre, médiane, maximum, objectif, mesures au-delà ; CDC Accès rapide aux tables, ART-6, SA-10b), dernière sauvegarde, état de la CI de `main` par dépôt (`ci`, relayé de `GET /api/v1/ci` du collecteur ; `null` si le collecteur ne la donne pas ; CDC Intégration continue, CI-8, SA-10c), message manuel ; `collector: unavailable` si le collecteur ne répond pas |
| `GET /api/v1/admin/health/logs?service=&level=&session_id=&user=&request_id=&since=&until=&limit=` | journaux du collecteur ; `user` = nom du compte du joueur (traduit en identifiant) ; `level` = gravité minimale ; 503 `health_unavailable` si le collecteur ne répond pas |
| `PUT /api/v1/admin/health/notice` | `{text (1 à 500 caractères), ends_at (dans le futur)}` : publie ou remplace le message (CSRF) |
| `DELETE /api/v1/admin/health/notice` | retire le message (CSRF) |

Dans les journaux, un clic sur un identifiant de requête filtre tous les services sur cette requête ; un clic sur une
partie filtre sur la partie.

## Signalements des joueurs (messages d'erreur guidés, lot 4)

« Signaler un problème » (ME-8 à ME-10) : un lien en pied de chaque page du hub, et un bouton sur chaque écran de la
table (joueur, MJ, console de l'hôte). Le joueur écrit une phrase s'il le veut ; l'écran envoie la partie ouverte et
l'identifiant de sa dernière requête en échec. Il lit « Merci, c'est transmis. » : aucune réponse automatique n'est promise.

| Route | Rôle |
|---|---|
| `POST /api/v1/reports` | `{screen: player\|host\|gm\|hub, text? (≤ 1 000), session_id?, request_id?, capture?, state?}` (cookie + CSRF, ou jeton `hub:append`) ; le hub ajoute le compte et l'heure ; 201 `{id, at, number}` |
| `GET /api/v1/admin/health/reports` | admin seul (mêmes règles que la page) : `{groups: [{session_id, minute, count, items: [{id, at, user_id, username, session_id, screen, request_id, text, logs, number, capture, state}]}]}` (`capture` : booléen) |
| `GET /api/v1/admin/health/reports/{number}/capture` | admin seul, session navigateur : l'image (`no-store`, `nosniff`, CSP `default-src 'none'`) ; 404 si décochée, purgée ou inconnue |

- La table signale pour le joueur qu'elle a authentifié : jeton de service `service/table` (`hub:append`, déjà accordé),
  avec `user_id` et `session_id` obligatoires ; le joueur doit être membre actif de la partie (sinon 404). Aucun autre
  service ne signale (403). Un compte ne signale que pour lui-même (`user_id` refusé, 422).
- Ni contexte de la partie, ni clé. Une clé ou un mot de passe collé dans la phrase ou présent dans l'état technique est
  masqué (`[redacted]`) avant d'être gardé. Aucun outil MCP ni événement ne lit les signalements.
- Capteur de bugs (v1.1, ME-17 à ME-20) : à l'ouverture du formulaire, l'écran prend une capture de la page telle que la
  personne la voit (bibliothèque `html-to-image`, JPEG d'environ 2 millions de pixels au plus), la montre et la joint
  sauf si la case est décochée. `capture` est une URL `data:image/png|jpeg|webp;base64,…` de 2 Mo au plus, dont le
  contenu doit porter la signature du type annoncé (422 sinon) ; elle est gardée à part (`reportcapture`).
  `state` = `{viewport: {width, height, ratio}, browser, version, errors: [{at, text}] (≤ 20), events: [{at, text}] (≤ 30)}`,
  aucun autre champ (422) : les erreurs sont des codes HTTP et d'erreur avec leur identifiant de requête, les événements
  des chemins de page (hub) ou des types d'événement de la partie (table), jamais leur contenu. `version` vient du service
  qui sert l'écran (`RPG_VERSION`) : le hub la met pour ses pages et refuse celle d'un compte ; la table donne la sienne.
- Une capture d'écran de MJ peut montrer des secrets : comme tout signalement, seule la session navigateur de l'admin
  l'ouvre (ni la personne qui a signalé, ni un jeton). Une capture de joueur n'est que sa page, qui ne reçoit que ce que
  voit son personnage.
- Le numéro (« Signalement n° 42 ») vient d'un compteur (`reportcounter`) : il n'est jamais réutilisé, même après la
  purge à 30 jours.
- Signalements en masse : 5 par compte et par minute au plus (429 `rate_limited`) ; la page admin les regroupe par
  partie et par minute (200 derniers). Ils sont gardés 30 jours.
- `logs` est le filtre des journaux du moment : `{request_id}` s'il est connu, sinon `{session_id}` (ou `{user}`) avec
  `since = at − 2 min` et `until = at + 2 min`. « Journaux du moment » l'applique à la section Journaux.
- « Créer une tâche Paperclip » (v1.3, SA-12b, admin seul, page `/admin/sante` ; aucune route ni accès nouveau côté
  serveur) : le bouton de chaque signalement **copie** un texte de tâche puis ouvre Paperclip dans un nouvel onglet ;
  l'admin crée la tâche et colle (Paperclip n'ouvre pas de tâche préremplie). Sans clic, rien ne sort du hub : ni
  presse-papiers, ni onglet, ni requête vers une autre origine. Le texte ne reprend que : la phrase (ou « Sans phrase »),
  « Signalement n° N », l'écran et l'heure, la partie et la requête, l'état technique (écran, navigateur, version,
  erreurs, événements) et le lien `<hub>/admin/sante?request_id=…&session_id=…&since=…&until=…` vers les journaux
  (la page lit ces paramètres à l'ouverture, comme « Journaux du moment »). Ni nom de compte (le filtre `user` n'est
  pas mis dans le lien), ni jeton, ni cookie ; les clés sont déjà masquées (`[redacted]`) par le serveur. La capture
  n'est jamais jointe (ME-20) : le texte dit seulement « Capture : dans le hub (non jointe) ».
- L'adresse de Paperclip n'est pas une variable de déploiement : demandée au premier clic (http ou https seulement),
  gardée dans le navigateur de l'admin (`localStorage`, `hub-paperclip-url`), modifiable par « Changer l'adresse ».
- Le hub sert `/admin/sante` comme les autres pages de l'application (la page et l'API vérifient le rôle admin) : le lien des
  journaux s'ouvre donc dans un nouvel onglet, et un rechargement de la page ne donne plus 404.
