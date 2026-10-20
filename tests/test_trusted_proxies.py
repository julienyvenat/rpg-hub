"""Client-IP trust (HUB_TRUSTED_PROXIES) and failure-only /oauth/token throttling."""
import base64
import hashlib
import socket
import threading
import time

from fastapi.testclient import TestClient
import httpx
import pytest
import uvicorn
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route

from rpg_hub.api.app import create_app
from rpg_hub.config import Settings
from test_identity import ORIGIN, PASSWORD

REDIRECT = 'https://characters.test/auth/callback'
VERIFIER = 'x' * 64
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip('=')


def settings(tmp_path, proxies=()):
    return Settings(tmp_path, 'sqlite:///' + str(tmp_path / 'hub.sqlite'), origin=ORIGIN, trusted_proxies=proxies)


@pytest.fixture
def hub(tmp_path):
    app = create_app(settings(tmp_path))
    user = app.state.accounts.bootstrap('admin', PASSWORD)
    app.state.issuer.rotate()
    _, cookie = app.state.accounts.login('admin', PASSWORD, 'local')
    app.state.issuer.register_ui(user.id, cookie, 'characters', REDIRECT)
    yield app, cookie
    app.state.accounts.close()


class at:
    """Client seen as `ip` (no lifespan: several clients may share one app)."""
    def __init__(self, app, ip):
        self.client = TestClient(app, base_url=ORIGIN, client=(ip, 5000))

    def __enter__(self):
        return self.client

    def __exit__(self, *exc):
        self.client.close()


def exchange(client, code='c' * 43):
    return client.post('/oauth/token', json={'client_id': 'characters', 'redirect_uri': REDIRECT,
                                             'code': code, 'code_verifier': VERIFIER})


# --- configuration -------------------------------------------------------

def test_env_parsing_and_validation(monkeypatch, tmp_path):
    monkeypatch.setenv('HUB_DATA_DIR', str(tmp_path))
    assert Settings.from_env().trusted_proxies == ()
    assert Settings.from_env().uvicorn_proxy_options() == {'proxy_headers': False}
    monkeypatch.setenv('HUB_TRUSTED_PROXIES', '172.18.0.0/16, 10.0.0.5,::1')
    loaded = Settings.from_env()
    assert loaded.trusted_proxies == ('172.18.0.0/16', '10.0.0.5', '::1')
    assert loaded.uvicorn_proxy_options() == {'proxy_headers': True,
                                              'forwarded_allow_ips': '172.18.0.0/16,10.0.0.5,::1'}
    for bad in ('*', 'traefik', '172.18.0.0/99', '172.18.0.5/16', '10.0.0.1,,10.0.0.2', '10.0.0.1,'):
        monkeypatch.setenv('HUB_TRUSTED_PROXIES', bad)
        with pytest.raises(ValueError, match='HUB_TRUSTED_PROXIES'):
            Settings.from_env()


# --- real uvicorn: who is request.client.host ----------------------------

def serve(options):
    async def whoami(request):
        return PlainTextResponse(request.client.host)
    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    port = sock.getsockname()[1]
    sock.close()
    server = uvicorn.Server(uvicorn.Config(Starlette(routes=[Route('/', whoami)]), host='127.0.0.1',
                                           port=port, log_level='error', **options))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    return server, thread, 'http://127.0.0.1:%d/' % port


def whoami(options, forwarded):
    server, thread, url = serve(options)
    try:
        return httpx.get(url, headers={'X-Forwarded-For': forwarded}).text
    finally:
        server.should_exit = True
        thread.join(5)


def test_forwarded_for_honoured_only_from_trusted_proxy(tmp_path):
    trusted = settings(tmp_path, ('127.0.0.1',)).uvicorn_proxy_options()
    assert whoami(trusted, '203.0.113.9') == '203.0.113.9'
    # Forged leading values: the right-most untrusted hop wins, not the left-most.
    assert whoami(trusted, '1.1.1.1, 2.2.2.2, 203.0.113.9') == '203.0.113.9'
    assert whoami(trusted, '1.1.1.1, 203.0.113.9, 127.0.0.1') == '203.0.113.9'
    cidr = settings(tmp_path, ('127.0.0.0/8',)).uvicorn_proxy_options()
    assert whoami(cidr, '203.0.113.9') == '203.0.113.9'
    assert whoami(cidr, '1.1.1.1, 2.2.2.2, 203.0.113.9') == '203.0.113.9'
    # Direct caller is not a trusted proxy: header ignored.
    elsewhere = settings(tmp_path, ('10.9.0.0/16',)).uvicorn_proxy_options()
    assert whoami(elsewhere, '203.0.113.9') == '127.0.0.1'
    # Default (empty): header ignored.
    assert whoami(settings(tmp_path).uvicorn_proxy_options(), '203.0.113.9') == '127.0.0.1'


# --- per-IP budgets are distinct ----------------------------------------

def test_login_budget_per_ip(hub):
    app, _ = hub
    body = {'username': 'ghost', 'password': 'wrong-password-x'}
    with at(app, '198.51.100.1') as a, at(app, '198.51.100.2') as b:
        codes = [a.post('/api/v1/auth/login', headers={'Origin': ORIGIN}, json=body).status_code for _ in range(11)]
        assert codes[:10] == [401] * 10 and codes[10] == 429
        # username key is shared (by design), but the IP key is not: another user name is unaffected
        other = {'username': 'someone', 'password': 'wrong-password-x'}
        assert b.post('/api/v1/auth/login', headers={'Origin': ORIGIN}, json=other).status_code == 401


def test_service_token_budget_per_ip(hub):
    app, _ = hub
    body = {'service': 'media', 'secret': 'x' * 43, 'audience': 'rpg-hub', 'scopes': ['hub:membership']}
    with at(app, '198.51.100.1') as a, at(app, '198.51.100.2') as b:
        codes = [a.post('/api/v1/auth/service-token', json=body).status_code for _ in range(11)]
        assert codes[-1] == 429 and codes[0] != 429
        assert b.post('/api/v1/auth/service-token', json=body).status_code != 429


# --- /oauth/token: failures only, (client_id, IP) keyed ---------------------

def new_code(app, cookie):
    return app.state.issuer.authorize(cookie, 'characters', REDIRECT, CHALLENGE)


def test_oauth_token_successes_never_throttled(hub):
    app, cookie = hub
    with at(app, '198.51.100.1') as client:
        for _ in range(12):
            assert exchange(client, new_code(app, cookie)).status_code == 200


def rate_limited_shape(app):
    with at(app, '192.0.2.1') as probe:
        body = {'username': 'ghost2', 'password': 'wrong-password-x'}
        for _ in range(11):
            last = probe.post('/api/v1/auth/login', headers={'Origin': ORIGIN}, json=body)
    assert last.status_code == 429
    return last.json()


def test_oauth_token_failures_throttle_same_ip_with_same_shape(hub):
    app, cookie = hub
    with at(app, '198.51.100.1') as client:
        codes = [exchange(client).status_code for _ in range(11)]
        assert codes[:10] == [403] * 10 and codes[10] == 429
        limited = exchange(client)
        assert limited.status_code == 429 and limited.json() | {'request_id': ''} == rate_limited_shape(app) | {'request_id': ''}
        # Valid exchanges from the blocked pair are refused too until the window passes.
        assert exchange(client, new_code(app, cookie)).status_code == 429


def test_attacker_ip_does_not_block_legitimate_user(hub):
    app, cookie = hub
    with at(app, '203.0.113.66') as attacker, at(app, '198.51.100.7') as user:
        for _ in range(15):
            exchange(attacker)
        assert exchange(attacker).status_code == 429
        assert exchange(user, new_code(app, cookie)).status_code == 200
