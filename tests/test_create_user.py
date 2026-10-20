"""Operator-only account creation (create-user) and HUB_INVITATIONS_ENABLED."""
import sys

from fastapi.testclient import TestClient
import pytest

from rpg_hub.api.app import create_app
from rpg_hub.config import Settings
from rpg_hub.core.accounts import AccountError

ORIGIN = 'https://hub.test'
PASSWORD = 'A-long-private-password'


def make(tmp_path, **options):
    return create_app(Settings(tmp_path, 'sqlite:///' + str(tmp_path / 'hub.sqlite'), origin=ORIGIN, **options))


def cli_create(app, monkeypatch, username, password, command='create-user'):
    import rpg_hub.api.app as api
    import rpg_hub.cli as cli
    monkeypatch.setattr(api, 'create_app', lambda *args: app)
    monkeypatch.setattr(sys, 'argv', ['rpg-hub', command])
    monkeypatch.setattr(sys.stdin, 'isatty', lambda: True)
    monkeypatch.setattr(sys.stderr, 'isatty', lambda: True)
    monkeypatch.setattr('builtins.input', lambda *args: username)
    monkeypatch.setattr(cli, 'getpass', lambda *args: password)
    cli.main()


def login(client, name, password=PASSWORD):
    return client.post('/api/v1/auth/login', headers={'Origin': ORIGIN}, json={'username': name, 'password': password})


@pytest.fixture
def app(tmp_path):
    value = make(tmp_path)
    value.state.accounts.bootstrap('admin', PASSWORD)
    yield value
    value.state.accounts.close()


def test_cli_create_user_can_login_is_not_admin_and_rejects_duplicate(app, monkeypatch, capsys):
    cli_create(app, monkeypatch, 'alice', PASSWORD)
    assert capsys.readouterr().out.startswith('Created: ')
    with TestClient(app, base_url=ORIGIN) as client:
        response = login(client, 'alice')
        assert response.status_code == 200 and response.json()['user']['role'] == 'user'
        csrf = response.json()['csrf_token']
        denied = client.post('/api/v1/admin/account-invitations', headers={'Origin': ORIGIN, 'X-CSRF-Token': csrf})
        assert denied.status_code == 403
    with pytest.raises(SystemExit) as caught:
        cli_create(app, monkeypatch, 'alice', PASSWORD)
    assert str(caught.value) == 'User creation failed: check account input and configuration'
    assert PASSWORD not in capsys.readouterr().err


def test_create_user_never_creates_admin_and_second_admin_still_refused(app, monkeypatch):
    user = app.state.accounts.create_user('bob', PASSWORD)
    assert user.global_role == 'user'
    with pytest.raises(AccountError) as exc:
        app.state.accounts.create_user('admin', PASSWORD)
    assert exc.value.status == 409
    with pytest.raises(SystemExit):
        cli_create(app, monkeypatch, 'carol', PASSWORD, command='bootstrap-admin')


@pytest.mark.parametrize('username,password', [('dave', 'short'), ('bad/name', PASSWORD)])
def test_cli_create_user_validates_without_leaking(app, monkeypatch, capsys, username, password):
    with pytest.raises(SystemExit) as caught:
        cli_create(app, monkeypatch, username, password)
    assert str(caught.value) == 'User creation failed: check account input and configuration'
    assert password not in str(caught.value) + capsys.readouterr().err


def test_create_user_requires_private_terminal(monkeypatch):
    import rpg_hub.cli as cli
    monkeypatch.setattr(sys, 'argv', ['rpg-hub', 'create-user'])
    monkeypatch.setattr(sys.stdin, 'isatty', lambda: False)
    with pytest.raises(SystemExit, match='private interactive terminal'):
        cli.main()


def test_invitations_enabled_by_default_unchanged(app):
    with TestClient(app, base_url=ORIGIN) as client:
        csrf = login(client, 'admin').json()['csrf_token']
        invite = client.post('/api/v1/admin/account-invitations', headers={'Origin': ORIGIN, 'X-CSRF-Token': csrf})
        assert invite.status_code == 201
        registered = client.post('/api/v1/auth/register', headers={'Origin': ORIGIN},
                                 json={'username': 'erin', 'password': PASSWORD, 'invitation': invite.json()['token']})
        assert registered.status_code == 201


def test_invitations_disabled_refuses_register_and_invite_even_with_earlier_token(tmp_path):
    first = make(tmp_path)
    admin = first.state.accounts.bootstrap('admin', PASSWORD)
    _, cookie = first.state.accounts.login('admin', PASSWORD, 'local')
    token = first.state.accounts.invite(admin.id, cookie=cookie)
    first.state.accounts.close()
    app = make(tmp_path, invitations_enabled=False)
    try:
        with TestClient(app, base_url=ORIGIN) as client:
            body = {'username': 'frank', 'password': PASSWORD, 'invitation': token}
            response = client.post('/api/v1/auth/register', headers={'Origin': ORIGIN}, json=body)
            assert response.status_code == 403
            assert response.json()['error']['details'] == [{'code': 'invitation_invalid'}]
            assert client.post('/api/v1/auth/register', headers={'Origin': ORIGIN},
                               json={'username': 'frank', 'password': PASSWORD}).status_code == 403
            csrf = login(client, 'admin').json()['csrf_token']
            assert client.post('/api/v1/admin/account-invitations',
                               headers={'Origin': ORIGIN, 'X-CSRF-Token': csrf}).status_code == 403
            assert login(client, 'frank').status_code == 401
        # operator CLI path still works
        assert app.state.accounts.create_user('frank', PASSWORD).global_role == 'user'
    finally:
        app.state.accounts.close()


def test_invitations_env_is_strict(monkeypatch, tmp_path):
    monkeypatch.setenv('HUB_DATA_DIR', str(tmp_path))
    assert Settings.from_env().invitations_enabled is True
    monkeypatch.setenv('HUB_INVITATIONS_ENABLED', 'false')
    assert Settings.from_env().invitations_enabled is False
    for bad in ('0', 'yes', 'False', ''):
        monkeypatch.setenv('HUB_INVITATIONS_ENABLED', bad)
        with pytest.raises(ValueError):
            Settings.from_env()
