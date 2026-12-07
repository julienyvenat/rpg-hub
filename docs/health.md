# Page santé : page admin, voyant des membres et message manuel

CDC « Page santé de la plateforme », lots 2 (SA-4 à SA-12) et 3 (SA-1 à SA-3). Le hub lit le collecteur `rpg-sante`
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
| `GET /api/v1/admin/health/overview` | voyant et raison par service, services (en ligne, temps de réponse, version, dernier redémarrage, base, mesures : stockage des médias, files, carte graphique, fournisseurs d'IA, parties et connexions), dernière sauvegarde, message manuel ; `collector: unavailable` si le collecteur ne répond pas |
| `GET /api/v1/admin/health/logs?service=&level=&session_id=&user=&request_id=&since=&until=&limit=` | journaux du collecteur ; `user` = nom du compte du joueur (traduit en identifiant) ; `level` = gravité minimale ; 503 `health_unavailable` si le collecteur ne répond pas |
| `PUT /api/v1/admin/health/notice` | `{text (1 à 500 caractères), ends_at (dans le futur)}` : publie ou remplace le message (CSRF) |
| `DELETE /api/v1/admin/health/notice` | retire le message (CSRF) |

Dans les journaux, un clic sur un identifiant de requête filtre tous les services sur cette requête ; un clic sur une
partie filtre sur la partie.

## Signalements des joueurs (emplacement)

« Signaler un problème » est livré par le CDC « Messages d'erreur guidés ». La page admin a déjà sa section ; le
contrat prévu pour la relier aux journaux :

- le joueur envoie `POST /api/v1/reports` `{text (≤ 1 000), session_id?, request_id?}` ; le hub ajoute l'auteur et
  l'heure, et ne garde que du texte (aucune capture, aucun contenu privé) ;
- la page admin lit `GET /api/v1/admin/health/reports` : `{items: [{id, at, user_id, username, session_id,
  request_id, text}]}` ;
- chaque signalement ouvre les journaux avec `request_id` s'il est connu, sinon `session_id` (ou `user`) et la fenêtre
  `since = at − 2 min`, `until = at + 2 min`.
