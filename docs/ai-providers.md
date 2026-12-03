# Fournisseurs d'IA en production (lots 0 et 1)

CDC « Fournisseurs d'IA en production » (FIP-1 à FIP-14, FIP-24). En production, la plateforme ne fournit aucune IA :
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

## Services : texte chiffré seulement

`POST /api/v1/ai-providers/credential` `{user_id, kind, purpose, session_id?}`, jeton machine `hub:membership`, sans
en-tête Origin. Renvoie `{user_id, kind, ciphertext, last4}`, le **texte chiffré** que l'appelant déchiffre au moment de
l'appel avec la même clé maître :

- `purpose: media`, client `media` seulement : clé OpenRouter cochée pour les médias (FIP-24) ;
- `purpose: game`, client `gm-agents` seulement (lot 3) : membre actif désigné dans la configuration de la campagne
  avec cette façon, **accord accepté** sur ces termes pour la séance ou la campagne, séance ouverte ou en cours (FIP-12). Sinon
  403 ; clé absente : 404.

## Migration depuis rpg-media

`rpg-media export-provider-keys` rechiffre les anciennes clés OpenRouter de media avec la clé maître ;
`rpg-hub import-provider-keys <fichier>` les reprend (une clé déjà saisie dans le hub l'emporte, sans changer son usage pour les médias). Procédure :
`rpg-platform/docs/deploiement/07-migration-production.md`.

## Tests

`tests/test_ai_providers.py` (clé jamais renvoyée ni journalisée, « Tester », rôles membre/hôte/joueur, accords, texte
chiffré pour les services, import) et `tests/test_ai_providers_browser.py` (parcours à 390 px : enregistrer une clé, créer
une partie, accepter la demande).
