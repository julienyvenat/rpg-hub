# Journal de partie

Routes privées : `GET /api/v1/sessions/{uuid}/journal`,
`POST /api/v1/sessions/{uuid}/journal` et
`GET /api/v1/sessions/{uuid}/journal.md`. Lecture : `hub:read` et appartenance
courante. Écriture : `hub:append`, MJ humain ou service `table`/`gm-agents`
avec allocation MJ courante et présente dans son jeton. Cookies : Origin et
CSRF obligatoires pour POST. Les comptes exclus perdent immédiatement lecture
et export ; les sessions fermées gardent leur historique.

Une entrée contient `event_id` UUID, `type` (`message`, `narration`, `roll`,
`effect`), `text` (16 000 caractères maximum), `data` (objet JSON valide,
32 KiB UTF-8 maximum), `visibility` (`public`, `gm`, `owner`) et `owner_sub`.
La visibilité owner exige un utilisateur actif et membre courant de la
campagne ; les autres visibilités interdisent owner_sub. L'auteur provient
exclusivement de l'identité authentifiée. Les données source_ref, attribution
et provenance sont conservées telles que transmises.

Les séquences sont monotones par session et allouées sous transaction SQLite
exclusive ; une contrainte unique protège séquence et event_id par session.
Répéter event_id avec le même auteur et contenu rend l'entrée existante ;
modifier son contenu rend 409. Le même event_id dans une autre session est
indépendant. La validation PostgreSQL relève du ticket 09.

Les joueurs voient public et leurs entrées owner ; les MJ voient toutes les
entrées de leur session. Filtrage SQL avant total et pagination : limit 1–200,
défaut 50, offset positif ou nul, tri sequence croissant. Les entrées privées
et celles d'une autre session ne contribuent pas au total.

L'export applique la même visibilité, échappe HTML et syntaxe Markdown dans
le texte et les données, et fournit un téléchargement text/markdown no-store
avec nosniff. Il est limité à 1 000 entrées visibles et 1 MiB UTF-8 après
échappement ; dépassement : 422 export_too_large, sans export partiel.

Jets de la table : `data.source` vaut `manual` (vrai dé, faces lues par le joueur) ou `server` (dé virtuel tiré par la
table) ; la page du journal affiche l'icône correspondante (JU-17). Une correction de jet (JU-15) est une entrée `roll`
de plus dont `data.corrects` est le `roll_id` corrigé, avec `by` (`player` ou `gm`), `previous_total` et `total`.
