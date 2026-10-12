from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from sqlmodel import Session

from rpg_hub.core.accounts import AccountError
from rpg_hub.identity.issuer import ServiceClient
from test_sessions import setup, plan, ORIGIN, PASSWORD


@pytest.fixture
def journal_setup(setup):
    app, actors, campaign = setup
    for actor in actors:
        actor['scope'].append('hub:append')
    return app, actors, campaign


def append(store, actor, game, text='Public', **kwargs):
    return store.append(actor, game.id, event_id=str(uuid4()), type='narration', text=text, **kwargs)


def test_visibility_before_pagination_and_session_isolation(journal_setup):
    app, (gm, alice, outsider), campaign = journal_setup
    store = app.state.journal
    first = plan(app, gm, campaign)
    second = plan(app, gm, campaign)
    append(store, gm, first, 'MJ secret', visibility='gm')
    public = append(store, gm, first, 'Public')
    private = append(store, gm, first, 'Alice private', visibility='owner', owner_sub=alice['sub'])
    append(store, gm, first, 'GM private', visibility='owner', owner_sub=gm['sub'])
    append(store, gm, second, 'Other session secret')
    rows, total = store.list(alice, first.id, limit=1)
    assert total == 2 and [row.id for row in rows] == [public.id]
    assert [row.id for row in store.list(alice, first.id, limit=1, offset=1)[0]] == [private.id]
    assert store.list(alice, first.id, offset=99) == ([], 2)
    assert store.list(gm, first.id)[1] == 4
    markdown = store.markdown(alice, first.id)
    assert 'Alice private' in markdown and 'Public' in markdown
    assert 'MJ secret' not in markdown and 'GM private' not in markdown
    assert 'Other session secret' not in markdown
    foreign = app.state.campaigns.create(outsider, {'en': 'Foreign'}, 'codex:universe/demo', 'dnd5e-srd-5.2.1', 'human')
    foreign_game = plan(app, outsider, foreign)
    append(store, outsider, foreign_game, 'Foreign campaign secret')
    with pytest.raises(AccountError) as error:
        store.list(gm, foreign_game.id)
    assert error.value.status == 404
    with pytest.raises(AccountError):
        store.markdown(outsider, first.id)
    app.state.campaigns.remove(gm, campaign.id, alice['sub'])
    with pytest.raises(AccountError):
        store.list(alice, first.id)
    with pytest.raises(AccountError):
        store.markdown(alice, first.id)


def test_append_idempotence_concurrency_and_attribution(journal_setup):
    app, (gm, alice, outsider), campaign = journal_setup
    store = app.state.journal
    game = plan(app, gm, campaign)
    event = str(uuid4())
    def duplicate(_):
        return store.append(gm, game.id, event_id=event, type='roll', text='20',
                            data={'source_ref': 'rules:roll/demo', 'attribution': 'SRD'}).id
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert len(set(pool.map(duplicate, range(4)))) == 1
    with pytest.raises(AccountError) as error:
        store.append(gm, game.id, event_id=event, type='roll', text='Changed')
    assert error.value.status == 409
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(lambda _: append(store, gm, game), range(8)))
    assert sorted(row.sequence for row in rows) == list(range(2, 10))
    other = plan(app, gm, campaign)
    assert store.append(gm, other.id, event_id=event, type='roll', text='Other').sequence == 1
    assert 'source\\_ref' in store.markdown(gm, game.id)
    with pytest.raises(AccountError):
        append(store, alice, game)
    with pytest.raises(AccountError):
        append(store, gm | {'scope': ['hub:read']}, game)


def test_owner_bounds_and_markdown_escaping(journal_setup):
    app, (gm, alice, outsider), campaign = journal_setup
    store = app.state.journal
    game = plan(app, gm, campaign)
    for fields in ({'visibility': 'owner'}, {'owner_sub': alice['sub']},
                   {'visibility': 'owner', 'owner_sub': outsider['sub']},
                   {'data': {'blob': 'é'*17000}}, {'data': {'value': float('nan')}},
                   {'data': {'value': {1, 2}}}):
        with pytest.raises(AccountError) as error:
            append(store, gm, game, **fields)
        assert error.value.status == 422
    with pytest.raises(AccountError):
        append(store, gm, game, 'x'*16001)
    append(store, gm, game, '<script>alert(1)</script> ![image](https://evil.test)\n# Heading',
           data={'source_ref': '<img src=x onerror=alert(1)>', 'provenance': 'Original'})
    output = store.markdown(gm, game.id)
    assert '<script>' not in output and '<img' not in output
    assert '\\!\\[image\\]\\(' in output and '\\# Heading' in output
    assert 'Original' in output
    # Closed sessions remain available as historical journals.
    for version, state in enumerate(('open', 'running', 'closed'), start=1):
        app.state.sessions.update(gm, game.id, version, state=state)
    assert store.list(gm, game.id)[1] == 1


def test_export_size_is_bounded(journal_setup):
    app, (gm, _, _), campaign = journal_setup
    game = plan(app, gm, campaign)
    for _ in range(34):
        append(app.state.journal, gm, game, '*'*16000)
    with pytest.raises(AccountError) as error:
        app.state.journal.markdown(gm, game.id)
    assert error.value.code == 'export_too_large'


def test_routes_csrf_validation_filtered_export(journal_setup):
    app, (gm, alice, _), campaign = journal_setup
    game = plan(app, gm, campaign)
    route = '/api/v1/sessions/'+game.id.split('/')[1]+'/journal'
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.get(route).status_code == 401
        login = client.post('/api/v1/auth/login', headers={'Origin': ORIGIN},
                            json={'username': 'admin', 'password': PASSWORD})
        headers = {'Origin': ORIGIN, 'X-CSRF-Token': login.json()['csrf_token']}
        body = {'event_id': str(uuid4()), 'type': 'effect', 'text': 'Visible', 'data': {'effect': 'blessed'}}
        assert client.post(route, json=body).status_code == 403
        assert client.post(route, json=body | {'sender_ref': alice['sub']}, headers=headers).status_code == 422
        assert client.post(route, json=body | {'event_id': 'wrong'}, headers=headers).status_code == 422
        assert client.post(route, json=body | {'data': {'blob': 'x'*32769}}, headers=headers).status_code == 422
        created = client.post(route, json=body, headers=headers)
        assert created.status_code == 201
        assert created.json()['sender_ref'] == gm['sub'] and created.json()['created_at'].endswith('Z')
        assert client.post(route, json=body, headers=headers).json()['id'] == created.json()['id']
        append(app.state.journal, gm, game, 'Secret', visibility='gm')
        assert client.get(route+'?limit=0').status_code == 422
        client.post('/api/v1/auth/login', headers={'Origin': ORIGIN},
                    json={'username': 'alice', 'password': PASSWORD})
        listing = client.get(route+'?limit=1&offset=1').json()
        assert listing['items'] == [] and listing['total'] == 1
        exported = client.get(route+'.md')
        assert exported.status_code == 200 and 'Visible' in exported.text and 'Secret' not in exported.text
        assert exported.headers['content-type'].startswith('text/markdown')
        assert exported.headers['cache-control'] == 'no-store'
        assert exported.headers['x-content-type-options'] == 'nosniff'


def test_machine_allowlist_grants_and_allocation_rechecked(journal_setup):
    app, (gm, _, _), campaign = journal_setup
    game = plan(app, gm, campaign)
    app.state.issuer.rotate()
    _, cookie = app.state.accounts.login('admin', PASSWORD, 'local')
    route = '/api/v1/sessions/'+game.id.split('/')[1]+'/journal'
    with TestClient(app, base_url=ORIGIN) as client:
        for service in ('table', 'gm-agents', 'codex'):
            secret = app.state.issuer.register_service(gm['sub'], cookie, service,
                     {'rpg-hub': ['hub:append', 'hub:read']}, {campaign.id: 'gm'}, False)
            token = app.state.issuer.service_token(service, secret, 'rpg-hub', ['hub:append', 'hub:read'])['access_token']
            headers = {'Authorization': 'Bearer '+token}
            body = {'event_id': str(uuid4()), 'type': 'roll', 'text': service}
            assert client.post(route, json=body, headers=headers).status_code == (403 if service == 'codex' else 201)
            if service == 'codex':
                continue
            with Session(app.state.accounts.engine) as db:
                registered = db.get(ServiceClient, service)
                registered.campaigns = {}
                db.add(registered)
                db.commit()
            assert client.get(route, headers=headers).status_code == 404
            assert client.post(route, json=body, headers=headers).status_code == 404
