# Revue indépendante14 — émission des jetons de service

Commit examiné : `d744a98`. **PASS fonctionnel et sécurité ; tâche14 clôturée.**

Les succès ont des quotas persistants séparés128/service et512/IP ; échecs10/paire(service,IP) et30/IP. La comparaison constanttime et les grants courants précèdent le classement. Un attaquant ne bloque plus les credentials valides en épuisant les échecs sous le nom du service. Les budgets de succès restent bornés, les JWT gardent TTL300s, audience unique et scopes exacts.

Le verrou transactionnel existant couvre comptage/insertion/signature, persistance des échecs avant refus, succès commités avec signature, refus sans insertion et Retry-After calculé sur les deux plafonds. Nettoyage SQL borné256, index de date, fenêtre900s ; politiques login/reset/OAuth inchangées. Aucun JWT ni secret brut stocké dans Attempt. Les en-têtes Forwarded du demandeur ne déterminent pas l’IP.

Vérification indépendante : scénarios API36min, deux services/sept audiences/quatre restarts par fenêtre et anti-lockout : **2PASS en28,61s**. Persistance/concurrence/frontière exacte et scopes/révocation/confidentialité : **2PASS en11,72s**. Les tests utilisent le vrai issuer et vérifient signatures/JWKS/scopes/TTL. Le développeur annonce séparément6PASS quotas et72PASS historiques,2skips PostgreSQL non configuré.

Régression indépendante initiale des quinze émissions ordinaires : **1PASS en2,92s**. Au total, cinq sondes indépendantes PASS sur le quota corrigé.

Le développeur a ensuite fourni la preuve consommateur réelle `rpg-table/tests/test_combat_real.py` : **1PASS en37,61s**, après `d744a98`. Contrat de ce test relu : Settings utilise `hub_origin` et `hub_secret_file`, donc le fournisseur HTTP ordinaire, avec vrais services et aucune configuration supprimant le quota ni seed des compteurs. Il couvre le parcours table et son redémarrage. Le renouvellement long reste prouvé séparément par le test API36min ci-dessus. Cette preuve satisfait le requirement7 ; elle ne prétend pas remplacer le fournisseur FileTokenProvider du scénario gm17 historique.

La preuve gm17 historique a été rejouée indépendamment avec ce hub :1PASS en82,20s, mais conserve FileTokenProvider après restart. La revue de ses corrections de sécurité et la livraison table07 restent distinctes. Pas de déploiement production ni de validation PostgreSQL de ce delta revendiqués.
