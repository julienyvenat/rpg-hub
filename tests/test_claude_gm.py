"""« Claude comme MJ », lot 1 (CM-1 à CM-3, CM-24) : option par membre, OAuth des connecteurs MCP, jetons personnels,
introspection par la passerelle, révocation, expiration et périmètre des campagnes (CDC §13 « par rôle »)."""
import base64
from datetime import timedelta
import hashlib
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient
import pytest
from sqlmodel import Session, select

from rpg_hub.api.app import create_app
from rpg_hub.config import Settings
from rpg_hub.core.accounts import now
from rpg_hub.core.campaigns import Membership
from rpg_hub.identity.claude import ClaudeGrant, ClaudeToken

ORIGIN = 'https://hub.test'
GATEWAY = 'https://gm-agents.test/mcp'
PASSWORD = 'A-private-long-password'
CALLBACK = 'https://claude.ai/api/mcp/auth_callback'
VERIFIER = 'v'*64
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip('=')


class ValidDependencies:
    def universe(self, *args): pass
    def character(self, *args): pass


@pytest.fixture
def setup(tmp_path):
    app = create_app(Settings(tmp_path, 'sqlite:///'+str(tmp_path/'hub.sqlite'), origin=ORIGIN, claude_resource=GATEWAY),
                     dependencies=ValidDependencies())
    accounts = app.state.accounts
    admin = accounts.bootstrap('admin', PASSWORD)
    users = {}
    for name in ('gina', 'paul', 'eve'):
        users[name] = accounts.register(name, PASSWORD, accounts.invite(admin.id))
    app.state.issuer.rotate()
    _, cookie = accounts.login('admin', PASSWORD, 'local')
    secrets = {service: app.state.issuer.register_service(admin.id, cookie, service, {'rpg-hub': ['hub:membership']}, {})
               for service in ('gm-agents', 'media')}
    yield app, users, secrets
    accounts.close()


def actor(user):
    return {'sub': user.id, 'token_use': 'user', 'scope': ['hub:read', 'hub:write'], 'campaigns': {}}


def campaign(app, owner, *players):
    c = app.state.campaigns.create(actor(owner), {'fr': 'Le Phare des Brumes'}, 'codex:universe/demo', 'dnd5e-srd-5.2.1', 'ai')
    with Session(app.state.accounts.engine) as session:
        for player in players:
            session.add(Membership(campaign_id=c.id, user_id=player.id, role='player'))
        session.commit()
    return c.id


def browser(app, name):
    client = TestClient(app, base_url=ORIGIN, headers={'Origin': ORIGIN})
    response = client.post('/api/v1/auth/login', json={'username': name, 'password': PASSWORD})
    assert response.status_code == 200
    client.headers['X-CSRF-Token'] = response.json()['csrf_token']
    return client


def gateway(app, secrets, service='gm-agents'):
    token = app.state.issuer.service_token(service, secrets[service], 'rpg-hub', ['hub:membership'])['access_token']
    client = TestClient(app, base_url=ORIGIN)

    def introspect(value):
        response = client.post('/api/v1/claude/introspect', json={'token': value}, headers={'Authorization': 'Bearer '+token})
        return response.status_code, response.json()
    return introspect


def profiles(body):
    return {ref: c['profile'] for ref, c in body['campaigns'].items()}


def register_client(app, uris=(CALLBACK,)):
    response = TestClient(app, base_url=ORIGIN).post('/oauth/register', json={
        'client_name': 'Claude', 'redirect_uris': list(uris), 'token_endpoint_auth_method': 'none',
        'grant_types': ['authorization_code', 'refresh_token'], 'response_types': ['code']})
    return response


def consent(client, client_id, *, decision='allow', resource=GATEWAY):
    params = {'response_type': 'code', 'client_id': client_id, 'redirect_uri': CALLBACK, 'code_challenge': CHALLENGE,
              'code_challenge_method': 'S256', 'state': 'state-123', 'resource': resource}
    page = client.get('/oauth/claude/authorize', params=params, follow_redirects=False)
    if page.status_code != 200 or 'name="csrf_token"' not in page.text:
        return page
    form = dict(params, csrf_token=client.headers['X-CSRF-Token'], decision=decision)
    return client.post('/oauth/claude/authorize/confirm', data=form, follow_redirects=False)


def token_request(app, **form):
    return TestClient(app, base_url=ORIGIN).post('/oauth/claude/token', data=form)


def connect(app, client):
    client_id = register_client(app).json()['client_id']
    redirect = consent(client, client_id)
    assert redirect.status_code == 303, redirect.text
    query = parse_qs(urlsplit(redirect.headers['location']).query)
    response = token_request(app, grant_type='authorization_code', code=query['code'][0], redirect_uri=CALLBACK,
                             client_id=client_id, code_verifier=VERIFIER, resource=GATEWAY)
    assert response.status_code == 200, response.text
    return client_id, response.json()


def enable(client, enabled=True):
    response = client.put('/api/v1/me/claude', json={'enabled': enabled})
    assert response.status_code == 200
    return response.json()


def test_option_is_off_by_default_and_blocks_every_connection(setup):
    app, users, _ = setup
    gina = browser(app, 'gina')
    view = gina.get('/api/v1/me/claude').json()
    assert view == {'enabled': False, 'connections': [], 'mcp_url': GATEWAY}
    assert gina.post('/api/v1/me/claude/tokens', json={'label': 'Claude Code', 'days': 7}).status_code == 403
    client_id = register_client(app).json()['client_id']
    page = consent(gina, client_id)
    assert page.status_code == 200 and 'est désactivé' in page.text and 'csrf_token' not in page.text
    # Seul le membre connecté règle son option (cookie + CSRF + origine).
    assert TestClient(app, base_url=ORIGIN).put('/api/v1/me/claude', json={'enabled': True}).status_code in (401, 403)
    no_csrf = TestClient(app, base_url=ORIGIN, headers={'Origin': ORIGIN}, cookies=gina.cookies)
    assert no_csrf.put('/api/v1/me/claude', json={'enabled': True}).status_code == 403


def test_metadata_and_dynamic_registration_restrict_redirects(setup):
    app, _, _ = setup
    meta = TestClient(app, base_url=ORIGIN).get('/.well-known/oauth-authorization-server').json()
    assert meta['issuer'] == ORIGIN and meta['code_challenge_methods_supported'] == ['S256']
    assert meta['registration_endpoint'] == ORIGIN+'/oauth/register'
    assert meta['token_endpoint_auth_methods_supported'] == ['none']
    ok = register_client(app, (CALLBACK, 'http://localhost:33418/callback', 'http://127.0.0.1/cb'))
    assert ok.status_code == 201 and ok.json()['client_id'].startswith('claude-') and 'client_secret' not in ok.json()
    for uri in ('https://evil.example/callback', 'http://claude.ai/callback', 'https://claude.ai.evil.example/cb',
                'https://user@claude.ai/cb', 'https://claude.ai/cb#x', 'javascript:alert(1)'):
        refused = register_client(app, (uri,))
        assert refused.status_code == 400 and refused.json()['error'] == 'invalid_redirect_uri', uri
    confidential = TestClient(app, base_url=ORIGIN).post('/oauth/register', json={
        'redirect_uris': [CALLBACK], 'token_endpoint_auth_method': 'private_key_jwt'})
    assert confidential.json()['error'] == 'invalid_client_metadata'


def test_oauth_flow_consent_pkce_and_single_use_code(setup):
    app, users, _ = setup
    gina = browser(app, 'gina')
    enable(gina)
    client_id = register_client(app).json()['client_id']
    anonymous = TestClient(app, base_url=ORIGIN)
    login = anonymous.get('/oauth/claude/authorize', params={
        'response_type': 'code', 'client_id': client_id, 'redirect_uri': CALLBACK, 'code_challenge': CHALLENGE,
        'code_challenge_method': 'S256', 'state': 's'}, follow_redirects=False)
    assert login.status_code == 303 and login.headers['location'].startswith('/login?next=%2Foauth%2Fclaude%2Fauthorize')
    page = gina.get('/oauth/claude/authorize', params={
        'response_type': 'code', 'client_id': client_id, 'redirect_uri': CALLBACK, 'code_challenge': CHALLENGE,
        'code_challenge_method': 'S256', 'state': 's'})
    assert 'Autoriser' in page.text and 'gina' in page.text
    assert "form-action 'self' https://claude.ai" in page.headers['content-security-policy']
    denied = consent(gina, client_id, decision='deny')
    assert denied.status_code == 303 and 'error=access_denied' in denied.headers['location']
    redirect = consent(gina, client_id)
    query = parse_qs(urlsplit(redirect.headers['location']).query)
    assert redirect.headers['location'].startswith(CALLBACK) and query['state'] == ['state-123'] and query['iss'] == [ORIGIN]
    code = query['code'][0]
    bad = token_request(app, grant_type='authorization_code', code=code, redirect_uri=CALLBACK, client_id=client_id,
                        code_verifier='w'*64)
    assert bad.status_code == 400 and bad.json() == {'error': 'invalid_grant'}
    good = token_request(app, grant_type='authorization_code', code=code, redirect_uri=CALLBACK, client_id=client_id,
                         code_verifier=VERIFIER)
    body = good.json()
    assert good.status_code == 200 and body['token_type'] == 'Bearer' and body['expires_in'] == 3600
    assert body['access_token'].startswith('rpgca_') and body['refresh_token'].startswith('rpgcr_')
    again = token_request(app, grant_type='authorization_code', code=code, redirect_uri=CALLBACK, client_id=client_id,
                          code_verifier=VERIFIER)
    assert again.json() == {'error': 'invalid_grant'}
    # Aucun jeton ni code en clair en base.
    with Session(app.state.accounts.engine) as session:
        hashes = [row.token_hash for row in session.exec(select(ClaudeToken))]
    assert body['access_token'] not in hashes and len(hashes) == 2
    # Une autre ressource que la passerelle est refusée (RFC 8707), à l'autorisation comme au jeton.
    wrong = consent(gina, client_id, resource='https://evil.example/mcp')
    assert wrong.status_code == 303 and 'error=invalid_target' in wrong.headers['location']
    assert token_request(app, grant_type='refresh_token', refresh_token=body['refresh_token'], client_id=client_id,
                         resource='https://evil.example/mcp').json() == {'error': 'invalid_target'}
    # La confirmation exige l'origine du hub et le jeton CSRF.
    forged = TestClient(app, base_url=ORIGIN, headers={'Origin': 'https://evil.example'}, cookies=gina.cookies)
    assert forged.post('/oauth/claude/authorize/confirm', data={'client_id': client_id}).status_code == 403
    no_csrf = TestClient(app, base_url=ORIGIN, headers={'Origin': ORIGIN}, cookies=gina.cookies)
    assert no_csrf.post('/oauth/claude/authorize/confirm', data={
        'response_type': 'code', 'client_id': client_id, 'redirect_uri': CALLBACK, 'code_challenge': CHALLENGE,
        'code_challenge_method': 'S256', 'decision': 'allow'}, follow_redirects=False).status_code == 403


def test_unknown_client_or_redirect_never_redirects(setup):
    app, _, _ = setup
    gina = browser(app, 'gina')
    enable(gina)
    client_id = register_client(app).json()['client_id']
    for cid, uri in (('claude-'+'0'*32, CALLBACK), (client_id, 'https://claude.ai/other')):
        page = gina.get('/oauth/claude/authorize', params={'response_type': 'code', 'client_id': cid, 'redirect_uri': uri,
                        'code_challenge': CHALLENGE, 'code_challenge_method': 'S256'}, follow_redirects=False)
        assert page.status_code == 200 and 'Connexion refusée' in page.text


def test_introspection_scopes_campaigns_to_current_roles(setup):
    app, users, secrets = setup
    mine = campaign(app, users['gina'], users['paul'])
    other = campaign(app, users['eve'])
    gina = browser(app, 'gina')
    enable(gina)
    _, tokens = connect(app, gina)
    introspect = gateway(app, secrets)
    status, body = introspect(tokens['access_token'])
    assert status == 200 and body['active'] is True and body['sub'] == users['gina'].id
    assert {ref: c['profile'] for ref, c in body['campaigns'].items()} == {mine: 'gm'}
    assert body['campaigns'][mine]['universe_ref'] == 'codex:universe/demo' and body['campaigns'][mine]['characters'] == []
    # Seule la passerelle gm-agents, avec hub:membership, peut introspecter.
    assert gateway(app, secrets, 'media')(tokens['access_token'])[0] == 403
    assert TestClient(app, base_url=ORIGIN).post('/api/v1/claude/introspect', json={'token': 'x'}).status_code == 401
    # Un jeton de rafraîchissement n'est jamais un jeton d'accès.
    assert introspect(tokens['refresh_token'])[1] == {'active': False}
    assert introspect('rpgca_'+'A'*43)[1] == {'active': False}
    # Exclu de la campagne : elle disparaît aussitôt du périmètre.
    paul = browser(app, 'paul')
    enable(paul)
    paul_token = paul.post('/api/v1/me/claude/tokens', json={'label': 'Claude Code', 'days': 3}).json()['token']
    assert profiles(introspect(paul_token)[1]) == {mine: 'player'}
    with Session(app.state.accounts.engine) as session:
        member = session.get(Membership, (mine, users['paul'].id))
        member.character_ref = 'characters:character/paul-hero'
        session.add(member)
        session.commit()
    assert introspect(paul_token)[1]['campaigns'][mine]['characters'] == ['characters:character/paul-hero']
    assert introspect(tokens['access_token'])[1]['campaigns'][mine]['characters'] == ['characters:character/paul-hero']
    app.state.campaigns.remove(actor(users['gina']), mine, users['paul'].id)
    assert introspect(paul_token)[1]['campaigns'] == {}


def test_player_help_toggles_by_player_and_gm(setup):
    app, users, secrets = setup
    mine = campaign(app, users['gina'], users['paul'], users['eve'])
    introspect = gateway(app, secrets)
    tokens = {}
    for name in ('paul', 'eve'):
        client = browser(app, name)
        enable(client)
        tokens[name] = client.post('/api/v1/me/claude/tokens', json={'label': 'test', 'days': 1}).json()['token']
    scope = lambda name: profiles(introspect(tokens[name])[1])
    path = '/api/v1/campaigns/'+mine.removeprefix('campaign/')+'/claude-help'
    gina, paul = browser(app, 'gina'), browser(app, 'paul')
    assert scope('paul') == {mine: 'player'} and scope('eve') == {mine: 'player'}  # activée par défaut
    assert paul.put(path, json={'enabled': False, 'target': 'me'}).json()['self_enabled'] is False
    assert scope('paul') == {} and scope('eve') == {mine: 'player'}
    assert paul.put(path, json={'enabled': True, 'target': 'me'}).status_code == 200 and scope('paul') == {mine: 'player'}
    # Un joueur ne règle que lui-même.
    assert paul.put(path, json={'enabled': False, 'target': 'campaign'}).status_code == 403
    assert paul.put(path, json={'enabled': False, 'target': users['eve'].id}).status_code == 403
    # Le MJ coupe pour un joueur précis, puis pour tous.
    view = gina.put(path, json={'enabled': False, 'target': users['eve'].id}).json()
    assert {p['user_id']: p['effective'] for p in view['players']} == {users['paul'].id: True, users['eve'].id: False}
    assert scope('eve') == {} and scope('paul') == {mine: 'player'}
    # Le joueur ne lève pas la coupure du MJ.
    browser(app, 'eve').put(path, json={'enabled': True, 'target': 'me'})
    assert scope('eve') == {}
    gina.put(path, json={'enabled': False, 'target': 'campaign'})
    assert scope('paul') == {} and paul.get(path).json()['campaign_enabled'] is False
    gina.put(path, json={'enabled': True, 'target': 'campaign'})
    gina.put(path, json={'enabled': True, 'target': users['eve'].id})
    assert scope('paul') == {mine: 'player'} and scope('eve') == {mine: 'player'}
    # Le MJ garde toujours son profil MJ ; un non-membre ne voit rien.
    assert browser(app, 'admin').get(path).status_code == 404


def test_revocation_expiry_and_refresh_rotation(setup):
    app, users, secrets = setup
    mine = campaign(app, users['gina'])
    gina = browser(app, 'gina')
    enable(gina)
    introspect = gateway(app, secrets)
    client_id, first = connect(app, gina)
    rotated = token_request(app, grant_type='refresh_token', refresh_token=first['refresh_token'], client_id=client_id)
    second = rotated.json()
    assert rotated.status_code == 200 and second['refresh_token'] != first['refresh_token']
    assert profiles(introspect(second['access_token'])[1]) == {mine: 'gm'}
    # Rejouer un jeton de rafraîchissement déjà utilisé coupe toute la connexion.
    replay = token_request(app, grant_type='refresh_token', refresh_token=first['refresh_token'], client_id=client_id)
    assert replay.json() == {'error': 'invalid_grant'}
    assert introspect(second['access_token'])[1] == {'active': False}
    assert token_request(app, grant_type='refresh_token', refresh_token=second['refresh_token'],
                         client_id=client_id).json() == {'error': 'invalid_grant'}
    # Révocation depuis le profil.
    _, third = connect(app, gina)
    connections = gina.get('/api/v1/me/claude').json()['connections']
    assert [c['kind'] for c in connections] == ['oauth'] and connections[0]['last_used_at'] is None
    assert introspect(third['access_token'])[1]['active'] is True
    assert gina.get('/api/v1/me/claude').json()['connections'][0]['last_used_at'] is not None
    ident = connections[0]['id'].removeprefix('claude-grant/')
    deleted = gina.delete('/api/v1/me/claude/connections/'+ident)
    assert deleted.status_code == 200 and deleted.json()['connections'] == [], deleted.text
    assert introspect(third['access_token'])[1] == {'active': False}
    assert browser(app, 'eve').delete('/api/v1/me/claude/connections/'+ident).status_code == 404
    # Révocation RFC 7009 par le client lui-même.
    _, fourth = connect(app, gina)
    assert TestClient(app, base_url=ORIGIN).post('/oauth/claude/revoke', data={'token': fourth['access_token']}).status_code == 200
    assert introspect(fourth['access_token'])[1] == {'active': False}
    # Expiration : jeton d'accès, puis connexion entière.
    _, fifth = connect(app, gina)
    with Session(app.state.accounts.engine) as session:
        for row in session.exec(select(ClaudeToken).where(ClaudeToken.kind == 'access')):
            row.expires_at = now()-timedelta(seconds=1)
            session.add(row)
        session.commit()
    assert introspect(fifth['access_token'])[1] == {'active': False}
    personal = gina.post('/api/v1/me/claude/tokens', json={'label': 'Claude Code', 'days': 1}).json()
    assert introspect(personal['token'])[1]['token_kind'] == 'personal'
    with Session(app.state.accounts.engine) as session:
        grant = session.get(ClaudeGrant, personal['id'])
        grant.expires_at = now()-timedelta(seconds=1)
        session.add(grant)
        session.commit()
    assert introspect(personal['token'])[1] == {'active': False}
    # Couper l'option révoque tout ; la réactiver ne ressuscite rien.
    _, sixth = connect(app, gina)
    other = gina.post('/api/v1/me/claude/tokens', json={'label': 'Claude Code', 'days': 30}).json()['token']
    assert enable(gina, False)['connections'] == []
    enable(gina, True)
    assert introspect(sixth['access_token'])[1] == {'active': False} and introspect(other)[1] == {'active': False}
    assert gina.post('/api/v1/me/claude/tokens', json={'label': 'x', 'days': 31}).status_code == 422


def test_inactive_account_is_refused(setup):
    app, users, secrets = setup
    gina = browser(app, 'gina')
    enable(gina)
    token = gina.post('/api/v1/me/claude/tokens', json={'label': 'test', 'days': 1}).json()['token']
    introspect = gateway(app, secrets)
    assert introspect(token)[1]['active'] is True
    from rpg_hub.core.accounts import User
    with Session(app.state.accounts.engine) as session:
        user = session.get(User, users['gina'].id)
        user.active = False
        session.add(user)
        session.commit()
    assert introspect(token)[1] == {'active': False}


def test_review_token_endpoint_cannot_be_locked_by_strangers(setup):
    """Revue : les échecs ne sont pas comptés par IP (proxy, serveurs de Claude partagés) mais par client enregistré."""
    app, users, _ = setup
    for n in range(40):
        bogus = token_request(app, grant_type='refresh_token', refresh_token='rpgcr_'+'A'*43, client_id='x%d' % n)
        assert bogus.status_code == 401 and bogus.json() == {'error': 'invalid_client'}
    attacker = register_client(app).json()['client_id']
    for _ in range(12):
        token_request(app, grant_type='refresh_token', refresh_token='rpgcr_'+'A'*43, client_id=attacker)
    assert token_request(app, grant_type='refresh_token', refresh_token='rpgcr_'+'A'*43,
                         client_id=attacker).json() == {'error': 'temporarily_unavailable'}
    gina = browser(app, 'gina')
    enable(gina)
    connect(app, gina)  # un autre client, même IP : jamais bloqué


def test_review_registration_metadata_paths_and_purge(setup):
    app, _, _ = setup
    confidential = TestClient(app, base_url=ORIGIN).post('/oauth/register', json={
        'redirect_uris': [CALLBACK], 'token_endpoint_auth_method': 'client_secret_post'})
    assert confidential.status_code == 201 and confidential.json()['token_endpoint_auth_method'] == 'none'
    for uri in ('https://claude.ai/other', 'https://claude.ai/api/mcp/auth_callback?x=1',
                'https://claude.ai:8443/api/mcp/auth_callback'):
        assert register_client(app, (uri,)).json()['error'] == 'invalid_redirect_uri', uri
    from rpg_hub.identity.claude import ClaudeClient
    with Session(app.state.accounts.engine) as session:
        for client in session.exec(select(ClaudeClient)):
            client.created_at = now()-timedelta(hours=25)
            session.add(client)
        session.commit()
    register_client(app)
    with Session(app.state.accounts.engine) as session:
        assert len(session.exec(select(ClaudeClient)).all()) == 1  # les clients jamais utilisés ont été purgés


def test_review_consent_accepts_browser_null_origin_and_code_replay_revokes(setup):
    app, users, secrets = setup
    gina = browser(app, 'gina')
    enable(gina)
    client_id = register_client(app).json()['client_id']
    params = {'response_type': 'code', 'client_id': client_id, 'redirect_uri': CALLBACK, 'code_challenge': CHALLENGE,
              'code_challenge_method': 'S256', 'state': 's'}
    page = gina.get('/oauth/claude/authorize', params=params)
    assert page.headers['referrer-policy'] == 'same-origin'
    null = TestClient(app, base_url=ORIGIN, headers={'Origin': 'null'}, cookies=gina.cookies)
    redirect = null.post('/oauth/claude/authorize/confirm', follow_redirects=False,
                         data=dict(params, csrf_token=gina.headers['X-CSRF-Token'], decision='allow'))
    assert redirect.status_code == 303 and 'code=' in redirect.headers['location']
    assert null.post('/oauth/claude/authorize/confirm', data=dict(params, decision='allow')).status_code == 403  # sans CSRF
    code = parse_qs(urlsplit(redirect.headers['location']).query)['code'][0]
    form = dict(grant_type='authorization_code', code=code, redirect_uri=CALLBACK, client_id=client_id, code_verifier=VERIFIER)
    first = token_request(app, **form).json()
    assert gateway(app, secrets)(first['access_token'])[1]['active'] is True
    assert token_request(app, **form).json() == {'error': 'invalid_grant'}
    assert gateway(app, secrets)(first['access_token'])[1] == {'active': False}
    denied = consent(gina, client_id, decision='deny')
    assert 'iss=https%3A%2F%2Fhub.test' in denied.headers['location']


def test_review_registration_flood_never_blocks_real_connections(setup, monkeypatch):
    """Revue : au plafond, le plus ancien client inutilisé laisse sa place ; un client qui sert n'est jamais supprimé."""
    from rpg_hub.identity import claude
    monkeypatch.setattr(claude, 'MAX_CLIENTS', 3)
    app, _, _ = setup
    gina = browser(app, 'gina')
    enable(gina)
    connect(app, gina)
    for _ in range(10):
        assert register_client(app).status_code == 201
    with Session(app.state.accounts.engine) as session:
        clients = session.exec(select(claude.ClaudeClient)).all()
        used = {g.client_id for g in session.exec(select(ClaudeGrant))}
    assert len(clients) == 3 and used <= {c.client_id for c in clients}
    connect(app, gina)  # une vraie connexion passe malgré la rafale


def test_review_resource_tolerates_trailing_slash_and_host_case(setup):
    app, _, _ = setup
    access = app.state.claude
    resource = app.state.settings.claude_resource
    for same in (resource, resource+'/', resource.replace('gm-agents', 'GM-Agents'), None, ''):
        access.check_resource(same)
    for other in (resource+'/x', resource+'?a=1', resource.replace('https', 'http'), ['x']):
        with pytest.raises(Exception):
            access.check_resource(other)
