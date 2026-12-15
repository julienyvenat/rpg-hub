"""Page santé, lots 2 et 3 : page admin (SA-4 à SA-12), voyant des membres et message manuel (SA-1 à SA-3).

Le collecteur rpg-sante est simulé par un transport httpx : mêmes routes et mêmes formes que `rpg-platform/sante`."""
from datetime import datetime, timedelta, timezone
import time

from fastapi.testclient import TestClient
import httpx
import pytest
from sqlmodel import Session, select

from rpg_hub.api.app import create_app
from rpg_hub.config import Settings
from rpg_hub.core.accounts import User

PASSWORD = 'A-long-private-password'
ORIGIN = 'https://hub.test'
API_TOKEN = 'jeton-api-sante-0123456789'
ADMIN_ROUTES = ('/api/v1/admin/health/overview', '/api/v1/admin/health/logs')


def iso(moment):
    return moment.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z')


class Collector:
    """Faux collecteur : répond comme rpg-sante, ou tombe, ou traîne."""

    def __init__(self):
        self.level = 'green'
        self.message = {'fr': 'Tout fonctionne normalement.', 'en': 'Everything is working normally.'}
        self.computed_at = None
        self.down = False
        self.hang = False
        self.ci = None
        self.calls = []
        self.logs = [{'timestamp': '2026-12-06T10:00:00.000Z', 'level': 'ERROR', 'service': 'rpg-table',
                      'event': 'ws_failed', 'request_id': 'b7c1a7e2-5f43-4a43-9a62-4e3a1f0b7c11',
                      'session_id': 'session/6f1c', 'user_id': 'user/1'}]

    def __call__(self, request):
        self.calls.append(request)
        if self.hang:
            raise httpx.ReadTimeout('collecteur muet', request=request)
        if self.down:
            raise httpx.ConnectError('collecteur arrêté')
        if request.headers.get('Authorization') != 'Bearer ' + API_TOKEN:
            return httpx.Response(401, json={'error': {'code': 'unauthorized', 'message': 'x', 'details': []}})
        computed = self.computed_at or iso(datetime.now(timezone.utc))
        path = request.url.path
        if path == '/api/v1/status':
            return httpx.Response(200, json={'level': self.level, 'message': self.message, 'computed_at': computed,
                                             'services': {'rpg-table': {'level': self.level, 'reason': 'normal'}},
                                             'last_collection_at': computed})
        if path == '/api/v1/services':
            measure = {'ts': computed, 'service': 'rpg-table', 'ok': True, 'latency_ms': 12, 'status': 'ok',
                       'version': '3f2c1ab', 'started_at': '2026-12-06T08:00:00.000Z',
                       'dependencies': {'database': {'status': 'ok', 'latency_ms': 1}},
                       'metrics': {'connections': {'active_sessions': 1, 'connections': 3, 'latency_ms_p50': 40,
                                                   'sessions': [{'session_id': 'session/6f1c', 'connections': 3}]}}}
            return httpx.Response(200, json={'items': [{'service': 'rpg-table', 'level': self.level, 'reason': 'normal',
                                                        'last_measure': measure}], 'computed_at': computed})
        if path == '/api/v1/backup':
            return httpx.Response(200, json={'backup': {'at': computed, 'ok': True, 'size_bytes': 1024}})
        if path == '/api/v1/ci' and self.ci is not None:
            return httpx.Response(200, json={'items': self.ci})
        if path == '/api/v1/logs':
            return httpx.Response(200, json={'items': self.logs})
        return httpx.Response(404, json={'error': {'code': 'not_found', 'message': 'x', 'details': []}})


@pytest.fixture
def collector():
    return Collector()


@pytest.fixture
def hub(tmp_path, monkeypatch, collector):
    monkeypatch.setenv('HUB_SANTE_URL', 'http://rpg-sante:8000')
    monkeypatch.setenv('HUB_SANTE_API_TOKEN', API_TOKEN)
    app = create_app(Settings(tmp_path, 'sqlite:///' + str(tmp_path / 'hub.sqlite'), origin=ORIGIN),
                     sante_transport=httpx.MockTransport(collector))
    app.state.accounts.bootstrap('admin', PASSWORD)
    app.state.accounts.create_user('alice', PASSWORD)
    app.state.issuer.rotate()
    with TestClient(app, base_url=ORIGIN) as client:
        yield app, client
    app.state.accounts.close()


def login(client, name):
    response = client.post('/api/v1/auth/login', headers={'Origin': ORIGIN}, json={'username': name, 'password': PASSWORD})
    assert response.status_code == 200, response.text
    return {'Origin': ORIGIN, 'X-CSRF-Token': response.json()['csrf_token']}


def notice(client, headers, text='Maintenance ce soir de 21 h à 22 h.', minutes=60):
    ends = datetime.now(timezone.utc) + timedelta(minutes=minutes)
    return client.put('/api/v1/admin/health/notice', headers=headers, json={'text': text, 'ends_at': ends.isoformat()})


def test_admin_page_is_refused_to_every_non_admin_account(hub, collector):
    app, client = hub
    # Sans compte : 401 ; membre ordinaire : 403 ; jeton délégué de l'admin lui-même : 403 (cookie de session seulement).
    for route in ADMIN_ROUTES:
        assert client.get(route).status_code == 401
    headers = login(client, 'alice')
    for route in ADMIN_ROUTES:
        response = client.get(route)
        assert response.status_code == 403 and response.json()['error']['code'] == 'forbidden'
    assert notice(client, headers).status_code == 403
    assert client.delete('/api/v1/admin/health/notice', headers=headers).status_code == 403
    _, cookie = app.state.accounts.login('admin', PASSWORD, 'test')
    bearer = {'Authorization': 'Bearer ' + app.state.issuer.user_token(cookie, 'rpg-hub')['access_token']}
    for route in ADMIN_ROUTES:
        assert client.get(route, headers=bearer).status_code == 403
    assert collector.calls == []
    # Aucun outil MCP ne donne accès à la santé.
    assert not [name for name in app.state.mcp._tool_manager._tools if 'health' in name or 'sante' in name]


def test_admin_overview_gathers_services_backup_notice_and_answers_fast(hub, collector):
    _, client = hub
    headers = login(client, 'admin')
    assert notice(client, headers).status_code == 200
    started = time.monotonic()
    response = client.get('/api/v1/admin/health/overview')
    assert time.monotonic() - started < 2
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['collector'] == 'ok'
    assert body['status']['level'] == 'green'
    service = body['services'][0]
    assert service['service'] == 'rpg-table' and service['last_measure']['version'] == '3f2c1ab'
    assert service['last_measure']['metrics']['connections']['connections'] == 3
    assert body['backup'] == {'at': body['backup']['at'], 'ok': True, 'size_bytes': 1024}
    assert body['notice']['text'] == 'Maintenance ce soir de 21 h à 22 h.'
    assert {call.headers['Authorization'] for call in collector.calls} == {'Bearer ' + API_TOKEN}


CI = [{'repo': 'rpg-table', 'level': 'red', 'sha': 'c' * 40, 'checked_at': '2026-12-15T09:00:00.000Z',
       'url': 'https://github.com/julienyvenat/rpg-table/commit/' + 'c' * 40 + '/checks', 'running': [], 'error': None,
       'failed': [{'name': 'pytest (1)', 'url': 'https://github.com/julienyvenat/rpg-table/actions/runs/9/job/7',
                   'message': 'tests/test_x.py:3 : FAILED tests/test_x.py::test_y'}]}]


def test_admin_overview_shows_the_ci_of_each_repository(hub, collector):
    # CDC Intégration continue, CI-8 ; page santé, SA-10c : relayé tel quel depuis le collecteur.
    _, client = hub
    login(client, 'admin')
    collector.ci = CI
    body = client.get('/api/v1/admin/health/overview').json()
    assert body['collector'] == 'ok' and body['ci'] == CI


def test_admin_overview_without_ci_from_an_older_collector_shows_the_rest(hub, collector):
    _, client = hub
    login(client, 'admin')
    collector.ci = None  # collecteur d'avant le lot 4 : /api/v1/ci répond 404
    body = client.get('/api/v1/admin/health/overview').json()
    assert body['collector'] == 'ok' and body['ci'] is None and body['services'] and body['backup']


def test_admin_overview_stays_under_two_seconds_when_the_collector_hangs(hub, collector):
    _, client = hub
    login(client, 'admin')
    collector.hang = True
    response = client.get('/api/v1/admin/health/overview')
    assert response.status_code == 200
    assert response.json()['collector'] == 'unavailable' and response.json()['status']['level'] == 'unknown'
    # Un seul appel, borné à 1,5 s : la page s'affiche en moins de 2 s même collecteur muet.
    assert len(collector.calls) == 1
    assert all(0 < value <= 1.5 for value in collector.calls[0].extensions['timeout'].values())


def test_logs_are_filtered_by_service_session_player_period_level_and_request(hub, collector):
    app, client = hub
    login(client, 'admin')
    with Session(app.state.accounts.engine) as db:
        alice = db.exec(select(User).where(User.username == 'alice')).one()
    params = {'service': 'rpg-table', 'level': 'warning', 'session_id': 'session/6f1c', 'user': 'alice',
              'request_id': 'b7c1a7e2-5f43-4a43-9a62-4e3a1f0b7c11', 'since': '2026-12-06T09:00:00Z',
              'until': '2026-12-06T11:00:00Z', 'limit': '50'}
    response = client.get('/api/v1/admin/health/logs', params=params)
    assert response.status_code == 200, response.text
    assert response.json()['items'][0]['event'] == 'ws_failed'
    sent = collector.calls[-1].url.params
    assert sent['service'] == 'rpg-table' and sent['level'] == 'WARNING' and sent['session_id'] == 'session/6f1c'
    assert sent['request_id'] == 'b7c1a7e2-5f43-4a43-9a62-4e3a1f0b7c11' and sent['limit'] == '50'
    assert sent['since'] == '2026-12-06T09:00:00Z' and sent['until'] == '2026-12-06T11:00:00Z'
    # Le joueur se choisit par son nom : le hub le traduit en identifiant de compte.
    assert sent['user_id'] == alice.id
    assert client.get('/api/v1/admin/health/logs', params={'level': 'loud'}).status_code == 422
    assert client.get('/api/v1/admin/health/logs', params={'user': 'personne'}).json() == {'items': []}
    collector.down = True
    response = client.get('/api/v1/admin/health/logs')
    assert response.status_code == 503 and response.json()['error']['details'] == [{'code': 'health_unavailable'}]


def test_member_light_follows_the_collector_and_never_shows_a_false_green(hub, collector):
    _, client = hub
    login(client, 'alice')
    body = client.get('/api/v1/health/status').json()
    assert body['level'] == 'green' and body['message']['en'] == 'Everything is working normally.'
    assert set(body) == {'level', 'message', 'notice', 'computed_at'}
    # Lenteur simulée côté collecteur : le voyant passe à l'orange (après expiration du cache de 10 s).
    collector.level = 'orange'
    collector.message = {'fr': 'La table de jeu est lente en ce moment.', 'en': 'The game table is slow right now.'}
    client.app.state.health.forget()
    body = client.get('/api/v1/health/status').json()
    assert body['level'] == 'orange' and body['message']['fr'] == 'La table de jeu est lente en ce moment.'
    # Collecte tombée ou relevé trop ancien : état inconnu, jamais le dernier vert connu.
    collector.computed_at = iso(datetime.now(timezone.utc) - timedelta(seconds=120))
    collector.level = 'green'
    client.app.state.health.forget()
    assert client.get('/api/v1/health/status').json()['level'] == 'unknown'
    collector.computed_at = None
    collector.down = True
    client.app.state.health.forget()
    body = client.get('/api/v1/health/status').json()
    assert body['level'] == 'unknown' and body['message']['fr'] == 'État de la plateforme inconnu pour le moment.'


def test_member_light_needs_an_account_and_accepts_the_table_service_token(hub):
    app, client = hub
    assert client.get('/api/v1/health/status').status_code == 401
    _, cookie = app.state.accounts.login('admin', PASSWORD, 'test')
    secret = app.state.issuer.register_service(app.state.accounts.authenticate(cookie)[0].id, cookie, 'table',
                                               {'rpg-hub': ['hub:read']}, {}, False)
    token = app.state.issuer.service_token('table', secret, 'rpg-hub', ['hub:read'])['access_token']
    response = client.get('/api/v1/health/status', headers={'Authorization': 'Bearer ' + token})
    assert response.status_code == 200 and response.json()['level'] == 'green'


def test_unconfigured_collector_means_unknown(tmp_path, monkeypatch):
    monkeypatch.delenv('HUB_SANTE_URL', raising=False)
    monkeypatch.delenv('HUB_SANTE_API_TOKEN', raising=False)
    app = create_app(Settings(tmp_path, 'sqlite:///' + str(tmp_path / 'hub.sqlite'), origin=ORIGIN))
    app.state.accounts.create_user('alice', PASSWORD)
    with TestClient(app, base_url=ORIGIN) as client:
        login(client, 'alice')
        assert client.get('/api/v1/health/status').json()['level'] == 'unknown'
    app.state.accounts.close()


def test_manual_notice_is_shown_to_members_until_its_end_date(hub, collector):
    app, client = hub
    headers = login(client, 'admin')
    assert notice(client, headers, text='').status_code == 422
    assert notice(client, headers, minutes=-5).status_code == 422
    assert notice(client, headers, text='x' * 501).status_code == 422
    response = notice(client, headers)
    assert response.status_code == 200 and response.json()['notice']['text'].startswith('Maintenance')
    login(client, 'alice')
    shown = client.get('/api/v1/health/status').json()['notice']
    assert shown['text'] == 'Maintenance ce soir de 21 h à 22 h.' and shown['ends_at'].endswith('Z')
    assert set(shown) == {'text', 'ends_at'}
    # Le message reste affiché même si la collecte tombe.
    collector.down = True
    client.app.state.health.forget()
    assert client.get('/api/v1/health/status').json()['notice']['text'].startswith('Maintenance')
    # Passé sa date de fin, il disparaît sans action de l'admin.
    app.state.health.clock = lambda: datetime.now(timezone.utc) + timedelta(hours=2)
    assert client.get('/api/v1/health/status').json()['notice'] is None
    app.state.health.clock = lambda: datetime.now(timezone.utc)
    headers = login(client, 'admin')
    assert client.delete('/api/v1/admin/health/notice', headers=headers).status_code == 200
    assert client.get('/api/v1/health/status').json()['notice'] is None
    # Mutation sans jeton CSRF refusée.
    assert client.put('/api/v1/admin/health/notice', headers={'Origin': ORIGIN},
                      json={'text': 'x', 'ends_at': iso(datetime.now(timezone.utc) + timedelta(hours=1))}).status_code == 403


def test_admin_overview_stays_under_two_seconds_with_a_really_slow_collector(tmp_path, monkeypatch):
    # Vrai socket : le délai d'attente de httpx joue vraiment (MockTransport l'ignore).
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading

    class Slow(BaseHTTPRequestHandler):
        def do_GET(self):
            time.sleep(3)
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_):
            pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), Slow)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv('HUB_SANTE_URL', f'http://127.0.0.1:{server.server_address[1]}')
    monkeypatch.setenv('HUB_SANTE_API_TOKEN', API_TOKEN)
    app = create_app(Settings(tmp_path, 'sqlite:///' + str(tmp_path / 'hub.sqlite'), origin=ORIGIN))
    app.state.accounts.bootstrap('admin', PASSWORD)
    try:
        with TestClient(app, base_url=ORIGIN) as client:
            login(client, 'admin')
            started = time.monotonic()
            response = client.get('/api/v1/admin/health/overview')
            assert time.monotonic() - started < 2
            assert response.status_code == 200 and response.json()['collector'] == 'unavailable'
    finally:
        server.shutdown()
        app.state.accounts.close()


def test_the_table_service_token_never_opens_the_admin_page(hub, collector):
    app, client = hub
    _, cookie = app.state.accounts.login('admin', PASSWORD, 'test')
    secret = app.state.issuer.register_service(app.state.accounts.authenticate(cookie)[0].id, cookie, 'table',
                                               {'rpg-hub': ['hub:read']}, {}, False)
    token = app.state.issuer.service_token('table', secret, 'rpg-hub', ['hub:read'])['access_token']
    headers = {'Authorization': 'Bearer ' + token, 'Origin': ORIGIN}
    for route in ADMIN_ROUTES:
        assert client.get(route, headers=headers).status_code == 403
    assert client.put('/api/v1/admin/health/notice', headers=headers,
                      json={'text': 'x', 'ends_at': iso(datetime.now(timezone.utc) + timedelta(hours=1))}).status_code == 401
    assert client.delete('/api/v1/admin/health/notice', headers=headers).status_code == 401  # pas de session navigateur
    assert collector.calls == []
