# Interface principale

React 19, TypeScript, Vite et Tailwind compilent les ressources locales dans
`frontend/dist`. Aucun CDN, police distante ou stockage navigateur de jeton.
FastAPI sert les routes `/login`, `/register`, `/dashboard`, `/campaigns/{uuid}`,
`/sessions/{uuid}/lobby` et `/sessions/{uuid}/journal`, ainsi que `/assets`.
L'API conserve ses erreurs JSON et ne tombe jamais sur le fallback HTML.

```sh
npm ci --prefix frontend
npm run --prefix frontend build
rpg-hub serve
```

`HUB_FRONTEND_DIR` permet de changer le répertoire compilé (chemin filesystem).
Sans build, l'API et healthz restent disponibles, les pages HTML rendent 503.
Le build doit précéder le démarrage FastAPI. Pour le développement Vite,
`npm run --prefix frontend dev` proxifie `/api` vers `127.0.0.1:8000` ; configurez
`HUB_ORIGIN=http://127.0.0.1:5173` et `HUB_DEVELOPMENT=true` sur le backend.

Le navigateur charge `/auth/me?optional=true` (200 et utilisateur nul sans
session ; `/auth/me` reste 401 par défaut), conserve uniquement l'utilisateur et le CSRF
**en mémoire**, et utilise fetch `credentials: same-origin`. Toute mutation
reçoit le CSRF courant. Une erreur 401 efface la session UI et renvoie au login.
Origin est ajouté par le navigateur, jamais simulé par le code frontend.
Les invitations reçues par URL sont retirées de l'historique de `/register`.
Les pages HTML ont CSP sans scripts/styles inline, Referrer-Policy no-referrer
et nosniff ; les APIs privées gardent no-store.

Fonctions : connexion et inscription par invitation, dashboard paginé,
création et acceptation de campagnes, fiches liées via characters et association
validée côté serveur, roster paginé, invitations MJ, planification, transitions
versionnées et voix, lobby pollé toutes les 15 s avec annulation à la sortie,
présence renouvelée toutes les 30 s, journal paginé et export filtré.
Le mode IA conserve le MJ humain administrateur. Les liens d'univers, fiches
et règles proviennent d'origines fixes validées côté serveur dans
`GET /api/v1/ui/config` : `HUB_CHARACTERS_ORIGIN`, `HUB_CODEX_ORIGIN`,
`HUB_RULES_ORIGIN`. HTTPS requis hors loopback en développement.
Ces liens ne transmettent aucun JWT ; chaque service gère son propre SSO.

« Nouvel univers » (lot 4) : le tableau de bord propose une seule entrée vers
`{HUB_CODEX_ORIGIN}/studio?nouvel-univers`, où le Studio codex enchaîne les quatre
points de départ (exemple, import, génération IA, de zéro), la vérification des
fiches et la liste « prêt à jouer ». Son bouton « Lancer une partie » revient sur
`/dashboard?universe=codex:universe/<slug>&edition=<édition>` : le formulaire
« Nouvelle aventure » est prérempli. Les valeurs hors format (référence codex,
identifiant d'édition, 128 caractères) sont ignorées ; rien n'est créé sans clic.

Les références de fiches sont canoniques `characters:character/<identifiant>`
pour association, stockage, présence et contexte. Un préfixe absent est refusé.

Les services codex/characters restent requis pour les validations réelles.
Les E2E utilisent les validateurs réels avec un transport HTTP strict injecté
pour les services externes et une base temporaire,
mais des comptes, cookies, CSRF et règles de journal réels.

```sh
npm run --prefix frontend test
npm run --prefix frontend build
# Si nécessaire : cd frontend && npx playwright install chromium
HUB_TEST_PYTHON=/chemin/vers/python npm run --prefix frontend test:e2e
```

`HUB_TEST_CHROMIUM` peut pointer vers un Chromium existant. Le scénario E2E
utilise deux contextes distincts à 390 px, vérifie les étapes de jeu, l'absence
de débordement et de requêtes externes, le journal MJ filtré et le refus CSRF.
Les tests FastAPI vérifient les headers, routes HTML et assets, frontières API,
configuration des liens et le comportement sans build.
