"""Operator CLI: register-ui-client and register-service-client (container access is the authority)."""
import contextlib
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


# --- all_campaigns allocation and secret-preserving updates -------------------------------------

from test_identity import ORIGIN as HUB_ORIGIN  # noqa: E402
from rpg_hub.core.accounts import csrf  # noqa: E402

def plain(app):
    """Client without lifespan: the MCP session manager can only run once per app."""
    return contextlib.nullcontext(TestClient(app, base_url=HUB_ORIGIN))


ALL_GRANTS = {'rpg-hub': ['hub:read', 'hub:membership']}


def make_campaign(app, owner):
    return app.state.campaigns.create({'sub': owner.id, 'token_use': 'user'}, {'en': 'C', 'fr': None},
                                      'codex:universe/demo', 'dnd5e-srd-5.2.1', 'human')


def token(app, secret, scopes=('hub:membership',)):
    return app.state.issuer.service_token('table', secret, 'rpg-hub', list(scopes))['access_token']


def check(app, tok, subject, campaign_ref=''):
    with plain(app) as client:
        return client.get('/api/v1/identity/check', params={'subject': subject, 'campaign_ref': campaign_ref},
                          headers={'Authorization': 'Bearer ' + tok})


def register(app, monkeypatch, tmp_path, *extra, name='s'):
    path = tmp_path / name
    run(app, monkeypatch, 'register-service-client', 'table', '--grants', json.dumps(ALL_GRANTS),
        '--global-membership', '--secret-file', str(path), *extra)
    return path.read_text()


def test_without_flag_global_client_is_refused_on_campaign_refs_as_before(world, monkeypatch, tmp_path):
    app, user, _ = world
    secret = register(app, monkeypatch, tmp_path)
    c = make_campaign(app, user)
    assert service(app).all_campaigns is False
    assert check(app, token(app, secret), user.id, c.id).status_code == 403
    assert check(app, token(app, secret), user.id).status_code == 200  # global check unchanged


def test_all_campaigns_covers_campaign_created_after_registration_and_nothing_more(world, monkeypatch, tmp_path):
    app, user, _ = world
    secret = register(app, monkeypatch, tmp_path, '--all-campaigns')
    assert service(app).all_campaigns is True
    c = make_campaign(app, user)  # created AFTER registration
    tok = token(app, secret)
    response = check(app, tok, user.id, c.id)
    assert response.status_code == 200 and response.json() == {'subject': user.id, 'campaign_ref': c.id, 'active': True, 'role': 'gm'}
    stranger = app.state.accounts.register('eve', PASSWORD, app.state.accounts.invite(user.id))
    assert check(app, tok, stranger.id, c.id).json()['active'] is False  # no user right is created
    assert check(app, tok, 'service/table', c.id).json()['active'] is True
    assert check(app, tok, 'service/table', 'campaign/nope').json()['active'] is False
    # the flag never widens the definition: scopes and audiences stay those of grants
    issuer = app.state.issuer
    for audience, scopes in [('rpg-hub', ['hub:write']), ('rpg-hub', ['hub:admin']), ('rpg-characters', ['characters:read'])]:
        with pytest.raises(AccountError) as error:
            issuer.service_token('table', secret, audience, scopes)
        assert error.value.status == 403
    claims = verify(app, tok, 'rpg-hub')
    assert claims['scope'] == ['hub:membership'] and claims['roles'] == ['service'] and claims['token_use'] == 'service'
    assert claims['campaigns'] == {c.id: 'gm'}
    with plain(app) as client:
        auth = {'Authorization': 'Bearer ' + tok}
        assert client.post('/api/v1/campaigns', json={}, headers=auth).status_code in (403, 422)
        read = token(app, secret, ('hub:membership',))
        assert client.get('/api/v1/campaigns/' + c.id.removeprefix('campaign/'), headers={'Authorization': 'Bearer ' + read}).status_code == 403


def test_all_campaigns_gm_reads_for_hub_read_scope_only(world, monkeypatch, tmp_path):
    app, user, _ = world
    path = tmp_path / 's'
    run(app, monkeypatch, 'register-service-client', 'table', '--grants', json.dumps({'rpg-hub': ['hub:read']}),
        '--all-campaigns', '--secret-file', str(path))
    c = make_campaign(app, user)
    tok = token(app, path.read_text(), ('hub:read',))
    with plain(app) as client:
        auth = {'Authorization': 'Bearer ' + tok}
        assert client.get('/api/v1/campaigns/' + c.id.removeprefix('campaign/'), headers=auth).status_code == 200
        assert [row['id'] for row in client.get('/api/v1/campaigns', headers=auth).json()['items']] == [c.id]
        assert client.patch('/api/v1/campaigns/' + c.id.removeprefix('campaign/'), json={}, headers=auth).status_code in (403, 422)
    # an unflagged client sees nothing
    run(app, monkeypatch, 'register-service-client', 'table', '--grants', json.dumps({'rpg-hub': ['hub:read']}))
    with plain(app) as client:
        auth = {'Authorization': 'Bearer ' + token(app, path.read_text(), ('hub:read',))}
        assert client.get('/api/v1/campaigns/' + c.id.removeprefix('campaign/'), headers=auth).status_code == 404
        assert client.get('/api/v1/campaigns', headers=auth).json()['items'] == []


def test_user_token_gets_nothing_from_a_flagged_client(world, monkeypatch, tmp_path):
    app, user, cookie = world
    register(app, monkeypatch, tmp_path, '--all-campaigns')
    c = make_campaign(app, user)
    other = app.state.accounts.register('eve', PASSWORD, app.state.accounts.invite(user.id))
    with plain(app) as client:
        _, eve_cookie = app.state.accounts.login('eve', PASSWORD, 'local')
        client.cookies.set(app.state.settings.cookie_name if hasattr(app.state, 'settings') else Settings(None, '').cookie_name, eve_cookie)
        assert client.get('/api/v1/campaigns/' + c.id.removeprefix('campaign/')).status_code == 404
        assert client.get('/api/v1/identity/check', params={'subject': user.id, 'campaign_ref': c.id}).status_code == 403
    assert other.id


def test_update_without_rotate_keeps_secret_and_changes_definition(world, monkeypatch, tmp_path, capsys):
    app, user, _ = world
    secret = register(app, monkeypatch, tmp_path)
    c = make_campaign(app, user)
    assert check(app, token(app, secret), user.id, c.id).status_code == 403
    run(app, monkeypatch, 'register-service-client', 'table', '--grants', json.dumps(ALL_GRANTS),
        '--global-membership', '--all-campaigns')  # no --secret-file, no --rotate
    assert 'secret unchanged' in capsys.readouterr().out
    assert service(app).all_campaigns is True
    assert check(app, token(app, secret), user.id, c.id).status_code == 200  # old secret still works
    with plain(app) as client:
        assert client.post('/api/v1/auth/service-token', json={'service': 'table', 'secret': secret, 'audience': 'rpg-hub',
                                                               'scopes': ['hub:read']}).status_code == 200
    # grants and campaigns are updated too, and the flag can be switched off
    run(app, monkeypatch, 'register-service-client', 'table', '--grants', json.dumps({'rpg-hub': ['hub:read']}),
        '--campaigns', c.id)
    record = service(app)
    assert record.grants == {'rpg-hub': ['hub:read']} and record.campaigns == {c.id: 'gm'}
    assert record.all_campaigns is False and record.global_membership is False
    with plain(app) as client:
        assert client.post('/api/v1/auth/service-token', json={'service': 'table', 'secret': secret, 'audience': 'rpg-hub',
                                                               'scopes': ['hub:read']}).status_code == 200


def test_rotate_invalidates_old_secret(world, monkeypatch, tmp_path):
    app, *_ = world
    old = register(app, monkeypatch, tmp_path)
    run(app, monkeypatch, 'register-service-client', 'table', '--grants', json.dumps(ALL_GRANTS),
        '--all-campaigns', '--secret-file', str(tmp_path / 's'), '--rotate')
    new = (tmp_path / 's').read_text()
    assert new != old
    with plain(app) as client:
        body = {'service': 'table', 'audience': 'rpg-hub', 'scopes': ['hub:read']}
        assert client.post('/api/v1/auth/service-token', json=body | {'secret': old}).status_code == 401
        assert client.post('/api/v1/auth/service-token', json=body | {'secret': new}).status_code == 200


def test_existing_client_with_other_secret_path_does_not_rotate_silently(world, monkeypatch, tmp_path):
    app, *_ = world
    old = register(app, monkeypatch, tmp_path)
    with pytest.raises(SystemExit) as exc:
        register(app, monkeypatch, tmp_path, name='other')
    assert 'Registration failed' in str(exc.value.code)
    assert not (tmp_path / 'other').exists()
    app.state.issuer.service_token('table', old, 'rpg-hub', ['hub:read'])  # still the same secret


def test_creating_unknown_client_requires_secret_file_and_revoked_needs_rotate(world, monkeypatch, tmp_path):
    app, user, cookie = world
    with pytest.raises(SystemExit) as exc:
        run(app, monkeypatch, 'register-service-client', 'table', '--grants', json.dumps(ALL_GRANTS))
    assert '--secret-file is required' in str(exc.value.code) and service(app) is None
    with pytest.raises(SystemExit):
        run(app, monkeypatch, 'register-service-client', 'table', '--grants', json.dumps(ALL_GRANTS), '--rotate')
    assert service(app) is None
    register(app, monkeypatch, tmp_path)
    app.state.issuer.revoke_service(user.id, cookie, 'table')
    with pytest.raises(SystemExit) as exc:
        run(app, monkeypatch, 'register-service-client', 'table', '--grants', json.dumps(ALL_GRANTS))
    assert 'revoked' in str(exc.value.code) and service(app).active is False
    with pytest.raises(AccountError):  # same guard at the issuer level
        app.state.issuer.provision_service('table', ALL_GRANTS, {}, keep_secret=True)


def test_all_campaigns_parity_cli_and_admin_api_and_admin_still_required(world, monkeypatch, tmp_path):
    app, user, cookie = world
    run(app, monkeypatch, 'register-service-client', 'table', '--grants', json.dumps(ALL_GRANTS),
        '--global-membership', '--all-campaigns', '--secret-file', str(tmp_path / 's'))
    cli_row = service(app).model_dump(exclude={'secret_hash'})
    assert cli_row['all_campaigns'] is True
    name = app.state.settings.cookie_name if hasattr(app.state, 'settings') else Settings(None, '').cookie_name
    body = {'service': 'table', 'grants': ALL_GRANTS, 'global_membership': True, 'all_campaigns': True}
    headers = {'Origin': HUB_ORIGIN, 'X-CSRF-Token': csrf(cookie)}
    with plain(app) as client:
        client.cookies.set(name, cookie)
        assert client.post('/api/v1/admin/service-clients', json=body, headers=headers).status_code == 201
        assert service(app).model_dump(exclude={'secret_hash'}) == cli_row
        assert client.post('/api/v1/admin/service-clients', json=body | {'all_campaigns': 'maybe'}, headers=headers).status_code == 422
        default = {k: v for k, v in body.items() if k != 'all_campaigns'}
        assert client.post('/api/v1/admin/service-clients', json=default, headers=headers).status_code == 201
        assert service(app).all_campaigns is False  # no implicit wildcard
        assert client.post('/api/v1/admin/service-clients', json=body).status_code in (403, 422)  # no CSRF
    with plain(app) as anonymous:
        assert anonymous.post('/api/v1/admin/service-clients', json=body, headers={'Origin': HUB_ORIGIN}).status_code in (401, 403)
    # a non-admin user is refused
    eve = app.state.accounts.register('eve', PASSWORD, app.state.accounts.invite(user.id))
    _, eve_cookie = app.state.accounts.login('eve', PASSWORD, 'local')
    with plain(app) as client:
        client.cookies.set(name, eve_cookie)
        response = client.post('/api/v1/admin/service-clients', json=body,
                               headers={'Origin': HUB_ORIGIN, 'X-CSRF-Token': csrf(eve_cookie)})
        assert response.status_code in (401, 403)
    assert eve.id and service(app).all_campaigns is False


def test_registration_is_logged_without_secret(world, monkeypatch, tmp_path):
    import logging
    from rpg_hub.core.observability import LOGGER, JsonFormatter
    app, *_ = world
    monkeypatch.setattr('rpg_hub.core.observability.configure_logging', lambda: None)  # dictConfig would drop our handler
    seen = []

    class Collect(logging.Handler):
        def emit(self, record):
            seen.append((record, JsonFormatter().format(record)))
    handler = Collect()
    LOGGER.addHandler(handler)
    try:
        secret = register(app, monkeypatch, tmp_path, '--all-campaigns')
    finally:
        LOGGER.removeHandler(handler)
    records = [(r, line) for r, line in seen if getattr(r, 'event', '') == 'service_client_registered']
    assert len(records) == 1
    record, line = records[0]
    assert record.all_campaigns is True and record.client == 'table' and record.secret_rotated is True and record.via == 'cli'
    fields = json.loads(line)
    assert fields['event'] == 'service_client_registered' and fields['all_campaigns'] is True
    assert secret not in line


def test_all_campaigns_jwt_is_an_issuance_snapshot_not_a_persisted_expansion(world, monkeypatch, tmp_path):
    app,user,_=world
    secret=register(app,monkeypatch,tmp_path,'--all-campaigns')
    first=make_campaign(app,user)
    before=token(app,secret)
    claims=verify(app,before,'rpg-hub')
    assert claims['campaigns']=={first.id:'gm'}
    assert claims['exp']-claims['iat']==300
    second=make_campaign(app,user)
    assert second.id not in verify(app,before,'rpg-hub')['campaigns']
    assert verify(app,token(app,secret),'rpg-hub')['campaigns']=={first.id:'gm',second.id:'gm'}
    assert service(app).campaigns=={}
    with Session(app.state.accounts.engine) as db:
        client=db.get(ServiceClient,'table')
        client.all_campaigns=False
        db.add(client);db.commit()
    assert check(app,before,user.id,first.id).status_code==403
    assert verify(app,token(app,secret),'rpg-hub')['campaigns']=={}


def test_service_token_refuses_oversized_wire_token(world, monkeypatch, tmp_path):
    app,_,_=world
    secret=register(app,monkeypatch,tmp_path,'--all-campaigns')
    monkeypatch.setattr(app.state.issuer,'sign',lambda *a,**kw:{'access_token':'x'*16385})
    with pytest.raises(AccountError) as error:
        token(app,secret)
    assert error.value.status==503 and error.value.code=='token_too_large'


def test_rules_ui_client_and_write_grant(world, monkeypatch, tmp_path):
    """Lot 7 du moteur de règles : page du gardien (client UI `rules`) et propositions de traduction (`rules:write`)."""
    app, *_ = world
    run(app, monkeypatch, 'register-ui-client', 'rules', 'https://rules.jdr.yvenat.eu/auth/callback')
    record = ui(app, 'rules')
    assert record.audience == 'rpg-rules' and record.scopes == ['rules:read', 'rules:write']
    grants = {'rpg-rules': ['rules:read', 'rules:write']}
    path = tmp_path / 'gm.secret'
    run(app, monkeypatch, 'register-service-client', 'gm-agents', '--grants', json.dumps(grants), '--secret-file', str(path))
    token = app.state.issuer.service_token('gm-agents', path.read_text(), 'rpg-rules', ['rules:write'])['access_token']
    claims = verify(app, token, 'rpg-rules')
    assert claims['sub'] == 'service/gm-agents' and claims['scope'] == ['rules:write']
    with pytest.raises(SystemExit):
        run(app, monkeypatch, 'register-service-client', 'table', '--grants', json.dumps({'rpg-rules': ['rules:admin']}),
            '--secret-file', str(tmp_path / 't.secret'))
