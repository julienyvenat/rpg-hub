# API métier et MCP hub

Campagnes, sessions et journal REST sont disponibles sous `/api/v1` et décrits
par `/api/openapi.json`. Les projections et l'identité courante sont partagées
avec MCP ; aucun modèle de stockage n'est envoyé automatiquement. Paramètres
query inconnus ou répétés refusés422, lang en/fr par défaut en pour les vues
localisées, pages limit1–200/offset>=0. Le journal conserve les textes de l'auteur
sans traduction. PATCH versionné refuse une version booléenne.

SDK Python officiel `mcp>=2.3,<3`, Streamable HTTP à `/mcp` sans redirection,
stateless JSON avec lifecycle intégré au lifespan FastAPI et stdio via
`rpg-hub mcp`. Conception vérifiée avec les guides officiels
[ASGI](https://py.sdk.modelcontextprotocol.io/run/asgi/) et
[middleware](https://py.sdk.modelcontextprotocol.io/advanced/middleware/).
Le body HTTP MCP est limité à256KiB avant dispatch SDK. L'allowlist Host contient
l'origine hub configurée et loopback ; Origin navigateur accepte uniquement
`HUB_ORIGIN`. Ce contrôle DNS-rebinding s'ajoute à l'identité et aux droits.

| Outil | Arguments | Droits / résultat |
|---|---|---|
| get_campaign | ident UUID local, lang=en/fr | hub:read, membre actuel ou machine allouée ; projection identique GET campagne |
| get_session_context | ident UUID local, lang=en/fr, limit=50, offset=0 | hub:read, droits actuels ; projection identique GET context, roster filtré avant pagination ; `scenario_ref` du lancement de la partie, repris par les séances suivantes de sa campagne (ou null), lu par la table et l'IA de mémoire ; `demo` vrai pour une partie de démo du hub (campaigns.md) |
| read_log | ident UUID local, limit=1-200 (50), offset=0 | hub:read ; projection identique GET /journal (MJ ou service alloué MJ : tout ; joueur : public et ses entrées) ; lu par l'IA de mémoire pour une séance de MJ humain |
| get_table_limits | ident UUID local, lang=en/fr (en) | hub:read ; **service gm-agents alloué MJ seulement** (hôte, joueur, autre service : refus) ; projection identique GET /limits/table : lignes et voiles (thèmes id + label) et textes libres de tous les membres actifs, regroupés sans nom ni compte (garde-fous GF-3) |
| append_log | ident UUID local, body identique POST journal | hub:append, MJ humain ou machine gm-agents/table allouée MJ ; entrée identique REST |
| get_character_engagement | ident UUID campagne, character_ref | hub:read, machine allouée MJ à la campagne uniquement ; projection identique GET character-engagement |

Les outils acceptent des UUID sans préfixe ; leurs réponses gardent les clés
stables campaign/session/log. Seuls ces quatre outils sont publiés, aucun outil
admin, compte, reset ou émission de token. Le schema SDK valide arguments,
langues, bornes et body extra-forbid. Une clé d'argument inconnue est refusée.
Mêmes event_id/auteur/contenu sont idempotents entre REST et MCP ; modifier
le contenu produit conflict. Métadonnées source_ref/attribution/provenance
transmises dans les événements sont conservées, aucune licence inventée.

HTTP exige `Authorization: Bearer` audience rpg-hub, même avec un cookie hub.
Le scope exact ne suffit pas : compte/service actif, grants toujours autorisés,
adhésion et allocation campagne relues à chaque appel. Une exclusion, un retrait
d'allocation ou une révocation bloque également un ancien JWT encore signé.
Les tokens utilisateur restent distincts des machines, sans usurpation de sub.

Stdio recharge le fichier `RPG_TOKEN_FILE` à chaque outil, lu par
`rpg_kit.secrets.read_token_file`. Fichier régulier privé mode600 (ou400)
appartenant à l'utilisateur du processus, dans un dossier lui appartenant non
modifiable par groupe/autres, jamais symlink/FIFO, chemin sans composant `.`/`..`
(`./hub.token` refusé), jeton ASCII sans espace interne, maximum16KiB. Les erreurs n'exposent ni
contenu ni chemin. Aucune valeur de token dans arguments/stdout/logs. Exemple :

```sh
RPG_TOKEN_FILE=/chemin/prive/hub.token rpg-hub mcp
```

Chaque résultat métier est un CallToolResult avec texte JSON et structuredContent.
Les refus métier ont isError=true et la même enveloppe `{error,request_id}`
que REST. Les validations SDK sont normalisées avant d'exposer leurs messages
pour ne jamais renvoyer une valeur confidentielle. Les erreurs de protocole
JSON-RPC/MCP restent gérées par le SDK. Discovery/list_tools expose uniquement
les schemas des quatre outils, sans données de campagne.

HTTP réutilise X-Request-ID UUID ; chaque invocation stdio reçoit son UUID.
Logs JSON UTC sur stderr avec noms d'outils fermés, statut et durée, sans
texte de journal, argument, cookie ou token. stdout reste réservé au protocole.

Validation : `tests/test_mcp.py` teste REST/MCP équivalents, conflit/idempotence,
non-fuite sessions/campagnes, scopes, cookie seul refusé, exclusion/allocation/
grants/révocation, limites, erreurs sans sentinelle, requêtes inconnues,
Host/Origin, token relu/permissions/symlink/FIFO, vrai ClientSession stdio et
logs sûrs avec UUID distincts. Les tests intégration sibling services restent
exécutables via l'extra `.[integration]` documenté dans identity.md.
