# Émission et renouvellement des jetons de service

`POST /api/v1/auth/service-token` reste un échange backend explicite du secret
administrateur, de l'audience unique et des scopes exacts autorisés. Les JWT
machine expirent toujours à300s maximum ; les JWT humains gardent900s maximum.
Ni refresh token, ni scope wildcard, ni token navigateur n'est ajouté.

Les budgets sont persistants dans `Attempt`, sous empreintes SHA256 distinctes.
Ils utilisent des fenêtres glissantes de900s, avec bornes `(maintenant−900s,
maintenant]` pour ce seul endpoint. Aucune configuration privée ne supprime ces
limites. Les politiques des autres endpoints login/reset/OAuth restent inchangées.

| Classe | Identifiant | Limite / 15min |
| --- | --- | ---: |
| Émission valide | Service, toutes audiences et origines cumulées | 128 |
| Émission valide | IP, tous services cumulés | 512 |
| Mauvais secret/client révoqué ou inconnu/requête de scope refusée | Paire service + IP | 10 |
| Même classe d'échec | IP, tous identifiants cumulés | 30 |

Un service utilisant les sept audiences renouvelle une salve de sept tokens
toutes240–285s : au plus quatre salves ordinaires par fenêtre15min. Quatre
redémarrages supplémentaires dans cette même fenêtre ajoutent28émissions,
soit **56 par service**. La limite128 donne une marge de72émissions par service
(plus de2× la charge prévue). Deux services derrière la même IP consomment112,
avec une marge400 ; même sept services à ce rythme consomment392, sous512.
Des redémarrages en boucle ou émissions sans cache finissent par recevoir429.
Le consommateur doit réutiliser chaque token en cache jusqu'à sa marge normale
de renouvellement, garder une seule émission concurrente par audience et
respecter Retry-After ; il ne doit pas tenter de prolonger exp ou changer d'IP
pour contourner un refus.

La comparaison du secret utilise toujours `secrets.compare_digest` sur les
empreintes de même taille, y compris un client inconnu ou révoqué. Le classement
succès/échec intervient après authentification et validation des grants courants.
Un attaquant anonyme peut épuiser le quota d'échecs d'une paire service/IP ou de
son origine ; il ne consomme jamais le budget des credentials réellement valides,
et ne peut donc pas verrouiller `service/table` simplement en répétant son nom.
Une seconde origine a son propre quota d'échecs, mais un service authentifié
partage toujours son plafond128 entre toutes ses origines. Un client incorrect,
secret faux ou client révoqué reste401 ; des scopes non autorisés restent403.
Après épuisement du budget correspondant, le refus est429. Aucune erreur ne
révèle secret, JWT, hash ou existence d'un client distinctement entre les trois
cas401. Les anciennes allocations campagne et scopes restent appliquées.

Le verrou d'écriture existant (BEGIN IMMEDIATE SQLite / verrou transactionnel
PostgreSQL) sérialise comparaison, comptage, insertion et émission dans une même
transaction. Les succès ne sont persistés qu'avec une signature réussie. Les
échecs comptabilisés sont commités avant le refus ; une requête déjà limitée
n'ajoute aucune ligne, donc ne repousse jamais indéfiniment la fenêtre.
Les compteurs survivent au redémarrage du processus et utilisent l'IP de connexion
connue du serveur, pas une valeur Forwarded fournie par le demandeur.

Chaque demande retire au plus256anciennes lignes expirées, via l'index de date ;
le comptage SQL n'inclut jamais ces lignes même si un backlog reste à nettoyer.
Le nettoyage utilise le cutoff historique strict afin de préserver les politiques
login/reset/OAuth. Le stockage contient seulement identifiants opaques, hashes
de clés de quota et dates. Le Retry-After en secondes correspond au premier
instant où toutes les limites bloquantes permettent une nouvelle tentative,
arrondi au supérieur avec un minimum1. Les autres429 conservent leur politique
existante. Réponses privées no-store, logs et erreurs sans secrets.

Validation : `tests/test_service_tokens.py` utilise le vrai issuer et l'API,
sept audiences, deux services sur une IP, renouvellements et quatre restarts par
fenêtre pendant36min simulées, signature/JWKS et TTL vérifiés ; budgets excessifs,
concurrence, deux IP, état conservé après reconstruction d'application,
frontière900s, mauvais secrets/scopes et révocation. La régression indépendante
`tests/test_review14_tokens.py` couvre les quinze émissions ordinaires auparavant
bloquées à la onzième. Le scénario consommateur réel table/gm17 doit également
utiliser cette API ordinaire et ses renouvellements, sans seed des compteurs ni
configuration qui désactive le quota.
