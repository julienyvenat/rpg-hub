"""Operator CLI: register-ui-client and register-service-client (container access is the authority)."""
import json
import os
import stat
import sys

from fastapi.testclient import TestClient
import pytest
from sqlmodel import Session

from rpg_hub.api.app import create_app
from rpg_hub.config import Settings
from rpg_hub.core.accounts import AccountError
from rpg_hub.identity.issuer import ServiceClient, UIClient
from test_identity import ORIGIN, PASSWORD, verify

TABLE = 'https://table.jdr.yvenat.eu/auth/callback'
PRESENCE = 'https://table.jdr.yvenat.eu/auth/presence/callback'
GRANTS = {'rpg-hub': ['hub:read', 'hub:membership']}


@pytest.fixture
def world(tmp_path):
    app = create_app(Settings(tmp_path, 'sqlite:///' + str(tmp_path / 'hub.sqlite'), origin=ORIGIN))
    user = app.state.accounts.bootstrap('admin', PASSWORD)
    app.state.issuer.rotate()
    _, cookie = app.state.accounts.login('admin', PASSWORD, 'local')
    yield app, user, cookie
    app.state.accounts.close()


def run(app, monkeypatch, *argv):
    import rpg_hub.api.app as api
    import rpg_hub.cli as cli
    monkeypatch.setattr(api, 'create_app', lambda *args: app)
    monkeypatch.setattr(sys, 'argv', ['rpg-hub', *argv])
    cli.main()


def ui(app, client_id):
    with Session(app.state.accounts.engine) as session:
        return session.get(UIClient, client_id)


def test_ui_register_is_idempotent_and_updates(world, monkeypatch, capsys):
    app, *_ = world
    run(app, monkeypatch, 'register-ui-client', 'codex', 'https://codex.jdr.yvenat.eu/auth/callback')
    run(app, monkeypatch, 'register-ui-client', 'codex', 'https://codex.jdr.yvenat.eu/auth/callback')
    record = ui(app, 'codex')
    assert record.audience == 'rpg-codex' and record.active and 'codex:read' in record.scopes
    with Session(app.state.accounts.engine) as session:
        record.active = False
        session.add(record); session.commit()
    run(app, monkeypatch, 'register-ui-client', 'codex', 'https://codex2.jdr.yvenat.eu/auth/callback')
    record = ui(app, 'codex')
    assert record.active and record.redirect_uri == 'https://codex2.jdr.yvenat.eu/auth/callback'
    assert 'registered: codex' in capsys.readouterr().out


@pytest.mark.parametrize('client,uri', [
    ('codex', 'http://codex.jdr.yvenat.eu/auth/callback'),
    ('codex', 'https://*.jdr.yvenat.eu/auth/callback'),
    ('codex', 'https://codex.jdr.yvenat.eu/auth/callback?x=1'),
    ('codex', 'https://codex.jdr.yvenat.eu/auth/callback#f'),
    ('unknown', 'https://x.jdr.yvenat.eu/auth/callback'),
    ('table-presence', PRESENCE),  # table not registered yet
])
def test_ui_register_refuses_invalid(world, monkeypatch, client, uri):
    app, *_ = world
    with pytest.raises(SystemExit) as exc:
        run(app, monkeypatch, 'register-ui-client', client, uri)
    assert 'Registration failed' in str(exc.value.code)
    assert ui(app, client) is None


def test_table_presence_bound_to_table_origin(world, monkeypatch):
    app, *_ = world
    run(app, monkeypatch, 'register-ui-client', 'table', TABLE)
    with pytest.raises(SystemExit):
        run(app, monkeypatch, 'register-ui-client', 'table-presence', 'https://evil.jdr.yvenat.eu/auth/presence/callback')
    run(app, monkeypatch, 'register-ui-client', 'table-presence', PRESENCE)
    assert ui(app, 'table-presence').scopes == ['hub:state']


def test_ui_parity_with_admin_route(world, monkeypatch, tmp_path):
    app, user, cookie = world
    for client, uri in [('table', TABLE), ('table-presence', PRESENCE), ('characters', 'https://characters.jdr.yvenat.eu/auth/callback')]:
        run(app, monkeypatch, 'register-ui-client', client, uri)
        cli_row = ui(app, client).model_dump()
        app.state.issuer.register_ui(user.id, cookie, client, uri)
        assert ui(app, client).model_dump() == cli_row
    for client, uri in [('codex', 'http://x.test/cb'), ('nope', TABLE), ('codex', 'https://a.test/*')]:
        with pytest.raises(AccountError) as route_error:
            app.state.issuer.register_ui(user.id, cookie, client, uri)
        with pytest.raises(SystemExit) as cli_error:
            run(app, monkeypatch, 'register-ui-client', client, uri)
        assert str(cli_error.value.code).endswith(route_error.value.code)


def service(app, service='table'):
    with Session(app.state.accounts.engine) as session:
        return session.get(ServiceClient, service)


def test_service_secret_file_600_never_printed_and_issues_token(world, monkeypatch, tmp_path, capsys):
    app, *_ = world
    path = tmp_path / 'table.secret'
    os.umask(0o022)
    run(app, monkeypatch, 'register-service-client', 'table', '--grants', json.dumps(GRANTS),
        '--campaigns', 'campaign/aria', '--global-membership', '--secret-file', str(path))
    secret = path.read_text()
    assert len(secret) >= 43 and stat.S_IMODE(path.stat().st_mode) == 0o600
    captured = capsys.readouterr()
    assert secret not in captured.out + captured.err
    record = service(app)
    assert record.global_membership and record.campaigns == {'campaign/aria': 'gm'} and record.grants == GRANTS
    token = app.state.issuer.service_token('table', secret, 'rpg-hub', ['hub:membership'])['access_token']
    claims = verify(app, token, 'rpg-hub')
    assert claims['sub'] == 'service/table' and claims['campaigns'] == {'campaign/aria': 'gm'}


def test_service_grants_from_file(world, monkeypatch, tmp_path):
    app, *_ = world
    grants = tmp_path / 'grants.json'
    grants.write_text(json.dumps(GRANTS))
    run(app, monkeypatch, 'register-service-client', 'media', '--grants', str(grants), '--secret-file', str(tmp_path / 's'))
    assert service(app, 'media').grants == GRANTS


def test_service_refuses_overwrite_without_rotate_then_rotates(world, monkeypatch, tmp_path, capsys):
    app, *_ = world
    path = tmp_path / 's'
    args = ['register-service-client', 'table', '--grants', json.dumps(GRANTS), '--secret-file', str(path)]
    run(app, monkeypatch, *args)
    first = path.read_text()
    with pytest.raises(SystemExit):
        run(app, monkeypatch, *args)
    assert path.read_text() == first
    app.state.issuer.service_token('table', first, 'rpg-hub', ['hub:read'])
    run(app, monkeypatch, *args, '--rotate')
    second = path.read_text()
    assert second != first and stat.S_IMODE(path.stat().st_mode) == 0o600
    assert sorted(p.name for p in tmp_path.glob('s*')) == ['s']
    with pytest.raises(AccountError):
        app.state.issuer.service_token('table', first, 'rpg-hub', ['hub:read'])
    app.state.issuer.service_token('table', second, 'rpg-hub', ['hub:read'])
    captured = capsys.readouterr()
    assert first not in captured.out + captured.err and second not in captured.out + captured.err


def test_service_failure_leaves_no_file(world, monkeypatch, tmp_path):
    app, *_ = world
    for service_name, grants in [('nope', GRANTS), ('table', {'rpg-hub': ['hub:bogus']}), ('table', {'rpg-characters': ['characters:grant']})]:
        path = tmp_path / 'f'
        with pytest.raises(SystemExit):
            run(app, monkeypatch, 'register-service-client', service_name, '--grants', json.dumps(grants), '--secret-file', str(path))
        assert not path.exists()
    with pytest.raises(SystemExit):
        run(app, monkeypatch, 'register-service-client', 'table', '--grants', '{bad', '--secret-file', str(tmp_path / 'g'))
    assert not (tmp_path / 'g').exists()


def test_service_refuses_symlink_and_missing_directory(world, monkeypatch, tmp_path):
    app, *_ = world
    victim = tmp_path / 'victim'
    victim.write_text('keep')
    link = tmp_path / 'link'
    link.symlink_to(victim)
    for target in (link, tmp_path / 'absent' / 's'):
        with pytest.raises(SystemExit):
            run(app, monkeypatch, 'register-service-client', 'table', '--grants', json.dumps(GRANTS),
                '--secret-file', str(target), '--rotate')
    assert victim.read_text() == 'keep'


def test_service_parity_with_admin_route(world, monkeypatch, tmp_path):
    app, user, cookie = world
    run(app, monkeypatch, 'register-service-client', 'table', '--grants', json.dumps(GRANTS),
        '--campaigns', 'campaign/aria', '--secret-file', str(tmp_path / 's'))
    cli_row = service(app).model_dump(exclude={'secret_hash'})
    app.state.issuer.register_service(user.id, cookie, 'table', GRANTS, {'campaign/aria': 'gm'})
    assert service(app).model_dump(exclude={'secret_hash'}) == cli_row
    with pytest.raises(AccountError):
        app.state.issuer.register_service(user.id, cookie, 'table', {'rpg-characters': ['characters:grant']}, {})
