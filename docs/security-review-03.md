# Revue sécurité indépendante — identité et SSO 03

Date : 2026-10-12. Verdict : **PASS** pour les commits suivants :

- rpg-hub : `06b5c1416336f3e6e8a23fd797ab642749f984eb`.
- rpg-characters, ticket 12 : `3eaea14c448d199e648316649e812e7000cd4d11`.
- rpg-codex, ticket 13 : `11ea3cbe92737d9785105242261e4629f34cc8f3`.

Revue réalisée par un agent sécurité distinct du développeur et du reviewer
fonctionnel, sur les changements commités et leurs chemins de validation.
Aucun défaut bloquant identifié dans ce périmètre. Aucun code ni statut de tâche
modifié par cette revue.

## Contrôles examinés

- Signature RS256 et type `at+jwt` imposés ; clé RSA publique de taille minimale
  2048 bits ; sélection `kid` unique ; en-têtes `jku`, `x5u`, `crit` refusés.
  Sources JWKS configurées, réponses bornées, absence de redirections réseau,
  expiration du cache sans acceptation d'un cache expiré et rafraîchissement
  limité pour les rotations. Le JWKS ne publie aucun composant RSA privé.
- Issuer et audience exacts, claims obligatoires, types stricts des dates,
  durée maximale 900 secondes utilisateur / 300 secondes service, expiration,
  scopes de l'audience et séparation identités utilisateur/service vérifiés.
  Issuer et fichiers JWKS de développement refusés en production.
- Emission utilisateur protégée par session hub, Origin exact et CSRF ; grants
  machine limités aux enregistrements administrateur ; requêtes navigateur avec
  secret machine et échanges OAuth avec Origin refusés. Appartenances courantes
  relues à l'émission et au contrôle membership ; retrait d'allocation, exclusion
  et révocation du client empêchent les contrôles membership en cours.
- Enregistrement UI limité aux clients prévus et URI exacte HTTPS sans wildcard,
  userinfo, query ou fragment ; HTTP uniquement loopback en développement.
  Code SSO de 60 secondes lié au client, URI, PKCE S256 et session hub ; échange
  unique atomique, expiration et session hub révoquée vérifiées.
- Clients characters/codex : state aléatoire et cookie liés par hashes côté
  serveur ; verifier PKCE exclusivement serveur ; callback consommé dans une
  transaction avant tout échange réseau ; JWT conservé dans SQLite mode 0600,
  hors HTML, cookies, URLs et réponses publiques. Cookie opaque host-only
  Secure/HttpOnly/SameSite=Lax/Path=/ en production. Expiration et signature du
  JWT contrôlées à chaque lecture ; logout local vérifie Origin et CSRF puis
  supprime la session serveur.
- Consentement, start et logout : formulaires avec échappement HTML et CSP
  limitant les destinations ; callbacks et redirections sans referrer ; réponses
  privées `no-store`. Aucun endpoint métier d'écriture par cookie non protégé
  n'est exposé dans ces clients minimaux. Les futures mutations devront intégrer
  les contrôles Origin/CSRF documentés dans les services.

## Vérifications exécutées indépendamment

Environnement Python `/tmp/rpg-hub-ticket06-env`, depuis chaque dépôt concerné :

```sh
python -m pytest tests/test_identity.py tests/test_identity_integration.py tests/test_accounts.py tests/test_campaigns.py -q
# rpg-hub : 37 passed in 61.53s
python -m pytest tests/test_sso.py -q
# rpg-characters : 2 passed ; rpg-codex : 2 passed
```

Une suite adversariale distincte, hors dépôt
`/tmp/test_rpg_hub_security03.py`, réutilise uniquement la fixture d'intégration
pour créer le véritable hub et les deux véritables services : **2 tests PASS**.

- Pour chacun des deux services, création de JWT signés avec la vraie clé hub
  mais issuer, audience, scope, expiration, durée, type de date, sujet ou usage
  invalides ; tous rejetés. En-têtes `jku`, `crit`, type différent et `kid`
  inconnu rejetés ; token HS256 rejeté ; token initial valide toujours accepté.
- Deux callbacks locaux simultanés pour le même state/code/cookie : exactement
  un succès, un refus 403 et un seul appel réseau `/oauth/token`, pour chacun
  des deux services. Un pending expiré est rejeté avant échange.

Les tests intégration existants exécutés couvrent aussi le rejeu, mauvais
state/browser/verifier, URI réenregistrée, expiration locale, session hub
révoquée avant échange, cookie HttpOnly sans Domain, absence de JWT navigateur,
logout CSRF et rejeu du cookie déconnecté, rotation avec clé précédente,
refus des tokens d'une autre audience et refus dev en production, ainsi que le
consommateur membership media réel après exclusion/allocation/révocation.

## Portée

Les preuves HTTP de cette revue utilisent les applications ASGI locales et des
transports de test ; elles ne constituent pas un audit du TLS, reverse proxy ou
domaines de production. Les parcours Chromium multi-origines sont couverts par
la revue fonctionnelle indépendante. Les JWT déjà émis restent valides jusqu'à
leur expiration après logout hub, conformément au contrat documenté ; les codes
en attente sont invalidés et la déconnexion locale retire immédiatement sa
session. Les pages métier complètes relèvent des tickets UI des services.
