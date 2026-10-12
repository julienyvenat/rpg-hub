# Revue indépendante — tâche 07

Résultat : **PASS**, le 2026-10-12, après correctif.
Reviewer distinct du développeur. Commits revus :
`1933eb2288cf8f888f0c8ab3e128ec66c7be5143` et
`427e24cd59c774e3538b9184226c5498e369c359`.

Connexion et inscription sur invitation, campagnes et dashboard, liens
characters/codex/rules approuvés, association de personnage, lobby,
planification/transitions/voix, journal et export conformes au ticket.
Ressources locales, cookies et CSRF en mémoire, routes SPA bornées,
CSP sans inline et frontière API relus.

La première revue a reproduit une incompatibilité réelle entre référence
characters de l'association et du lobby, masquée par les doubles E2E.
Le correctif impose `characters:character/<identifiant>` dans API et domaine,
adapte les placeholders UI et utilise les vrais validateurs avec transport
HTTP strict dans les E2E. La régression prouve association200 puis présence200,
formats courts422 sans requête fournisseur, JWT audience/propriétaire exacts.
Aucun défaut bloquant restant identifié.

Validation relancée indépendamment :

- `npm run --prefix frontend build` : PASS.
- `npm run --prefix frontend test` : 5 PASS.
- `/tmp/rpg-hub-ticket06-env/bin/python -m pytest -q` : 40 PASS en53,62s.
- Playwright avec Chromium : 2 PASS en11,6s ; deux comptes à390px,
  aucune erreur console, requête externe ou débordement, CSRF et isolation.
- `git show --format= --check 427e24c` : PASS.

Capture `/tmp/rpg-hub-frontend-390.png` inspectée : lisible à390px.
Le warning backend concerne la dépréciation httpx dans Starlette TestClient.
Les services distants sont simulés au niveau HTTP uniquement : cette revue
ne revendique pas de SSO entre les UI externes, suivi par le ticket03.

Ticket07 done et Objectif actualisé (updated, Historique et Dernier état connu)
par le reviewer dans la mémoire externalisée.
