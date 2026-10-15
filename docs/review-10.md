# Revue finale indépendante — rpg-hub

Verdict final : **PASS fonctionnel et sécurité**, actualisé le 2026-10-15.
Code applicatif final inchangé : `dcbb8fe` ; validation Docker reproductible
`3bd2848` et correction documentaire des prérequis `90faacc` relues.
Runtime Docker indépendant PASS : [review-09.md](review-09.md), commit `48325c1`.
Sécurité finale distincte du 13 octobre **PASS**, toujours applicable au code
applicatif et à la configuration inchangés : [security-review-10.md](security-review-10.md),
commit `bc0ce79` (11 tests ciblés et 2 adversariaux PostgreSQL PASS),
complétant la [sécurité identité/SSO 03](security-review-03.md).
Le reviewer est distinct du développeur.

Toutes les tâches 01–09 sont done avec revue indépendante PASS ; les commits
Dev et les preuves ont été vérifiés. Les corrections détectées en revue
(incohérence de références characters 07) ont été commitées puis revalidées.

| Tâche | Preuve de livraison/revue |
|---|---|
|01 Spec | 59b6c3e puis 8df62a6, PASS documentaire dans ticket 01|
|02 Comptes/invitations|44acd0b, revue fonctionnelle et sécurité PASS dans ticket 02|
|03 Identité/SSO|06b5c14 ; [review-03](review-03.md), [sécurité 03](security-review-03.md)|
|04 Campagnes/participants|a6276f2, revue sécurité/intégrité PASS dans ticket 04|
|05 Sessions/lobby|46e77ed, revue sécurité/intégrité PASS dans ticket 05|
|06 Journal|5b49200 ; [review-06](review-06.md)|
|07 React|1933eb2+427e24c ; [review-07](review-07.md)|
|08 REST/MCP|58b4302 ; [review-08](review-08.md)|
|09 Production/migrations|dcbb8fe + 3bd2848 ; [review-09](review-09.md), runtime indépendant 48325c1|

## Définition de fini et preuves

| Exigence hub | Vérification et portée |
|---|---|
|Comptes sur invitation|Création/invitation atomique, login/CSRF/reset/révocation et CLI privés : suite de 62 tests PASS récente, tests comptes et PostgreSQL concurrent|
|JWT/JWKS et consumers|Issuer réel hub, rotation et anciens et nouveaux tokens validés par véritables consumers media/characters, audiences/refus des émetteurs de développement/machines/membership ; clients SSO réels characters/codex, parcours navigateur à trois serveurs ; futurs consumers suivis par service|
|Campagnes avec univers/édition/MJ/joueurs/personnages|CRUD et invitations, ownership sans accès automatique administrateur, modes IA/humain, références compatibles via valideurs et transports HTTP stricts ; aucun provider permissif en production|
|Session/lobby/journal isolés|Transitions et versions, présence/exclusion, journal public/gm/owner, idempotence/contraintes ; tests SQLite et PostgreSQL réel, REST/MCP et export sans fuite |
|Frontend à 390 px|Capture inspectée, deux comptes Chromium, clavier, zéro erreur console, ressource externe ou débordement ; 6 tests React PASS et ressources compilées locales|
|Docker local|Image construite, exécution indépendante SQLite et PostgreSQL16 PASS ; health, assets, migrations, UID10001/readonly, bootstrap/JWKS, concurrence et persistance après restart/recréation hub et DB ; nettoyage dédié PASS|
|Revue finale et sécurité|Revue fonctionnelle globale et sécurité finale distincte PASS ; preuves liées ci-dessus|

Aucun nouveau code métier n'a été changé dans cette revue. Les validations
indépendantes du 13 octobre sont réutilisées : 62 tests PASS en 77,60 s,
zéro skip avec PostgreSQL 14.24 réel ; 5 tests migrations/PostgreSQL PASS, wheel et
contenu migrations, YAML et frontend contexte Docker allégé PASS, 7 blocs
README shell vérifiés par bash -n PASS. La revue 08 a exécuté le vrai protocole stdio SDK,
les scopes/exclusions/grants/allocations/révocations et l'équivalence REST.
Les preuves navigateur et sécurité précédentes restent liées ci-dessus.
Le 15 octobre, le reviewer a relancé le smoke complet sur
`sha256:2e090d6ed6ef1ba35fa584cee8cf29cc41c511daf24fb350545511e83177ef6b` :
SQLite PASS, PostgreSQL16 PASS, nettoyage dédié PASS. Pas de nouvelle suite
applicative complète : seuls script de validation et documents ont changé.
Correction README `90faacc` conforme aux statuts locaux vérifiés ; contrôle
`git show --check` PASS, huit blocs shell validés par le développeur.

## Limites et prérequis externes

La livraison clôt le développement du hub ; elle ne livre pas l'ensemble de
la plateforme et ne constitue pas une validation des domaines de production.

- Codex possède désormais API univers et Studio livrés localement : tickets
  codex08/codex10 done. Leur déploiement et compatibilité effective sur les
  origines de production restent à vérifier ; aucune indisponibilité de code
  métier codex n’est désormais revendiquée.
- Les tests de campagne/personnage/lobby utilisent les vrais valideurs hub
  avec réponses HTTP contractuelles strictes des fournisseurs. Ils prouvent
  les références/identité/droits, sans prétendre un univers codex déployé.
- Characters possède un consumer réel et une API locale ; characters09 reste
  blocked sur les écrans avancés et intégrations restants. Ce hub ne clôture
  pas ce travail externe.
- La roadmap note gm-agents livré localement ; ses déploiement, allocations
  et configuration restent propres à son dépôt. Table reste à livrer, dont
  UI et contrôle membership/SSO. Aucun agent n’est lancé par ce smoke.
- Sans provider requis conforme, hub refuse avec 503/422 ; healthz reste un test
  de santé propre au hub. Aucun provider métier n'est simulé en production.
- L’exemption Docker des 12–13 octobre est levée pour les validations locales.
  Image hub et PostgreSQL16 ont réellement été exécutés, avec conservation
  des volumes après restart/recréation. Ce test ne constitue pas un exercice
  pg_dump/pg_restore complet, un déploiement Compose/Traefik, TLS/DNS public,
  raccordement de services en production ou publication/push. Cookies Secure
  rejoués manuellement en loopback ; aucune preuve TLS supplémentaire.

Le développeur et le reviewer ne touchent aucun fichier préexistant hors
leur périmètre. Tickets 01–10, Objectif hub et ligne hub de la roadmap : done après PASS
fonctionnel et sécurité ; updated, Historique et Dernier état connu actualisés
par le reviewer dans la mémoire externalisée. La roadmap globale reste en cours.
