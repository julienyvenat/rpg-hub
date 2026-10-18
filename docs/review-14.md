# Revue indépendante14 — émission des jetons de service

Commit examiné : `d744a98`. **PASS fonctionnel et sécurité ; tâche14 clôturée.**

Les succès ont des quotas persistants séparés128/service et512/IP ; échecs10/paire(service,IP) et30/IP. La comparaison constanttime et les grants courants précèdent le classement. Un attaquant ne bloque plus les credentials valides en épuisant les échecs sous le nom du service. Les budgets de succès restent bornés, les JWT gardent TTL300s, audience unique et scopes exacts.

Le verrou transactionnel existant couvre comptage/insertion/signature, persistance des échecs avant refus, succès commités avec signature, refus sans insertion et Retry-After calculé sur les deux plafonds. Nettoyage SQL borné256, index de date, fenêtre900s ; politiques login/reset/OAuth inchangées. Aucun JWT ni secret brut stocké dans Attempt. Les en-têtes Forwarded du demandeur ne déterminent pas l’IP.

Vérification indépendante : scénarios API36min, deux services/sept audiences/quatre restarts par fenêtre et anti-lockout : **2PASS en28,61s**. Persistance/concurrence/frontière exacte et scopes/révocation/confidentialité : **2PASS en11,72s**. Les tests utilisent le vrai issuer et vérifient signatures/JWKS/scopes/TTL. Le développeur annonce séparément6PASS quotas et72PASS historiques,2skips PostgreSQL non configuré.

Régression indépendante initiale des quinze émissions ordinaires : **1PASS en2,92s**. Au total, cinq sondes indépendantes PASS sur le quota corrigé.

Le développeur a ensuite fourni la preuve consommateur réelle `rpg-table/tests/test_combat_real.py` : **1PASS en37,61s**, après `d744a98`. Contrat de ce test relu : Settings utilise `hub_origin` et `hub_secret_file`, donc le fournisseur HTTP ordinaire, avec vrais services et aucune configuration supprimant le quota ni seed des compteurs. Il couvre le parcours table et son redémarrage. Le renouvellement long reste prouvé séparément par le test API36min ci-dessus. Cette preuve satisfait le requirement7 ; elle ne prétend pas remplacer le fournisseur FileTokenProvider du scénario gm17 historique.

La preuve gm17 historique a été rejouée indépendamment avec ce hub :1PASS en82,20s, mais conserve FileTokenProvider après restart. La revue de ses corrections de sécurité et la livraison table07 restent distinctes. Pas de déploiement production ni de validation PostgreSQL de ce delta revendiqués.

## Réexamen indépendant du 18 octobre 2026 — PASS confirmé

État examiné : HEAD `c147da7`, correctif quota `d744a98`, revue initiale
`a6db67f`. Le quota, sa transaction et sa route n’ont pas changé ; les
refactors ultérieurs utilisent rpg-kit pour vérifier les JWT et lire les
fichiers privés. Aucun reliquat de code identifié pour la tâche14.

Validation ciblée actuelle, sans rejouer la suite générale :

```sh
.venv/bin/python -m pytest -q tests/test_service_tokens.py tests/test_review14_tokens.py
# 6 passed in 74.99s
.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_review14_consumers.py
# 1 passed in 4.31s
```

Le nouveau test indépendant conservé dans le dépôt utilise les vrais
fournisseurs `rpg_table.sources.Sources` et
`rpg_gm_agents.mcp_clients.tokens.HubTokenProvider`. Ils appellent la vraie
route d’émission hub par transport HTTP ASGI, avec secrets enregistrés et
compteurs persistants ordinaires. Seules les horloges sont contrôlées.

Sur36minutes simulées et deux audiences par service : cache réutilisé avant
renouvellement, renouvellement normal à270s pour gm et285s pour table, puis
reconstruction des fournisseurs à900s et nouvelles émissions. Signatures via
le validateur actuel rpg-kit, audience, scopes, sujet et TTL300s vérifiés ;
les compteurs authentifiés des deux services sont réellement alimentés.
Aucun FileTokenProvider, seed de compteurs ou quota désactivé. Les sept
audiences et les marges de restart restent couvertes par les six tests API.

Ce complément lève l’ambiguïté de la preuve de renouvellement consommateur :
la preuve table HTTP réelle et son restart étaient déjà relus dans la revue
initiale ; les vrais fournisseurs table **et** gm sont maintenant vérifiés
explicitement sur des expirations successives. Le test est optionnel si les
dépôts frères manquent et porte le marqueur integration. Il ne rejoue pas
le scénario orchestré gm17 complet avec HubTokenProvider, et ne transforme
pas la preuve historique FileTokenProvider en une telle preuve.

Tâche14 maintenue done avec AUTO-DOC actualisée. Aucun code métier modifié,
aucune validation PostgreSQL de ce delta ni déploiement production revendiqués.
