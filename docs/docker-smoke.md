# Validation locale de l’image — tâche 09

Commande reproductible depuis la racine du dépôt :

```sh
docker build --tag rpg-hub:smoke09 .
python3 scripts/docker-smoke.py --image rpg-hub:smoke09
```

Le script utilise uniquement Python3 standard et Docker CLI. Les credentials
aléatoires restent en mémoire ou dans un fichier temporaire mode0600 ; aucun
mot de passe n’est passé en argument de processus ni affiché. Le bootstrap
utilise réellement le CLI interactif dans un pseudo-terminal privé.

Chaque exécution crée un réseau bridge dédié, deux volumes hub et un volume
PostgreSQL, avec un préfixe UUID. Le réseau est distinct des réseaux existants ;
il permet la publication Docker sur loopback, sans route Traefik. Les serveurs
hub publient uniquement un port aléatoire sur127.0.0.1 ; PostgreSQL n’en publie
aucun. Aucun service externe métier n’est appelé. Un `finally` supprime les seuls
conteneurs/volumes/réseau créés et vérifie leur disparition. Les images restent.
Les commandes sont bornées par des délais ; après SIGKILL ou arrêt de la machine,
retirer manuellement les seules ressources portant le préfixe affiché par Docker.

Contrôles sur chaque moteur :

- Migration CLI de base vide vers la tête Alembic courante (lue depuis les migrations, comparée à celle de l’image) avant démarrage ; PostgreSQL réel16.
- `/healthz` et HEALTHCHECK Docker healthy, `/login` et assets JS/CSS intégrés.
- UID10001, rootfs readonly vérifié par tentative d’écriture refusée, volume privé.
- Bootstrap administrateur, connexion API et attributs cookie Secure/HttpOnly/SameSite.
- Deux rotations CLI : JWKS conserve la clé précédente et n’expose aucun paramètre privé ; permissions répertoire0700 et PEM0600.
- Fixture via les services core installés dans l’image, sans dépendance externe : campagne/session, conflit de version concurrent, idempotence et séquences concurrentes du journal.
- Journal privé inaccessible sans session ; URLs de base, clés privées et `.env` répondent404.
- Même compte, journal et clés disponibles après restart puis suppression/recréation du conteneur hub avec ses volumes conservés. Même contrôle après restart puis recréation de PostgreSQL lui-même avec son volume conservé.
- Absence du mot de passe et du texte privé dans stdout/stderr applicatifs à chaque contrôle de persistance.

Le cookie Secure est rejoué manuellement par le client HTTP loopback du test ;
ce contrôle ne constitue pas une preuve navigateur/TLS. Le schéma est interrogé
par SQLAlchemy ; aucun fichier SQLite, clé privée ou secret réel n’est lu.
Le contrôle ne lance ni Compose, ni Traefik, ni services voisins, ni publication
ou déploiement. La configuration production et les vérifications HTTPS restent
les commandes du README à exécuter par Julien.

## Preuves du 15 octobre 2026

- Docker Engine29.4.0 via groupe existant (`sg docker`), sans sudo/rootless/changement de droits.
- Build multiétapes réel : `rpg-hub:smoke09`, image `sha256:2e090d6ed6ef1ba35fa584cee8cf29cc41c511daf24fb350545511e83177ef6b`.
- Image PostgreSQL : `postgres:16-bookworm`, `sha256:e8538db784b854a9baac5c1be6d059dcf0db257af2d94c8c5807b5fc15f11222`.
- Script final exécuté entièrement : SQLite PASS, PostgreSQL16 PASS (redémarrage et recréation du hub et du serveur PostgreSQL), nettoyage dédié PASS.
- `docker compose ... config --quiet` : SQLite et overlay PostgreSQL PASS, avec `.env.example` et valeur factice du secret requis. Aucun `up` Compose.
