# Revue indépendante et sécurité — tâche 12

Verdict : **PASS**, le 2026-10-16, commit `a57f7bf`.
Reviewer indépendant du développeur.

Le client table-presence utilise une audience hub séparée de celle du client
table. PKCE, URI exacte, code atomique unique et session humaine sont conservés.
Le JWT est borné par purpose/session_ref/browser_ref/character_ref et scope
hub:state exact ; la façade limite ce grant au PUT presence de la session liée.
Les autres routes et MCP le refusent. Expiration, logout hub, compte désactivé,
exclusion, fermeture et réassignation sont contrôlés ; les machines restent
refusées. Les clients OAuth existants gardent leur politique.

Vérification indépendante : `pytest -q tests/test_table_presence.py
tests/test_database.py tests/test_campaigns.py` : **20 PASS, zéro skip,
en25,04s**. Vrai issuer/JWKS et cookies humains, deux sujets/deux sessions,
heartbeat après95s sans lobby, contraintes de claims, PKCE/URI/rejeu,
isolation des routes, révocations et migrations/adoption de schéma vérifiés.
Le code de la migration0002 et de l'autorité partagée a été relu.

Suite globale développeur : 72 PASS, 2 skips PostgreSQL non configuré.
Le reviewer n'a pas répété cette suite ni validé PostgreSQL pour cette migration.
Les fichiers .aideignore/.claudeignore préexistants ont été laissés intacts.

Ce PASS concerne le grant hub et son enforcement. Le BFF table doit encore
comparer le sub reçu avec sa session locale, garder les JWT au serveur et
prouver le parcours navigateur à deux joueurs au ticket10 ; aucune UI complète
ni absence de JWT dans une future UI n'est déduite de cette seule revue.
