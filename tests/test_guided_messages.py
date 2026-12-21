"""Messages d'erreur guidés, lots 3 et 4 (côté hub) : remplaçant de l'hôte (ME-15, ME-16) et « Signaler un problème »
relié à la page santé (ME-8 à ME-10). La table et le collecteur sont simulés ; la bascule des boutons vit dans rpg-table."""
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
import httpx
import pytest

from rpg_hub.api.app import create_app
from rpg_hub.config import Settings
from rpg_hub.core.accounts import User
from sqlmodel import Session, select

from test_games import Dependencies, FakePlatform, launch, login, ORIGIN, PASSWORD

API_TOKEN = 'jeton-api-sante-0123456789'


class Collector:
    """Faux collecteur rpg-sante : rend une ligne par requête, filtrée comme le vrai."""

    def __init__(self):
        self.calls = []

    def __call__(self, request):
        self.calls.append(dict(request.url.params))
        if request.url.path == '/api/v1/logs':
            return httpx.Response(200, json={'items': [{'timestamp': '2026-12-12T10:00:00.000Z', 'level': 'ERROR',
                                                        'service': 'rpg-table', 'event': 'turn_failed',
                                                        **dict(request.url.params)}]})
        return httpx.Response(404, json={'error': {'code': 'not_found', 'message': 'x', 'details': []}})


@pytest.fixture
def hub(tmp_path, monkeypatch):
    monkeypatch.setenv('HUB_SANTE_URL', 'http://rpg-sante:8000')
    monkeypatch.setenv('HUB_SANTE_API_TOKEN', API_TOKEN)
    collector = Collector()
    app = create_app(Settings(tmp_path, 'sqlite:///' + str(tmp_path / 'hub.sqlite'), origin=ORIGIN),
                     dependencies=Dependencies(), platform=FakePlatform(), sante_transport=httpx.MockTransport(collector))
    accounts = app.state.accounts
    host = accounts.bootstrap('hote', PASSWORD)  # l'hôte est aussi l'admin de la plateforme
    for name in ('alice', 'bob', 'intrus'):
        accounts.register(name, PASSWORD, accounts.invite(host.id))
    app.state.issuer.rotate()
    yield app, collector
    accounts.close()


def user_id(app, name):
    with Session(app.state.accounts.engine) as db:
        return db.exec(select(User).where(User.username == name)).one().id


def game_with_players(app):
    """L'hôte lance une partie IA ; alice et bob la rejoignent par le lien du salon."""
    host = TestClient(app, base_url=ORIGIN)
    hh = login(host, 'hote')
    game = launch(host, hh)
    token = game['join_url'].rsplit('/', 1)[1]
    players = {}
    for name in ('alice', 'bob'):
        client = TestClient(app, base_url=ORIGIN)
        headers = login(client, name)
        assert client.post('/api/v1/join', json={'token': token}, headers=headers).status_code == 200
        players[name] = (client, headers)
    return host, hh, game, players


def service_token(app, service, scopes, game=None):
    """Jeton machine ; avec `game`, le service a l'autorité sur sa campagne (comme après `grant_services`)."""
    _, cookie = app.state.accounts.login('hote', PASSWORD, 'test')
    admin = app.state.accounts.authenticate(cookie)[0].id
    campaigns = {game['campaign_id']: 'gm'} if game else {}
    secret = app.state.issuer.register_service(admin, cookie, service, {'rpg-hub': scopes}, campaigns, False)
    return {'Authorization': 'Bearer ' + app.state.issuer.service_token(service, secret, 'rpg-hub', scopes)['access_token']}


# ---- lot 3 : remplaçant de l'hôte ----

def test_host_designates_a_stand_in_in_advance_and_the_table_reads_it(hub):
    app, _ = hub
    host, hh, game, players = game_with_players(app)
    ident = game['session_id'].removeprefix('session/')
    alice, bob = user_id(app, 'alice'), user_id(app, 'bob')
    assert game['substitute_id'] is None
    response = host.put(f'/api/v1/games/{ident}/substitute', json={'user_id': alice}, headers=hh)
    assert response.status_code == 200 and response.json()['substitute_id'] == alice
    assert host.get(f'/api/v1/games/{ident}').json()['substitute_id'] == alice
    # La table lit la désignation dans le contexte de séance (jeton de service hub:read).
    table = service_token(app, 'table', ['hub:read', 'hub:membership', 'hub:append'], game)
    context = host.get(f'/api/v1/sessions/{ident}/context', headers=table).json()
    assert context['host'] == {'user_id': user_id(app, 'hote'), 'substitute_id': alice}
    # Changer d'avis, puis retirer la désignation (le premier joueur arrivé prendra le relais).
    assert host.put(f'/api/v1/games/{ident}/substitute', json={'user_id': bob}, headers=hh).json()['substitute_id'] == bob
    assert host.put(f'/api/v1/games/{ident}/substitute', json={'user_id': None}, headers=hh).json()['substitute_id'] is None
    assert host.get(f'/api/v1/sessions/{ident}/context', headers=table).json()['host']['substitute_id'] is None


def test_only_the_host_designates_and_only_a_player_of_the_game(hub):
    app, _ = hub
    host, hh, game, players = game_with_players(app)
    ident = game['session_id'].removeprefix('session/')
    route = f'/api/v1/games/{ident}/substitute'
    for name in ('intrus', 'hote'):  # pas membre de la partie, ou l'hôte lui-même
        response = host.put(route, json={'user_id': user_id(app, name)}, headers=hh)
        assert response.status_code == 422 and response.json()['error']['details'][0]['code'] == 'invalid_substitute'
    client, headers = players['alice']
    assert client.put(route, json={'user_id': user_id(app, 'bob')}, headers=headers).status_code == 404
    assert host.put(route, json={'user_id': user_id(app, 'bob')}).status_code == 403  # sans jeton CSRF


# ---- lot 4 : « Signaler un problème » ----

def report(client, headers, **body):
    return client.post('/api/v1/reports', json={'screen': 'hub'} | body, headers=headers)


def test_a_report_reaches_the_admin_page_with_the_logs_of_the_moment(hub):
    app, collector = hub
    host, hh, game, players = game_with_players(app)
    client, headers = players['alice']
    rid = '9b2f3c1e-1111-4a43-9a62-4e3a1f0b7c11'
    sent = report(client, headers, text='La carte ne s’affiche plus.', session_id=game['session_id'], request_id=rid,
                  screen='player')
    assert sent.status_code == 201 and set(sent.json()) == {'id', 'at', 'number'}
    assert report(client, headers).status_code == 201  # phrase facultative, sans partie
    body = host.get('/api/v1/admin/health/reports').json()
    items = [item for group in body['groups'] for item in group['items']]
    first = next(item for item in items if item['request_id'] == rid)
    assert first['username'] == 'alice' and first['session_id'] == game['session_id'] and first['screen'] == 'player'
    assert first['text'] == 'La carte ne s’affiche plus.' and first['at'].endswith('Z')
    # Le signalement ouvre les journaux de sa requête ; sans requête connue, ceux de la partie (ou du joueur) ± 2 min.
    assert first['logs'] == {'request_id': rid}
    lines = host.get('/api/v1/admin/health/logs', params=first['logs']).json()['items']
    assert lines and lines[0]['request_id'] == rid and collector.calls[-1]['request_id'] == rid
    other = next(item for item in items if item['request_id'] is None)
    at = datetime.fromisoformat(other['at'].replace('Z', '+00:00'))
    assert other['logs']['user'] == 'alice' and other['text'] == ''
    assert datetime.fromisoformat(other['logs']['since'].replace('Z', '+00:00')) == at - timedelta(minutes=2)
    assert datetime.fromisoformat(other['logs']['until'].replace('Z', '+00:00')) == at + timedelta(minutes=2)
    assert host.get('/api/v1/admin/health/logs', params=other['logs']).status_code == 200


def test_only_the_admin_reads_reports_and_no_secret_is_kept(hub):
    app, _ = hub
    host, hh, game, players = game_with_players(app)
    client, headers = players['alice']
    assert report(client, headers, text='ma clé sk-ant-api03-abcdefghijklmnop ne marche pas, password=hunter2').status_code == 201
    # Un joueur ne lit pas les signalements, même les siens ; un jeton (même celui de l'admin) non plus.
    assert client.get('/api/v1/admin/health/reports').status_code == 403
    assert TestClient(app, base_url=ORIGIN).get('/api/v1/admin/health/reports').status_code == 401
    assert host.get('/api/v1/admin/health/reports', headers=service_token(app, 'table', ['hub:read'])).status_code == 403
    text = host.get('/api/v1/admin/health/reports').json()['groups'][0]['items'][0]['text']
    assert 'sk-ant' not in text and 'hunter2' not in text and '[redacted]' in text
    # Aucun outil MCP ne lit les signalements.
    assert not [name for name in app.state.mcp._tool_manager._tools if 'report' in name]


def test_report_inputs_are_checked(hub):
    app, _ = hub
    host, hh, game, players = game_with_players(app)
    client, headers = players['alice']
    assert report(client, headers, text='x' * 1001).status_code == 422
    assert report(client, headers, screen='cuisine').status_code == 422
    assert report(client, headers, request_id='pas un identifiant ; DROP').status_code == 422
    assert report(client, headers, user_id=user_id(app, 'bob')).status_code == 422  # un compte signale pour lui-même
    assert report(client, {}).status_code == 403  # sans jeton CSRF
    assert TestClient(app, base_url=ORIGIN).post('/api/v1/reports', json={'screen': 'hub'}).status_code == 401
    # Une partie dont on n'est pas membre n'existe pas pour ce compte.
    intruder = TestClient(app, base_url=ORIGIN)
    response = report(intruder, login(intruder, 'intrus'), session_id=game['session_id'])
    assert response.status_code == 404


def test_the_table_forwards_a_report_for_its_player(hub):
    app, _ = hub
    host, hh, game, players = game_with_players(app)
    table = service_token(app, 'table', ['hub:read', 'hub:membership', 'hub:append'], game)
    alice = user_id(app, 'alice')
    body = {'screen': 'player', 'session_id': game['session_id'], 'user_id': alice, 'text': 'Le dé ne roule pas.'}
    assert host.post('/api/v1/reports', json=body, headers=table).status_code == 201
    item = host.get('/api/v1/admin/health/reports').json()['groups'][0]['items'][0]
    assert item['username'] == 'alice' and item['screen'] == 'player'
    # Le service doit nommer le joueur et la partie, et le joueur doit en être membre ; aucun autre service ne signale.
    assert host.post('/api/v1/reports', json=body | {'user_id': None}, headers=table).status_code == 422
    assert host.post('/api/v1/reports', json=body | {'session_id': None}, headers=table).status_code == 422
    body_intruder = body | {'user_id': user_id(app, 'intrus')}
    assert host.post('/api/v1/reports', json=body_intruder, headers=table).status_code == 404
    media = service_token(app, 'media', ['hub:append'], game)
    assert host.post('/api/v1/reports', json=body, headers=media).status_code == 403


def test_reports_in_mass_are_grouped_by_game_and_minute_and_capped_per_player(hub):
    app, _ = hub
    host, hh, game, players = game_with_players(app)
    for name in ('alice', 'bob'):
        client, headers = players[name]
        for _ in range(3):
            assert report(client, headers, session_id=game['session_id'], screen='player').status_code == 201
    client, headers = players['alice']
    # Au-delà de 5 par minute, le même joueur est freiné ; le bouton garde son message guidé côté écran.
    for _ in range(2):
        assert report(client, headers).status_code == 201
    response = report(client, headers)
    assert response.status_code == 429 and response.json()['error']['code'] == 'rate_limited'
    groups = host.get('/api/v1/admin/health/reports').json()['groups']
    in_game = [g for g in groups if g['session_id'] == game['session_id']]
    assert sum(g['count'] for g in in_game) == 6 and all(g['minute'].endswith(':00.000Z') for g in groups)
    assert all(g['count'] == len(g['items']) for g in groups)
