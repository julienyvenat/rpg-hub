# Identité de production et SSO

Provisionnement local explicite : `rpg-hub identity-rotate` crée une première
clé ou effectue une rotation. Aucun matériel secret n'est créé au démarrage.
PKCS8 RSA 2048 bits, fichiers mode600 et dossier700 dans identity-private,
hors Git et hors routes publiques. Sauvegarder séparément avec accès restreint.
Anciennes clés publiques conservées 20 minutes ; au plus8 clés simultanées,
rotation trop fréquente refusée. Pas de retrait automatique des clés privées
historiques ; la rétention et leur destruction relèvent de l'exploitation.
JWKS public /.well-known/jwks.json : jamais de composant RSA privé.

POST /api/v1/auth/token : session hub, Origin exact et X-CSRF-Token ; audience
unique demandée, identité issue du compte courant. Durée15min, typ at+jwt,
RS256, UUID jti, scopes audience uniquement. Autorisations d'accès restent
contrôlées par chaque destination, aucun privilège de campagne via admin.
Le fournisseur d'appartenances sera branché aux campagnes du ticket04 ; sans
ce fournisseur, claims campagnes vides, jamais une campagne déclarée par client.

Admin connecté crée/renouvelle clients via POST /api/v1/admin/service-clients
avec service connu, grants par audience, campagnes gm autorisées et booléen
global_membership. Secret aléatoire256bits retourné une seule fois, hash SHA256
stocké. Jetons POST /api/v1/auth/service-token : secret backend, scope demandé
sous-ensemble enregistré, TTL5min, sub service/<nom>, roles[service]. Requête
avec Origin navigateur refusée. Client désactivé/secret renouvelé bloque les
nouvelles émissions ; contrôles membership04 invalident ses actions en cours.

Admin enregistre UI characters/codex/table via /api/v1/admin/ui-clients :
URI HTTPS exacte, pas wildcard, query ni fragment, audience fermée. HTTP
loopback seulement si hub développement explicite. GET /oauth/authorize
valide session/client/URI/PKCE et affiche confirmation ; aucune écriture GET.
POST confirmation avec Origin et CSRF lié à la session crée code opaque60s et
redirection303 URI exacte + code + state. Variante JSON POST /oauth/authorize
avec même contrôle Origin/X-CSRF-Token. State aléatoire >=32char, PKCE S256.
Échange backend POST /oauth/token : client/URI/code/verifier, sans Origin de
navigateur. Consommation atomique unique, appartenance relue à émission,
révocation session/désactivation compte/expiration empêchent l'échange.
Aucun token d'accès dans l'URL ou navigateur ; pas de refresh token.

Le client UI doit lier state/verifier à sa propre session serveur et consommer
le callback une seule fois. L'intégration UI complète est suivie dans les
tickets UI09 characters, UI09 codex et hub07/table UI ; l'émetteur seul ne
prouve pas un SSO bout en bout entre interfaces. Ces tâches sont nécessaires
avant clôture hub03. Services media/characters attendent issuer et URL JWKS
hub par défaut ; mode dev doit être désactivé lors de la bascule réelle.

Erreurs/logs : enveloppe commune sans jeton, mot de passe, clé ou exception
amont. En-têtes no-store sur réponses privées et de jetons. Bootstrap admin
reste interactif ; aucun compte/secret réel provisionné dans cette tâche.
