# Fournisseurs d'IA en production (lots 0 à 3)

CDC « Fournisseurs d'IA en production » (FIP-1 à FIP-16, FIP-23, FIP-24). En production, la plateforme ne fournit aucune IA :
le MJ IA d'une partie tourne avec la clé ou l'abonnement d'un membre qui a donné son accord.

## « Mes fournisseurs d'IA » (lot 0)

Page `/profile/ai` du hub. Chaque membre enregistre **une fois** :

- une clé **Claude API** et/ou une clé **OpenRouter** (la clé OpenRouter peut aussi servir à ses images et voix dans
  rpg-media, case « Utiliser aussi pour mes images et voix », FIP-24 ; le fournisseur local reste prioritaire) ;
- la déclaration « je prête mon abonnement Claude » (aucune clé : l'abonnement sert depuis l'application Claude du membre,
  par la passerelle MCP, voir `/profile/claude`).

| Route (navigateur connecté, cookie ; écritures avec Origin et CSRF) | Effet |
|---|---|
| `GET /api/v1/me/ai-providers` | `{items: [{kind, last4, media, updated_at, tested_at, test_result}], keys_enabled, models}` |
| `PUT /api/v1/me/ai-providers/{claude_api\|openrouter}` `{api_key?, media?}` | enregistre ou remplace la clé, change la case médias |
| `PUT /api/v1/me/ai-providers/claude_subscription` `{}` | déclare le prêt de l'abonnement |
| `POST /api/v1/me/ai-providers/{kind}/test` | « Tester » : `valid`, `refused`, `no_credit` ou `unavailable` |
| `DELETE /api/v1/me/ai-providers/{kind}` | « Supprimer » : effacement immédiat et définitif de la ligne |

Sécurité (FIP-7) : la clé est chiffrée (Fernet) avec la clé maître `HUB_PROVIDER_KEY_FILE` (fichier privé 0600 hors base,
lu par `rpg_kit.secrets`), puis **jamais renvoyée** : réponses, erreurs de validation et journaux ne contiennent que les
4 derniers caractères. Ces routes refusent tout jeton bearer (403) : ni un client MCP ni un service ne lit ou n'écrit une
clé de membre. Sans clé maître, la page s'affiche avec `keys_enabled: false` et l'enregistrement répond 503
`provider_keys_disabled`.

« Tester » fait un appel minimal : OpenRouter `GET /api/v1/key` (gratuit, `limit_remaining <= 0`, 402, ou solde du compte `GET /api/v1/credits` à zéro = crédit
épuisé) ; Claude API `POST /v1/messages` avec 1 jeton de sortie sur `claude-haiku-5-5` (400 « credit balance » ou 402 =
crédit épuisé). 401/403 = clé refusée ; autre réponse ou réseau = indisponible.

## Désignation et accords (lot 1)

À la création d'une partie avec MJ IA, `POST /api/v1/games` accepte `ai: {mode, model}` : `mode` parmi
`claude_subscription`, `claude_api`, `openrouter` (FIP-1) et `model` dans la liste courte `GET /api/v1/games/ai-models`
avec le coût estimé d'une séance (FIP-5 ; `null` pour l'abonnement). Le fournisseur est l'hôte lui-même par défaut (FIP-11)
et son accord lui est demandé comme à tout membre désigné.

La configuration (table `campaignaiconfig`) vaut pour **toutes les séances de la campagne**. Entre deux séances (aucune
séance `running`, FIP-2), l'hôte change depuis le salon la façon, le modèle, le membre fournisseur (lui-même ou un membre
actif de la campagne) et jusqu'à 4 relèves ordonnées : `PUT /api/v1/games/{id}/ai`
`{mode, model, provider_id?, fallback: [{user_id, mode, model}]}`. Séance en cours : 409 `ai_config_locked`.

Un accord porte sur des **termes** : la liste des [façon, modèle] pour lesquels le membre est désigné. Changer la façon
ou le modèle d'un membre lui redemande son accord pour toutes les séances à venir ; l'ancien ne sert plus. Chaque membre
désigné sans accord valable pour une séance à venir (ouverte ou planifiée) et ces termes reçoit une **demande** (FIP-12) ; planifier une nouvelle
séance redemande les accords limités à une séance. Badge « Fournisseurs d'IA » dans la navigation et liste sur la page. `GET /api/v1/me/ai-requests`, puis `POST /api/v1/me/ai-requests/{id}`
`{decision: accept|refuse|withdraw, scope: game|campaign}` : accepter pour la partie ou toute la campagne (FIP-13),
refuser, ou retirer son accord à tout moment (FIP-14). Accepter exige d'avoir enregistré la clé ou déclaré l'abonnement
de la façon demandée (409 `provider_missing`) ; une demande périmée (séance close, termes remplacés depuis, `closed: true`) ne s'accepte plus (409) et ne compte pas dans
`pending`.

Le salon de l'hôte (`GET /api/v1/games/{id}`) porte `ai: {mode, model, provider, fallback, pending, ready, session_id,
editable, members}` pour la séance du salon (la prochaine si elle est close) : qui fournit, son accord, qui n'a pas
répondu ; **aucun montant** (FIP-23). Tant que le fournisseur principal n'a pas accepté, aucune voie ne fait passer une
séance en cours : `POST /start` et `PATCH /api/v1/sessions/{id} {state: running}` répondent 409 (détail
`ai_provider_pending`). Une partie MJ IA créée sans `ai` (préprod,
parties d'avant) garde le fournisseur configuré dans gm-agents.

## Plafonds et coûts (lot 2)

Chaque membre fixe sur la même page ses **plafonds par séance et par mois** (FIP-15), valables pour toutes les parties qui
utilisent ses clés ; sans réglage : 5 $ par séance, 20 $ par mois. Les montants sont en dollars, la monnaie des factures
Claude API et OpenRouter, et ce sont des **coûts estimés** (tarifs publics × usage renvoyé par le fournisseur), pas une
facture.

| Route (navigateur connecté, cookie ; écritures avec Origin et CSRF ; jeton bearer refusé) | Effet |
|---|---|
| `GET /api/v1/me/ai-usage` | plafonds, dépense du mois, coûts par partie et par séance (appels, jetons, coût estimé), alertes |
| `PUT /api/v1/me/ai-limits` `{session_usd, month_usd}` | change les plafonds (> 0, ≤ 100 000) |
| `POST /api/v1/me/ai-alerts/seen` | marque les alertes comme vues (la page le fait à l'ouverture) |

**Avant chaque appel** du MJ IA avec la clé d'un membre, gm-agents réserve l'estimation de l'appel (pire cas avec marge) :
le hub refuse si la dépense de la séance ou du mois, réservations en cours comprises, la dépasserait (409, détail
`provider_session_cap` ou `provider_month_cap`) ; rien n'est alors envoyé au fournisseur. **Après l'appel**, gm-agents
renvoie l'usage du fournisseur (jetons) et le coût calculé, qui remplace l'estimation (rapprochement). Un appel jamais
rapproché (gm-agents arrêté en plein appel) reste compté à son estimation : on se trompe du côté du membre.

À **80 %** d'un plafond (séance ou mois) une alerte est posée pour le seul membre qui paie (FIP-16), et une seconde
(« plafond atteint », seuil 100) dès qu'un appel est refusé par ce plafond ; chacune une fois par plafond et par période : badge « ! » sur « Fournisseurs d'IA » dans la navigation (`alerts` de `GET /api/v1/me/ai-requests`) et
message sur la page. Personne d'autre ne voit un montant : ni l'hôte, ni les joueurs, ni le salon (FIP-23).

## Services : texte chiffré seulement

Toutes ces routes demandent un jeton machine `hub:membership`, sans en-tête Origin.

`POST /api/v1/ai-providers/credential` `{user_id, kind, purpose, session_id?, campaign_id?, model?, estimate_usd?}` renvoie
`{user_id, kind, ciphertext, last4}`, le **texte chiffré** que l'appelant déchiffre au moment de l'appel avec la même clé
maître :

- `purpose: media`, client `media` seulement : clé OpenRouter cochée pour les médias (FIP-24) ;
- `purpose: game`, client `gm-agents` seulement (lot 3) : membre actif désigné dans la configuration de la campagne
  avec cette façon, **accord accepté** sur ces termes pour la séance ou la campagne, séance ouverte ou en cours (FIP-12). Sinon
  403 ; clé absente : 404. `estimate_usd` est obligatoire (422 sans) : l'estimation est réservée sous les plafonds du
  membre et la réponse porte `reservation`, à rapprocher ensuite.
- `purpose: transcription`, client `media` seulement (saisie vocale, lot 3, SV-5) : la clé OpenRouter **du joueur qui
  parle**, cochée pour ses médias (FIP-24), membre actif de `campaign_id` (obligatoire) pendant une séance ouverte ou en
  cours. `estimate_usd` obligatoire : réservée sous **ses** plafonds par séance et par mois, comme un appel du MJ IA
  (`kind` de la consommation : `transcription`), réponse avec `reservation`. Sinon 403 ; clé absente : 404 ; plafond :
  409 `provider_session_cap` / `provider_month_cap`. Le joueur a accepté l'envoi de son audio sur l'écran de la table.

`POST /api/v1/ai-providers/usage` `{reservation, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens,
cost_usd}` rapproche une réservation, une seule fois (409 ensuite) : gm-agents celles du MJ IA, rpg-media les
transcriptions, chacun les siennes seulement (403 sinon).

`POST /api/v1/ai-providers/selection` `{session_id}` (gm-agents) : `{session_id, campaign_id, configured}` et, si l'hôte a
choisi un fournisseur, `{state, mode, model, chain: [{user_id, username, mode, model, model_name, usable}]}` : le fournisseur principal
puis la relève, chacun avec `usable` (membre actif, clé ou abonnement présent, accord accepté pour cette séance) et le nom
du membre et du modèle, que gm-agents reprend pour annoncer la relève à la table (lot 4, « Le MJ IA continue avec la clé de Léa »). Ni
clé ni montant.

## Transparence pour les joueurs (lot 5)

Tous les joueurs voient quel fournisseur et quel modèle font tourner le MJ IA, et avec la clé ou l'abonnement de qui
(FIP-21), et à qui partent les échanges de la partie (FIP-22) ; jamais un montant (FIP-23). Projection `ai_provider`
`{mode, model, model_name, member, user_id, recipient: anthropic|openrouter, accepted}` (le fournisseur principal ;
`null` pour une partie MJ humain ou sans choix de l'hôte), dans :

- la place du joueur `GET /api/v1/games/{id}/seat` : encadré « Le MJ IA de la partie » (« MJ IA : Claude Sonnet 5.5, clé
  de Marc »), avertissement sur l'envoi des échanges et bouton « Quitter la partie » (FR + EN), qui retire le joueur de
  la campagne (`DELETE /api/v1/campaigns/{id}/members/{lui-même}`) ;
- le contexte de séance `GET /api/v1/sessions/{id}/context` (REST et MCP), que la table lit pour son salon et ses écrans ;
  pendant la partie, la table annonce ensuite chaque relève (rpg-table, `docs/host-console.md`).

## Migration depuis rpg-media

`rpg-media export-provider-keys` rechiffre les anciennes clés OpenRouter de media avec la clé maître ;
`rpg-hub import-provider-keys <fichier>` les reprend (une clé déjà saisie dans le hub l'emporte, sans changer son usage pour les médias). Procédure :
`rpg-platform/docs/deploiement/07-migration-production.md`.

## Tests

`tests/test_ai_providers.py` (clé jamais renvoyée ni journalisée, « Tester », rôles membre/hôte/joueur, accords, texte
chiffré pour les services, import), `tests/test_ai_costs.py` (plafonds vérifiés avant l'appel, rapprochement, alerte à
80 % pour le seul payeur, plafond du mois sur toutes les parties, aucun montant pour l'hôte et les joueurs, sélection),
`tests/test_ai_transparency.py` (lot 5 : fournisseur, modèle et membre vus par chaque joueur, destinataire des échanges,
quitter la partie, nom des membres de la chaîne pour la relève ; aucun montant) et `tests/test_ai_providers_browser.py` (parcours à 390 px : enregistrer une clé, créer
une partie, accepter la demande).
