# Revue indépendante — tâche 13

Verdict : **PASS**, le 2026-10-16, commit `ec6e776`.
Reviewer indépendant du développeur.

Dependencies.read ne déballe l'enveloppe data que pour rules. Characters et
codex gardent leur ressource à la racine, notamment les métadonnées id,
owner_sub, campaign_ref, universe_ref et edition_id d'une fiche qui possède
elle-même un champ métier data. Les validations d'identité restent inchangées.

Les tests campagnes inclus dans les **20 tests ciblés hub PASS** contrôlent
l'enveloppe rules, les réponses directes codex/characters et le refus des
métadonnées erronées. Le reviewer a aussi exécuté le scénario réel commité de
characters14 : **1 PASS, zéro skip, en27,81s**. Vrais hub/rules/codex/characters
HTTP, création/rattachement, assignation hub, présence et contexte puis vrais
validateurs/sources table ; aucun campaign_ref injecté en SQL. Les refus de
grant codex retiré et d'exclusion sont exercés.

La revue characters14 reste distincte : un finding de revalidation de la
campagne cible y est en correction. Il ne remet pas en cause ce correctif de
contrat de réponse hub. Aucun code métier modifié par le reviewer.
