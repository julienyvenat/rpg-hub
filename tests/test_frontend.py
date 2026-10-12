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
        for path in ('/', '/login', '/register', '/dashboard', '/campaigns/'+str(uuid4()),
                     '/sessions/'+str(uuid4())+'/lobby', '/sessions/'+str(uuid4())+'/journal'):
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
