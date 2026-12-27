FROM node:22-bookworm-slim AS frontend
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
# npm saute sans rien dire une dépendance optionnelle dont le téléchargement échoue (npm/cli#4828) : sans le module
# natif de rolldown, l'installation « réussit » et reste en cache, et chaque construction échoue ensuite (YVE-377).
# Le chargement de rolldown fait échouer cette étape à la place : elle n'est pas mise en cache et la suivante la refait.
RUN npm ci --ignore-scripts && node -e "require('rolldown')"
COPY frontend/ ./
RUN npm run build

FROM python:3.11-slim-bookworm AS builder
ENV PIP_NO_CACHE_DIR=1
WORKDIR /build
COPY pyproject.toml README.md ./
COPY rpg_hub/ ./rpg_hub/
RUN python -m pip wheel --wheel-dir /wheels .

FROM python:3.11-slim-bookworm AS runtime
ARG RPG_UID=10001
ARG RPG_GID=10001
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    HUB_DATA_DIR=/var/hub HUB_DATABASE_URL=sqlite:////var/hub/hub.sqlite \
    HUB_FRONTEND_DIR=/app/frontend HUB_DEVELOPMENT=false HUB_REGISTRATION_ENABLED=false
COPY --from=builder /wheels /wheels
# rpg-kit: vendored wheel pinned by sha256, installed by exact path (never resolved by name).
COPY vendor/rpg_kit-0.1.1-py3-none-any.whl /vendor/
RUN echo "1cba45d139ae7a4abb571dd66b20755260de1303f5260f0f0e3c799684e835b1  /vendor/rpg_kit-0.1.1-py3-none-any.whl" | sha256sum -c - \
    && python -m pip install --no-index --find-links=/wheels rpg-hub \
    && python -m pip install --no-index --no-deps --force-reinstall /vendor/rpg_kit-0.1.1-py3-none-any.whl \
    && python -m pip uninstall --yes setuptools wheel \
    && rm -rf /wheels /vendor \
    && groupadd --gid ${RPG_GID} rpg \
    && useradd --create-home --uid ${RPG_UID} --gid ${RPG_GID} rpg \
    && mkdir -p /var/hub && chown rpg:rpg /var/hub
WORKDIR /app
COPY --from=frontend /build/dist/ /app/frontend/
USER rpg
EXPOSE 8000
VOLUME ["/var/hub"]
ARG RPG_VERSION=
ENV RPG_VERSION=$RPG_VERSION
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz',timeout=4)"]
CMD ["rpg-hub", "serve", "--host", "0.0.0.0", "--port", "8000"]
