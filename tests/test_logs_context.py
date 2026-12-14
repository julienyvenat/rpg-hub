"""Page santé, lot 0 : contexte d'action dans chaque ligne, filtre de secrets, X-Request-ID propagé (SA-7)."""
import asyncio
import io
import json
import logging
from uuid import uuid4

from fastapi.testclient import TestClient
import httpx
import httpx2
import pytest

from rpg_hub.api.app import create_app
from rpg_hub.config import Settings
from rpg_hub.core.accounts import now
from rpg_hub.core.observability import CONTEXT, NO_REQUEST_ID, JsonFormatter, begin, bind, propagate_request_id, redact
from rpg_hub.mcp.server import create_mcp

ORIGIN = 'https://hub.test'
PASSWORD = 'A-private-long-password'
RID = '5f0c3a52-6a43-4c4e-9a43-3c1e1f6b2d10'
SENTINELS = {
    'jwt': 'eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJTRU5USU5FTCJ9.c2lnbmF0dXJlU0VOVElORUw',
    'anthropic': 'sk-ant-api03-SENTINELKEY0123456789',
    'openrouter': 'sk-or-v1-SENTINELKEY0123456789',
    'google': 'AIzaSENTINELKEY0123456789abcdef',
    'password': 'SENTINEL-PASSWORD-42',
    'signature': 'SENTINELSIGNATURE42',
    'pem': 'MIIEvSENTINELPEMBODY',
}
# Contenus privés du hub : limite d'un joueur (sécurité émotionnelle) et secret du MJ (mémoire, journal « gm »).
PRIVATE = {'limit': 'SENTINEL-LIMITE-ARAIGNEES', 'gm_secret': 'SENTINEL-SECRET-DU-MJ'}


def line(**fields):
    record = logging.LogRecord('rpg.hub', logging.INFO, 'x', 1, 'x', (), None)
    record.__dict__.update(event='http_request', **fields)
    return JsonFormatter().format(record)


def test_redact_masks_known_secret_shapes_and_keeps_ordinary_fields():
    text = (f"Bearer {SENTINELS['jwt']} key={SENTINELS['anthropic']} {SENTINELS['openrouter']} {SENTINELS['google']} "
            f"password={SENTINELS['password']} https://bob:{SENTINELS['password']}@hub/x?a=1&sig={SENTINELS['signature']} "
            f"-----BEGIN PRIVATE KEY-----\n{SENTINELS['pem']}\n-----END PRIVATE KEY----- "
            f'{{"token": "{SENTINELS["password"]}"}}')
    masked = redact(text)
    assert not [name for name, value in SENTINELS.items() if value in masked], masked
    assert 'password=[redacted]' in masked and '&sig=[redacted]' in masked and '://[redacted]@hub' in masked
    ordinary = json.dumps({'event': 'service_client_registered', 'client': 'gm-agents', 'via': 'admin_cli',
                           'client_created': True, 'secret_rotated': False, 'all_campaigns': False,
                           'global_membership': False, 'campaign_count': 3, 'route': '/api/v1/sessions/{ident}/journal'})
    assert redact(ordinary) == ordinary


def test_every_line_carries_action_context_and_is_filtered():
    token = begin(RID)
    try:
        bind(user_id='user/julien', session_id='session/abc', ignored='x')
        own = json.loads(line(status=200, secret_rotated=True))
        library = logging.LogRecord('httpx', logging.WARNING, 'x', 1, 'raw', (), None)
        lib = json.loads(JsonFormatter().format(library))
        leaked = json.loads(line(client='Bearer ' + SENTINELS['jwt']))
    finally:
        CONTEXT.reset(token)
    assert own['request_id'] == lib['request_id'] == RID and own['secret_rotated'] is True
    assert own['user_id'] == 'user/julien' and own['session_id'] == 'session/abc' and 'ignored' not in own
    assert lib['event'] == 'library_event' and lib['session_id'] == 'session/abc' and 'raw' not in json.dumps(lib)
    assert SENTINELS['jwt'] not in json.dumps(leaked)
    assert not {'request_id', 'user_id', 'session_id'} & set(json.loads(line(status=200)))


@pytest.mark.parametrize('httpx', [httpx, httpx2], ids=['httpx', 'httpx2'])
def test_outgoing_httpx_calls_carry_the_action_request_id(httpx):
    propagate_request_id()
    propagate_request_id()  # idempotent
    seen = []
    transport = httpx.MockTransport(lambda request: seen.append(request.headers.get('x-request-id')) or httpx.Response(204))

    async def async_call():
        async with httpx.AsyncClient(transport=transport) as client:
            await client.get('http://codex.invalid/x')

    token = begin(RID)
    try:
        httpx.Client(transport=transport).get('http://table.invalid/x')
        asyncio.run(async_call())
        httpx.Client(transport=transport).get('http://table.invalid/x', headers={'X-Request-ID': 'explicit'})
        httpx.Client(transport=transport).get('https://provider.invalid/x', extensions={NO_REQUEST_ID: True})
    finally:
        CONTEXT.reset(token)
    httpx.Client(transport=transport).get('http://table.invalid/x')
    assert seen == [RID, RID, 'explicit', None, None]


@pytest.fixture
def hub(tmp_path):
    app = create_app(Settings(tmp_path, 'sqlite:///' + str(tmp_path / 'hub.sqlite'), origin=ORIGIN))
    admin = app.state.accounts.bootstrap('admin', PASSWORD)
    app.state.issuer.rotate()
    yield app, admin
    app.state.accounts.close()


@pytest.fixture
def captured():
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    level = root.level
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    yield stream
    root.removeHandler(handler)
    root.setLevel(level)


def events(stream):
    return [json.loads(row) for row in stream.getvalue().splitlines() if row.startswith('{')]


def login(client, username, password=PASSWORD, rid=None):
    response = client.post('/api/v1/auth/login', headers={'Origin': ORIGIN, **({'X-Request-ID': rid} if rid else {})},
                           json={'username': username, 'password': password})
    assert response.status_code == 200, response.text
    return {'Origin': ORIGIN, 'X-CSRF-Token': response.json()['csrf_token']}


def test_requests_with_secrets_limits_and_gm_secrets_leave_no_sentinel(hub, captured):
    app, admin = hub
    actor = {'sub': admin.id, 'token_use': 'user', 'scope': ['hub:read', 'hub:write', 'hub:state'], 'campaigns': {}}
    campaign = app.state.campaigns.create(actor, {'fr': 'Notre campagne'}, 'codex:universe/test', 'dnd5e-srd-5.2.1', 'human')
    game = app.state.sessions.plan(actor, campaign.id, {'fr': 'Séance'}, now())
    with TestClient(app, base_url=ORIGIN) as client:
        headers = login(client, 'admin')
        invitation = client.post('/api/v1/admin/account-invitations', headers=headers).json()['token']
        client.cookies.clear()
        registered = client.post('/api/v1/auth/register', headers={'Origin': ORIGIN},
                                 json={'username': 'alice', 'password': SENTINELS['password'], 'invitation': invitation})
        assert registered.status_code == 201, registered.text
        assert client.post('/api/v1/auth/login', headers={'Origin': ORIGIN},
                           json={'username': 'alice', 'password': 'wrong-' + SENTINELS['password']}).status_code == 401
        login(client, 'alice', SENTINELS['password'])
        client.cookies.clear()
        refused = client.get('/api/v1/campaigns/' + campaign.id.split('/')[1],
                             headers={'Authorization': 'Bearer ' + SENTINELS['jwt'], 'X-Request-ID': str(uuid4())})
        assert refused.status_code == 401
        headers = login(client, 'admin')
        ident = game.id.split('/')[1]
        # Une limite de joueur et une clé d'API glissées dans le journal, un secret du MJ dans la mémoire de campagne.
        limit = client.post('/api/v1/sessions/' + ident + '/journal', headers={**headers, 'X-Request-ID': RID}, json={
            'event_id': str(uuid4()), 'type': 'message', 'visibility': 'gm',
            'text': 'Limite : ' + PRIVATE['limit'] + ' api_key=' + SENTINELS['anthropic'], 'data': {'limit': PRIVATE['limit']}})
        assert limit.status_code == 201, limit.text
        secret = client.post('/api/v1/campaigns/' + campaign.id.split('/')[1] + '/memory', headers=headers, json={
            'kind': 'fact', 'title': PRIVATE['gm_secret'], 'text': SENTINELS['openrouter'], 'session_id': ident})
        assert secret.status_code == 201, secret.text
    logs = captured.getvalue()
    assert not [name for name, value in {**SENTINELS, **PRIVATE, 'invitation': invitation}.items() if value in logs], logs
    request = next(e for e in events(captured) if e['event'] == 'http_request' and e['request_id'] == RID)
    assert request['user_id'] == admin.id and request['session_id'] == game.id and request['status'] == 201


def test_bearer_identity_binds_user_and_mcp_stdio_opens_its_own_context(hub, captured, tmp_path, monkeypatch):
    app, admin = hub
    actor = {'sub': admin.id, 'token_use': 'user', 'scope': ['hub:read', 'hub:write', 'hub:state'], 'campaigns': {}}
    campaign = app.state.campaigns.create(actor, {'fr': 'Notre campagne'}, 'codex:universe/test', 'dnd5e-srd-5.2.1', 'human')
    game = app.state.sessions.plan(actor, campaign.id, {'fr': 'Séance'}, now())
    _, cookie = app.state.accounts.login('admin', PASSWORD, 'test')
    access = app.state.issuer.user_token(cookie, 'rpg-hub')['access_token']
    with TestClient(app, base_url=ORIGIN) as client:
        response = client.get('/api/v1/sessions/' + game.id.split('/')[1] + '/context',
                              headers={'Authorization': 'Bearer ' + access, 'X-Request-ID': RID})
        assert response.status_code == 200, response.text
    request = next(e for e in events(captured) if e['event'] == 'http_request' and e['request_id'] == RID)
    assert request['user_id'] == admin.id and request['session_id'] == game.id
    path = tmp_path / 'access.token'
    path.write_text(access)
    path.chmod(0o600)
    monkeypatch.setenv('RPG_TOKEN_FILE', str(path))
    server = create_mcp(app, transport='stdio')
    for _ in range(2):
        assert not asyncio.run(server.call_tool('get_session_context', {'ident': game.id.split('/')[1]})).is_error
    tools = [e for e in events(captured) if e['event'] == 'mcp_tool']
    assert len(tools) == 2 and len({e['request_id'] for e in tools}) == 2
    assert all(e['user_id'] == admin.id and e['session_id'] == game.id for e in tools)
    assert access not in captured.getvalue() and CONTEXT.get() is None


def test_outgoing_calls_carry_the_incoming_request_id(hub, captured):
    app, admin = hub
    seen = []

    def upstream(request):
        seen.append((request.url.host, request.headers.get('x-request-id')))
        return httpx.Response(200, json={'items': [], 'total': 0})
    app.state.dependencies.transport = app.state.platform.transport = httpx.MockTransport(upstream)
    with TestClient(app, base_url=ORIGIN) as client:
        login(client, 'admin')
        assert client.get('/api/v1/ui/universes', headers={'X-Request-ID': RID}).status_code == 200
        assert client.get('/api/v1/games/universes', headers={'X-Request-ID': RID}).status_code == 200
    assert [rid for _, rid in seen] == [RID, RID] and {host for host, _ in seen} == {'codex.jdr.yvenat.eu'}
    assert all(e['user_id'] == admin.id for e in events(captured) if e['event'] == 'http_request' and e['request_id'] == RID)
