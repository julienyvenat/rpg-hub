from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from rpg_hub.api.app import create_app
from rpg_hub.api.frontend import service_origin
from rpg_hub.config import Settings


def test_spa_routes_assets_headers_and_api_boundary(tmp_path, monkeypatch):
    frontend = tmp_path/'frontend'
    (frontend/'assets').mkdir(parents=True)
    (frontend/'index.html').write_text('<!doctype html><div id="root"></div>')
    (frontend/'assets'/'app.js').write_text('console.log("ready")')
    monkeypatch.setenv('HUB_FRONTEND_DIR', str(frontend))
    app = create_app(Settings(tmp_path/'data', 'sqlite:///'+str(tmp_path/'hub.sqlite')))
    with TestClient(app) as client:
        for path in ('/', '/login', '/register', '/dashboard', '/prepare', '/campaigns/'+str(uuid4()),
                     '/sessions/'+str(uuid4())+'/lobby', '/sessions/'+str(uuid4())+'/journal', '/tv/4F7K2M', '/tv/q9tv3p',
                     '/games/'+str(uuid4())+'/seat', '/comment-jouer', '/how-to-play', '/demo', '/demo/en', '/admin/sante'):
            response = client.get(path)
            assert response.status_code == 200 and '<div id="root">' in response.text
            assert response.headers['Cache-Control'] == 'no-store'
            assert response.headers['Referrer-Policy'] == 'no-referrer'
            assert "script-src 'self'" in response.headers['Content-Security-Policy']
            assert "'unsafe-inline'" not in response.headers['Content-Security-Policy']
        assert client.get('/assets/app.js').status_code == 200
        assert client.get('/assets/../../.env').status_code == 404
        assert client.get('/api/v1/nonexistent').status_code == 404
        assert client.get('/campaigns/not-a-uuid').status_code == 422
        assert client.get('/tv/4F7K2').status_code == 404 and client.get('/tv/4F7K2M9').status_code == 404
        assert client.get('/tv/4F7K').status_code == 404  # ancien code à quatre caractères (ES-5 : six)
        assert client.get('/api/v1/ui/config').json()['rules'] == 'https://rules.jdr.yvenat.eu'
        assert client.get('/api/v1/auth/me').status_code == 401
        bootstrap = client.get('/api/v1/auth/me?optional=true')
        assert bootstrap.status_code == 200
        assert bootstrap.json() == {'user': None, 'csrf_token': None}
        assert bootstrap.headers['Cache-Control'] == 'no-store'


def test_missing_frontend_and_approved_service_origins(tmp_path, monkeypatch):
    monkeypatch.setenv('HUB_FRONTEND_DIR', str(tmp_path/'absent'))
    settings = Settings(tmp_path/'data', 'sqlite:///'+str(tmp_path/'hub.sqlite'))
    app = create_app(settings)
    with TestClient(app) as client:
        assert client.get('/').status_code == 503
        assert client.get('/healthz').status_code == 200
    for value in ('javascript:alert(1)', 'https://user:pass@evil.test', 'https://evil.test/path',
                  'https://evil.test?q=x', 'http://characters.test', 'https://evil.test/#x'):
        monkeypatch.setenv('HUB_CHARACTERS_ORIGIN', value)
        with pytest.raises(ValueError): service_origin('characters', settings)
    monkeypatch.setenv('HUB_CHARACTERS_ORIGIN', 'http://127.0.0.1:8001/')
    assert service_origin('characters', Settings(tmp_path/'dev', 'sqlite://', development=True)) == 'http://127.0.0.1:8001'


def test_canonical_character_assignment_and_presence_with_real_dependency_transport(tmp_path):
    from datetime import timedelta
    import httpx
    from rpg_hub.core.accounts import now, AccountError
    from rpg_hub.identity.claims import verify_token

    origin = 'https://hub.test'
    settings = Settings(tmp_path/'data', 'sqlite:///'+str(tmp_path/'hub.sqlite'), origin=origin)
    app = create_app(settings)
    admin = app.state.accounts.bootstrap('admin', 'A-private-long-password')
    alice = app.state.accounts.register('alice', 'A-private-long-password', app.state.accounts.invite(admin.id))
    gm = {'sub': admin.id, 'token_use': 'user', 'scope': ['hub:read', 'hub:state'], 'campaigns': {}}
    player = gm | {'sub': alice.id}
    campaign = app.state.campaigns.create(gm, {'en': 'Campaign'}, 'codex:universe/demo', 'dnd5e-srd-5.2.1', 'human')
    app.state.campaigns.accept(player, app.state.campaigns.invite(gm, campaign.id))
    game = app.state.sessions.plan(gm, campaign.id, {'en': 'Session'}, now()+timedelta(days=1))
    app.state.sessions.update(gm, game.id, 1, state='open')
    app.state.issuer.rotate()
    requests = []
    def character_service(request):
        requests.append(request)
        assert str(request.url) == 'https://characters.jdr.yvenat.eu/api/v1/characters/alice/authority'
        claims = verify_token(request.headers['Authorization'].removeprefix('Bearer '), app.state.issuer.jwks(),
                              issuer=origin, audience='rpg-characters')
        assert claims['sub'] == alice.id and claims['scope'] == ['characters:read']
        assert request.headers['X-Request-ID']
        return httpx.Response(200, json={'id': 'character/alice', 'owner_sub': alice.id,
             'campaign_ref': campaign.id, 'universe_ref': campaign.universe_ref, 'edition_id': campaign.edition_id})
    app.state.dependencies.transport = httpx.MockTransport(character_service)
    with TestClient(app, base_url=origin) as client:
        login = client.post('/api/v1/auth/login', headers={'Origin': origin},
                            json={'username': 'alice', 'password': 'A-private-long-password'})
        headers = {'Origin': origin, 'X-CSRF-Token': login.json()['csrf_token']}
        assign = '/api/v1/campaigns/'+campaign.id.split('/')[1]+'/character'
        presence = '/api/v1/sessions/'+game.id.split('/')[1]+'/presence'
        for invalid in ('character/alice', 'characters:character/../../alice', 'codex:character/alice'):
            assert client.put(assign, headers=headers, json={'character_ref': invalid}).status_code == 422
            assert client.put(presence, headers=headers, json={'character_ref': invalid}).status_code == 422
        assert requests == []
        canonical = {'character_ref': 'characters:character/alice'}
        assert client.put(assign, headers=headers, json=canonical).status_code == 200
        assert client.put(presence, headers=headers, json=canonical).status_code == 200
        assert len(requests) == 2
        context = client.get(presence.removesuffix('/presence')+'/context').json()
        assert context['participants'][0]['character_ref'] == canonical['character_ref']
        with pytest.raises(AccountError): app.state.campaigns.assign(player, campaign.id, 'character/alice')
        with pytest.raises(AccountError): app.state.sessions.presence(player, game.id, 'character/alice')


def test_csp_lets_the_dashboard_prefetch_only_the_table_bundle(tmp_path, monkeypatch):
    """ART-4 : `<link rel="prefetch">` relève de default-src ; la table y entre, sans rien ouvrir d'autre."""
    frontend = tmp_path/'frontend'
    frontend.mkdir()
    (frontend/'index.html').write_text('<!doctype html><div id="root"></div>')
    monkeypatch.setenv('HUB_FRONTEND_DIR', str(frontend))
    monkeypatch.setenv('HUB_TABLE_ORIGIN', 'https://table.test')
    with TestClient(create_app(Settings(tmp_path/'data', 'sqlite:///'+str(tmp_path/'hub.sqlite')))) as client:
        policy = dict(part.strip().split(' ', 1) for part in
                      client.get('/dashboard').headers['Content-Security-Policy'].split(';'))
    assert policy['default-src'] == "'self' https://table.test"
    for directive in ('script-src', 'style-src', 'connect-src', 'font-src', 'frame-src', 'worker-src',
                      'media-src', 'manifest-src'):
        assert policy[directive] == "'self'", directive
    assert policy['img-src'] == "'self' data:"  # capture du signalement (ME-17) : une image n'exécute aucun code
    assert policy['object-src'] == "'none'" and policy['frame-ancestors'] == "'none'"
