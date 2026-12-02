"""Routes « Claude comme MJ » : serveur d'autorisation OAuth des connecteurs MCP, réglages du membre, introspection.

Le flux suit la spécification d'autorisation MCP (2025-06-18) : la passerelle gm-agents annonce le hub comme serveur
d'autorisation ; Claude lit `/.well-known/oauth-authorization-server`, s'enregistre (`/oauth/register`), envoie le membre
sur `/oauth/claude/authorize` (connexion au hub puis consentement explicite) et échange le code avec PKCE.
"""
from html import escape
from typing import Literal
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import UUID

from fastapi import Depends, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import Field, StrictBool, StrictInt
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse

from rpg_hub.core.accounts import AccountError, csrf
from .claude import ClaudeAccess

FORM_LIMIT = 4096
OAUTH_ERRORS = {'invalid_redirect_uri': 'invalid_redirect_uri', 'invalid_client_metadata': 'invalid_client_metadata',
                'invalid_client': 'invalid_client', 'invalid_target': 'invalid_target'}


async def read_form(request, fields):
    """Formulaire urlencoded borné : chaque champ au plus une fois, rien d'autre que `fields`."""
    if request.headers.get('Content-Type', '').split(';')[0].strip() != 'application/x-www-form-urlencoded':
        raise AccountError('invalid_request', 400)
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > FORM_LIMIT:
            raise AccountError('invalid_request', 400)
    try:
        parsed = parse_qs(raw.decode(), strict_parsing=bool(raw), max_num_fields=len(fields))
    except (ValueError, UnicodeDecodeError):
        raise AccountError('invalid_request', 400) from None
    if any(len(v) != 1 for v in parsed.values()) or set(parsed) - set(fields):
        raise AccountError('invalid_request', 400)
    return {k: v[0] for k, v in parsed.items()}


def oauth_error(code, status=400, description=None):
    body = {'error': code}
    if description:
        body['error_description'] = description
    return JSONResponse(body, status_code=status, headers={'Cache-Control': 'no-store', 'Pragma': 'no-cache'})


PAGE = """<!doctype html><html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} · RPG Hub</title><style>body{{font-family:system-ui,sans-serif;max-width:40rem;margin:3rem auto;padding:0 1rem;
line-height:1.5;color:#ecebf1;background:#16161a}}.panel{{background:#1f1f25;border:1px solid #3a3944;border-radius:.75rem;padding:1.5rem}}
button,a.button{{font:inherit;min-height:44px;padding:.6rem 1.1rem;border-radius:.5rem;border:1px solid #d4af64;margin-right:.5rem;cursor:pointer;
background:transparent;color:#d4af64}}button.primary{{background:#d4af64;color:#16161a}}a.button{{display:inline-block;text-decoration:none}}
a{{color:#d4af64}}small{{color:#a3a2ad}}:focus-visible{{outline:3px solid #e9c983;outline-offset:3px}}</style></head>
<body><main class="panel">{body}</main></body></html>"""


def page(title, body, *, form_target=None):
    sources = "'self'" + (' ' + form_target if form_target else '')
    # `same-origin` et non `no-referrer` : sinon le navigateur envoie `Origin: null` avec le formulaire de consentement.
    return HTMLResponse(PAGE.format(title=escape(title), body=body), headers={
        'Cache-Control': 'no-store', 'Referrer-Policy': 'same-origin', 'X-Content-Type-Options': 'nosniff',
        'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; "
                                   "frame-ancestors 'none'; form-action " + sources})


def register_claude(app, accounts, settings, Input, mutation):
    claude = ClaudeAccess(accounts, settings)
    app.state.claude = claude
    bearer = HTTPBearer(auto_error=False)

    def current(request: Request):
        return accounts.authenticate(request.cookies.get(settings.cookie_name))[0]

    # -- Métadonnées et enregistrement ---------------------------------------------------------------------------------

    @app.get('/.well-known/oauth-authorization-server', include_in_schema=False)
    def metadata():
        origin = settings.origin
        return JSONResponse({
            'issuer': origin,
            'authorization_endpoint': origin+'/oauth/claude/authorize',
            'token_endpoint': origin+'/oauth/claude/token',
            'registration_endpoint': origin+'/oauth/register',
            'revocation_endpoint': origin+'/oauth/claude/revoke',
            'response_types_supported': ['code'],
            'grant_types_supported': ['authorization_code', 'refresh_token'],
            'code_challenge_methods_supported': ['S256'],
            'token_endpoint_auth_methods_supported': ['none'],
            'revocation_endpoint_auth_methods_supported': ['none'],
            'scopes_supported': ['claude-gm'],
            'service_documentation': origin+'/profile/claude',
        }, headers={'Cache-Control': 'public, max-age=300'})

    @app.post('/oauth/register', include_in_schema=False)
    async def register(request: Request):
        if request.headers.get('Content-Type', '').split(';')[0].strip() != 'application/json':
            return oauth_error('invalid_client_metadata')
        raw = await request.body()
        if len(raw) > FORM_LIMIT:
            return oauth_error('invalid_client_metadata')
        try:
            import json
            body = json.loads(raw)
            if not isinstance(body, dict):
                raise ValueError()
        except ValueError:
            return oauth_error('invalid_client_metadata')
        # Pas de budget par IP ici : derrière le proxy (ou depuis les serveurs de Claude), toutes les requêtes partagent
        # la même adresse. La limite par IP source est celle de Traefik ; le hub borne le nombre de clients et purge
        # ceux qui n'ont jamais servi.
        try:
            return JSONResponse(claude.register_client(body), status_code=201, headers={'Cache-Control': 'no-store'})
        except AccountError as exc:
            if exc.status == 503:
                return oauth_error('temporarily_unavailable', 503)
            return oauth_error(OAUTH_ERRORS.get(exc.code, 'invalid_client_metadata'))

    # -- Autorisation : connexion au hub puis consentement explicite --------------------------------------------------

    def authorization_params(values):
        names = ('response_type', 'client_id', 'redirect_uri', 'code_challenge', 'code_challenge_method', 'state',
                 'resource', 'scope')
        params = {k: values.get(k) for k in names if values.get(k) is not None}
        if any(not isinstance(v, str) or len(v) > 512 for v in params.values()):
            raise AccountError('invalid_request', 400)
        return params

    def redirect_error(params, code):
        query = {'error': code}
        if params.get('state'):
            query['state'] = params['state']
        query['iss'] = settings.origin  # RFC 9207
        return RedirectResponse(params['redirect_uri']+('&' if '?' in params['redirect_uri'] else '?')+urlencode(query),
                                status_code=303, headers={'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'})

    def validate(params):
        """Client et adresse de retour d'abord : sans eux, jamais de redirection (RFC 6749 §4.1.2.1)."""
        try:
            client = claude.client(params.get('client_id'), params.get('redirect_uri'))
        except AccountError:
            return None, page('Connexion refusée', '<h1>Connexion refusée</h1><p>Cette application n\'est pas '
                              'enregistrée auprès du hub ou son adresse de retour ne correspond pas.</p>')
        if (params.get('response_type') != 'code' or params.get('code_challenge_method') != 'S256'
                or not params.get('code_challenge') or len(params['code_challenge']) != 43):
            return None, redirect_error(params, 'invalid_request')
        try:
            claude.check_resource(params.get('resource'))
        except AccountError:
            return None, redirect_error(params, 'invalid_target')
        return client, None

    @app.get('/oauth/claude/authorize', include_in_schema=False)
    def authorize(request: Request):
        params = authorization_params(dict(request.query_params))
        client, refusal = validate(params)
        if refusal is not None:
            return refusal
        try:
            user, _ = accounts.authenticate(request.cookies.get(settings.cookie_name))
        except AccountError as exc:
            if exc.status != 401:
                raise
            target = '/oauth/claude/authorize?'+urlencode(params)
            return RedirectResponse('/login?'+urlencode({'next': target}), status_code=303,
                                    headers={'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'})
        name = escape(client.client_name)
        if not claude.preference(user):
            return page('Option désactivée', '<h1>« Claude comme MJ » est désactivé</h1><p>Activez d\'abord l\'option '
                        'dans votre profil du hub, puis relancez la connexion depuis votre application Claude.</p>'
                        '<p><a class="button" href="/profile/claude">Ouvrir mon profil</a></p>')
        hidden = ''.join('<input type="hidden" name="%s" value="%s">' % (escape(k), escape(v)) for k, v in params.items())
        hidden += '<input type="hidden" name="csrf_token" value="%s">' % escape(csrf(request.cookies[settings.cookie_name]))
        target = urlsplit(params['redirect_uri'])
        return page('Autoriser Claude', (
            '<h1>Autoriser « %s » ?</h1>'
            '<p>Vous êtes connecté au hub en tant que <strong>%s</strong>.</p>'
            '<p>Cette application Claude, <strong>avec votre abonnement personnel</strong>, pourra agir en votre nom :</p>'
            '<ul><li>comme <strong>maître de jeu</strong> dans les campagnes où vous êtes MJ (vision MJ, secrets compris) ;</li>'
            '<li>comme <strong>aide du joueur</strong> dans les campagnes où vous jouez, avec seulement ce que vous voyez ;</li>'
            '<li>comme <strong>créateur d\'univers</strong> : créer des univers et écrire dans ceux que vous avez créés ou dont '
            'vous êtes co-créateur.</li></ul>'
            '<p>Elle n\'aura accès à aucune autre campagne, à aucun autre univers, ni à l\'administration du hub. L\'accès dure au plus 30 jours '
            'et vous pouvez le retirer à tout moment depuis votre profil.</p>'
            '<p><small>Retour vers : %s</small></p>'
            '<form method="post" action="/oauth/claude/authorize/confirm">%s'
            '<button class="primary" type="submit" name="decision" value="allow">Autoriser</button>'
            '<button type="submit" name="decision" value="deny">Refuser</button></form>'
        ) % (name, escape(user.username), escape(target.scheme+'://'+(target.netloc or '')), hidden),
            form_target=target.scheme+'://'+target.netloc)

    @app.post('/oauth/claude/authorize/confirm', include_in_schema=False)
    async def confirm(request: Request):
        # `null` : navigateur qui masque l'origine ; le jeton CSRF lié au cookie reste exigé ci-dessous.
        if request.headers.get('Origin') not in (settings.origin, 'null'):
            raise AccountError('origin_invalid', 403)
        values = await read_form(request, ('response_type', 'client_id', 'redirect_uri', 'code_challenge',
                                           'code_challenge_method', 'state', 'resource', 'scope', 'csrf_token', 'decision'))
        cookie = request.cookies.get(settings.cookie_name)
        accounts.mutation(cookie, values.pop('csrf_token', None))
        decision = values.pop('decision', None)
        params = authorization_params(values)
        client, refusal = validate(params)
        if refusal is not None:
            return refusal
        if decision != 'allow':
            return redirect_error(params, 'access_denied')
        try:
            code = claude.authorize(cookie, client.client_id, params['redirect_uri'], params['code_challenge'])
        except AccountError as exc:
            if exc.code == 'claude_gm_disabled':
                return redirect_error(params, 'access_denied')
            raise
        query = {'code': code}
        if params.get('state'):
            query['state'] = params['state']
        query['iss'] = settings.origin  # RFC 9207
        return RedirectResponse(params['redirect_uri']+('&' if '?' in params['redirect_uri'] else '?')+urlencode(query),
                                status_code=303, headers={'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'})

    # -- Jetons -------------------------------------------------------------------------------------------------------

    @app.post('/oauth/claude/token', include_in_schema=False)
    async def token(request: Request):
        if request.headers.get('Origin') is not None:
            return oauth_error('invalid_request', 400, 'backend exchange required')
        try:
            values = await read_form(request, ('grant_type', 'code', 'redirect_uri', 'client_id', 'code_verifier',
                                               'refresh_token', 'resource', 'scope'))
        except AccountError:
            return oauth_error('invalid_request')
        # Échecs comptés par client ENREGISTRÉ, jamais par IP : derrière le proxy et depuis les serveurs de Claude, tous les
        # membres partagent la même adresse ; un client inconnu est refusé sans rien compter.
        client_id = values.get('client_id')
        if not claude.known_client(client_id):
            return oauth_error('invalid_client', 401)
        try:
            accounts.throttle('claude-token', client_id, 'client:'+client_id, record=False)
            claude.check_resource(values.get('resource'))
            if values.get('grant_type') == 'authorization_code':
                result = claude.exchange(values.get('code'), values.get('client_id'), values.get('redirect_uri'),
                                         values.get('code_verifier'))
            elif values.get('grant_type') == 'refresh_token':
                result = claude.refresh(values.get('refresh_token'), values.get('client_id'))
            else:
                return oauth_error('unsupported_grant_type')
        except AccountError as exc:
            if exc.status == 429:
                return oauth_error('temporarily_unavailable', 429)
            accounts.throttle('claude-token', client_id, 'client:'+client_id, check=False)
            if exc.code == 'invalid_target':
                return oauth_error('invalid_target')
            return oauth_error('invalid_grant')
        return JSONResponse(result, headers={'Cache-Control': 'no-store', 'Pragma': 'no-cache'})

    @app.post('/oauth/claude/revoke', include_in_schema=False)
    async def revoke_token(request: Request):
        try:
            values = await read_form(request, ('token', 'token_type_hint', 'client_id'))
        except AccountError:
            return oauth_error('invalid_request')
        claude.revoke_token(values.get('token'))
        return Response(status_code=200, headers={'Cache-Control': 'no-store'})

    # -- Introspection par la passerelle gm-agents ---------------------------------------------------------------------

    class Introspection(Input):
        token: str = Field(min_length=1, max_length=128)

    @app.post('/api/v1/claude/introspect')
    def introspect(body: Introspection, request: Request,
                   credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
        if credentials is None or request.headers.get('Origin') is not None:
            raise AccountError('unauthorized', 401)
        actor = app.state.hub_identity.bearer(credentials.credentials)
        if (actor['token_use'] != 'service' or actor['sub'] != 'service/gm-agents'
                or 'hub:membership' not in actor['scope']):
            raise AccountError('forbidden', 403)
        return claude.introspect(body.token)

    class CodexToken(Introspection):
        universe_id: str | None = Field(default=None, pattern=r'^universe/[a-z0-9]+(?:[_-][a-z0-9]+)*$', max_length=128)

    @app.post('/api/v1/claude/codex-token')
    def codex_token(body: CodexToken, request: Request, response: Response,
                    credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
        if credentials is None or request.headers.get('Origin') is not None:
            raise AccountError('unauthorized', 401)
        actor = app.state.hub_identity.bearer(credentials.credentials)
        if (actor['token_use'] != 'service' or actor['sub'] != 'service/gm-agents'
                or 'hub:membership' not in actor['scope']):
            raise AccountError('forbidden', 403)
        response.headers['Cache-Control'] = 'no-store'
        return claude.codex_token(body.token, body.universe_id, app.state.issuer)

    # -- Réglages du membre (CM-1, CM-2) -------------------------------------------------------------------------------

    class Preference(Input):
        enabled: StrictBool

    class PersonalToken(Input):
        label: str = Field(min_length=1, max_length=80)
        days: StrictInt = Field(ge=1, le=30)

    def overview(user):
        return {'enabled': claude.preference(user), 'connections': claude.grants(user),
                'mcp_url': settings.claude_resource}

    @app.get('/api/v1/me/claude')
    def me(user=Depends(current)):
        return overview(user)

    @app.put('/api/v1/me/claude')
    def set_preference(body: Preference, user=Depends(mutation)):
        claude.set_preference(user, body.enabled)
        return overview(user)

    @app.post('/api/v1/me/claude/tokens', status_code=201)
    def personal(body: PersonalToken, response: Response, user=Depends(mutation)):
        response.headers['Cache-Control'] = 'no-store'
        return claude.personal_token(user, body.label.strip() or 'Jeton personnel', body.days)

    @app.delete('/api/v1/me/claude/connections/{ident}')
    def revoke(ident: UUID, user=Depends(mutation)):
        claude.revoke(user, 'claude-grant/'+str(ident))
        return overview(user)

    @app.delete('/api/v1/me/claude/connections')
    def revoke_all(user=Depends(mutation)):
        claude.revoke_all(user)
        return overview(user)

    # -- Aide du joueur par campagne (CM-24) ---------------------------------------------------------------------------

    class Help(Input):
        enabled: StrictBool
        target: str = Field(pattern=r'^(campaign|me|user/[0-9a-f-]{36})$')

    @app.get('/api/v1/campaigns/{ident}/claude-help')
    def help_settings(ident: UUID, actor=Depends(app.state.hub_scoped('hub:read'))):
        return claude.help_settings(actor, 'campaign/'+str(ident), app.state.campaigns)

    @app.put('/api/v1/campaigns/{ident}/claude-help')
    def set_help(ident: UUID, body: Help, actor=Depends(app.state.hub_scoped('hub:write', True))):
        return claude.set_help(actor, 'campaign/'+str(ident), app.state.campaigns, enabled=body.enabled,
                               target=body.target)
