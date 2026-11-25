# Création d’aventure : référence d’univers compréhensible

Le retour bêta du22octobre utilise `codex:Test` et reçoit un422générique.
Le contrat exige `codex:universe/test` ; l’univers `universe/test` existe avec
l’édition `dnd5e-srd-5.2.1`. Aucun problème de disponibilité du service n’est
nécessaire pour expliquer ce refus.

Le Dashboard décrit désormais le prérequis d’un univers créé via le lien
Univers et le format de sa référence. La référence et l’édition sont validées
avant le POST ; aucune conversion silencieuse d’un nom en identifiant.
L’édition SRD est préremplie et reste modifiable. L’erreur serveur
`invalid_reference` produit un message sur l’existence, l’accès et la concordance
de l’édition ; aucun message brut serveur n’est affiché. Les codes de détails
sont conservés séparément du codeHTTP pour ce traitement contextuel.

Validation : Vitest7/7PASS, buildTypeScript/VitePASS, Playwright3/3PASS13,5s.
Le nouveau scénario390px saisit `codex:Test` et vérifie zéroPOST, corrige vers
un univers absent puis une édition inconnue, enfin crée une campagne valide
avec MJIA. Les deux scénarios historiques (deux comptes et invitation) passent.
Les fixtures ont été alignées sur le module `identity.claims` courant et sur
le404 d’une édition inconnue du servicepublicRules, sans contourner sa validation.

Revue indépendante PASS : Vitest7/7 et nouveau scénarioPlaywright390px1/1
(5,9s). Contrôles backend frontend/campagnes :8/8PASS (8,14s). API, contrats
d’identité, autorisations et schémas de base restent inchangés.
