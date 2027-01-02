"""Same-origin React assets and approved service navigation origins."""
import os
import re
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

from fastapi.staticfiles import StaticFiles
from starlette.responses import FileResponse

from rpg_hub.core.accounts import AccountError
from .sessions import table_origin


def service_origin(name, settings):
    value = os.environ.get('HUB_'+name.upper()+'_ORIGIN', 'https://'+name+'.jdr.yvenat.eu')
    parsed = urlsplit(value)
    if (not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment
            or parsed.path not in ('', '/') or (parsed.scheme != 'https' and not
                (settings.development and parsed.scheme == 'http' and parsed.hostname in
                 ('localhost', '127.0.0.1', '::1')))):
        raise ValueError('Invalid '+name+' origin')
    return value.rstrip('/')


def register_frontend(app, settings):
    origins = {name: service_origin(name, settings) for name in ('characters', 'codex', 'rules')}
    directory = Path(os.environ.get('HUB_FRONTEND_DIR', str(Path(__file__).parents[2]/'frontend'/'dist')))
    headers = {'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer',
               'X-Content-Type-Options': 'nosniff',
               # ART-4 : l'accueil précharge le bundle public de la table. En CSP niveau 3, une requête d'initiateur
               # `prefetch` (avec ou sans `as`) relève de default-src, pas de script-src ni style-src : l'origine de la
               # table doit y rester. Les directives qui en hériteraient restent limitées au hub.
               'Content-Security-Policy': "default-src 'self' "+table_origin(settings)+"; script-src 'self'; "
               # img-src data: : la capture du signalement (messages d'erreur guidés v1.1, ME-17) dessine la page par
               # une image `data:image/svg+xml` et montre le JPEG obtenu ; une image n'exécute aucun code.
               "style-src 'self'; connect-src 'self'; img-src 'self' data:; font-src 'self'; frame-src 'self'; "
               "worker-src 'self'; media-src 'self'; manifest-src 'self'; object-src 'none'; "
               "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"}
    if (directory/'assets').is_dir():
        app.mount('/assets', StaticFiles(directory=directory/'assets'), name='frontend-assets')

    @app.get('/api/v1/ui/config')
    def configuration():
        return origins

    @app.get('/favicon.ico', include_in_schema=False)
    @app.get('/favicon.svg', include_in_schema=False)
    def favicon():
        if not (directory/'favicon.svg').is_file():
            raise AccountError('not_found', 404)
        return FileResponse(directory/'favicon.svg', media_type='image/svg+xml', headers=headers)

    def index():
        if not (directory/'index.html').is_file():
            raise AccountError('frontend_not_built', 503)
        return FileResponse(directory/'index.html', headers=headers)

    for path in ('/', '/login', '/register', '/dashboard', '/play/new', '/prepare', '/profile/claude',
                 '/profile/universes', '/profile/limits', '/comment-jouer', '/how-to-play', '/demo', '/demo/en',
                 '/admin/sante'):  # SA-12b : le lien des journaux s'ouvre dans un nouvel onglet ; la page vérifie le rôle admin
        app.add_api_route(path, index, methods=['GET'], include_in_schema=False)

    @app.get('/campaigns/{ident}', include_in_schema=False)
    def campaign(ident: UUID):
        return index()

    @app.get('/sessions/{ident}/lobby', include_in_schema=False)
    def lobby(ident: UUID):
        return index()

    @app.get('/sessions/{ident}/journal', include_in_schema=False)
    def journal(ident: UUID):
        return index()

    @app.get('/games/{ident}', include_in_schema=False)
    def game(ident: UUID):
        return index()

    @app.get('/games/{ident}/seat', include_in_schema=False)
    def seat(ident: UUID):
        return index()

    @app.get('/tv/{code}', include_in_schema=False)
    def tv(code: str):
        """Cible du QR affiché par la télé (P-5) : l'hôte choisit la partie à laquelle la rattacher."""
        if not re.fullmatch(r'[A-Za-z0-9]{6}', code):
            raise AccountError('not_found', 404)
        return index()

    @app.get('/observe/{code}', include_in_schema=False)
    def observe(code: str):
        """Lien d'invitation d'un observateur (rôle observateur, OB-3)."""
        if not re.fullmatch(r'[A-Za-z0-9-]{12,32}', code):
            raise AccountError('not_found', 404)
        return index()

    @app.get('/join/{token}', include_in_schema=False)
    def join(token: str):
        if not re.fullmatch(r'[A-Za-z0-9_-]{16,128}', token):
            raise AccountError('not_found', 404)
        return index()
