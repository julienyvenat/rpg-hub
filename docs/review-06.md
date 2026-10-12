# Revue indépendante — tâche 06

Résultat : **PASS**, le 2026-10-12. Reviewer distinct du développeur.
Commit Dev revu : `5b49200514dbd7d9220da270b877b2e8711577f4`
(`feat(06): journal de session filtré et export Markdown sécurisé`).

Relecture des routes, du stockage, des vues, des tests et du contrat
`docs/spec-v1.md` : messages/narrations/jets/effets par session, consultation
et export Markdown conformes. Aucun défaut bloquant identifié.

- Isolation sessions et campagnes ; filtrage public/gm/owner avant total,
  pagination et export ; révocation immédiate de l'appartenance courante.
- Auteur issu du principal authentifié, Origin/CSRF pour cookies, scope
  hub:append et MJ humain ou services table/gm-agents alloués MJ.
- Séquences atomiques SQLite, déduplication event_id et conflit de contenu.
- Limites texte/JSON/export, échappement HTML/Markdown et historique fermé.

Validation exécutée indépendamment :

```text
/tmp/rpg-hub-ticket06-env/bin/python -m pytest -q
37 passed, 1 warning in 47.98s
git show --format= --check 5b49200
PASS
```

Les six tests journal couvrent non-fuite, visibilité, exclusion, concurrence,
idempotence, attribution, tailles, export, CSRF et autorisations machines.
Le warning provient de la dépréciation httpx dans Starlette TestClient.
PostgreSQL reste à valider dans le ticket 09.

Ticket 06 passé en done ; Objectif actualisé (updated, Historique et Dernier
état connu) par le reviewer dans la mémoire externalisée.
