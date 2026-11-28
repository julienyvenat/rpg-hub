"""Mémoire de campagne, lot 0 (MC-1 à MC-3, MC-5, MC-6, MC-16) : modèle, correction protégée, MJ seul partout."""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from sqlmodel import Session

from rpg_hub.core.accounts import AccountError
from rpg_hub.identity.issuer import ServiceClient
from test_mcp import assert_error, call, machine, token
from test_sessions import setup, plan, ORIGIN, PASSWORD


def service(sub):
    return {'sub': 'service/'+sub, 'token_use': 'service', 'scope': ['hub:read', 'hub:append'], 'campaigns': {}}


@pytest.fixture
def memory_setup(setup):
    app, actors, campaign = setup
    for actor in actors:
        actor['scope'].append('hub:append')
    _, cookie = app.state.accounts.login('admin', PASSWORD, 'memory-test')
    for name in ('gm-agents', 'table', 'codex'):
        app.state.issuer.register_service(actors[0]['sub'], cookie, name, {'rpg-hub': ['hub:read', 'hub:append']},
                                          {campaign.id: 'gm'})
    return app, actors, campaign


def expect(status, operation, *args, **kwargs):
    with pytest.raises(AccountError) as error:
        operation(*args, **kwargs)
    assert error.value.status == status, error.value.code
    return error.value


def observe(app, campaign, game, key, kind='lead', title='Le phare éteint', text='Qui a éteint le phare ?', **extra):
    return app.state.memory.record(service('gm-agents'), campaign.id, key=key, kind=kind, title=title, text=text,
                                   session_id=game.id, **extra)


def test_ai_records_every_kind_with_origin_and_closes_entries(memory_setup):
    app, (gm, alice, outsider), campaign = memory_setup
    game = plan(app, gm, campaign)
    kinds = {'fact': 'Le roi est mort', 'npc': 'Maëlle la gardienne', 'promise': 'Ramener la lentille',
             'lead': 'Le phare éteint', 'place_visited': 'Le port', 'place_missed': 'La crypte', 'summary': 'Séance 1'}
    for kind, title in kinds.items():
        row, outcome = observe(app, campaign, game, 'k.'+kind, kind=kind, title=title, scene_ref='scene/port',
                               attitude='friendly' if kind == 'npc' else None, lang='fr')
        assert outcome == 'created' and row.session_id == game.id and row.scene_ref == 'scene/port'
        assert row.source == 'ai' and not row.gm_corrected and row.status == 'open'
    rows, total = app.state.memory.list(gm, campaign.id)
    assert total == 7 and {row.kind for row in rows} == set(kinds)
    assert next(row for row in rows if row.kind == 'npc').attitude == 'friendly'
    # Idempotent: the same observation twice changes nothing; a new text updates the AI entry.
    assert observe(app, campaign, game, 'k.lead', title=kinds['lead'], scene_ref='scene/port', lang='fr')[1] == 'unchanged'
    row, outcome = observe(app, campaign, game, 'k.lead', title=kinds['lead'], text='Une silhouette au sommet',
                           scene_ref='scene/port', lang='fr', status='closed')
    assert outcome == 'updated' and row.version == 2 and row.status == 'closed'
    assert app.state.memory.list(gm, campaign.id, kind='lead', status='open')[1] == 0
    overview = app.state.memory.overview(gm, campaign.id)
    assert overview['counts']['lead'] == {'open': 0, 'closed': 1} and overview['counts']['npc']['open'] == 1
    assert [r.title for r in overview['open_promises']] == ['Ramener la lentille']
    assert [r.title for r in overview['missed_places']] == ['La crypte'] and overview['latest_summary'].title == 'Séance 1'


def test_gm_correction_is_never_rewritten_by_the_ai(memory_setup):
    """§13 : une entrée corrigée par le MJ n'est pas réécrite par l'IA (critère 3 du §14)."""
    app, (gm, alice, outsider), campaign = memory_setup
    store = app.state.memory
    game = plan(app, gm, campaign)
    row, _ = observe(app, campaign, game, 'npc.maelle', kind='npc', title='Maëlle', text='Hostile au groupe', attitude='hostile')
    corrected = store.correct(gm, row.id, 1, text='Alliée depuis le sauvetage', attitude='friendly')
    assert corrected.gm_corrected and corrected.version == 2 and corrected.updated_by == gm['sub']
    again, outcome = observe(app, campaign, game, 'npc.maelle', kind='npc', title='Maëlle', text='Hostile au groupe',
                             attitude='hostile')
    assert outcome == 'protected' and again.text == 'Alliée depuis le sauvetage' and again.attitude == 'friendly'
    assert again.version == 2 and again.ai_pending == {'text': 'Hostile au groupe', 'attitude': 'hostile'}
    # Closing by the AI is a rewrite too: refused while protected.
    assert observe(app, campaign, game, 'npc.maelle', kind='npc', title='Maëlle', status='closed')[1] == 'protected'
    assert store.get(gm, row.id).status == 'open'
    # A GM removal is a correction: the AI cannot resurrect the entry under the same key.
    lead, _ = observe(app, campaign, game, 'lead.false', title='Fausse piste')
    removed = store.correct(gm, lead.id, 1, removed=True)
    assert removed.removed and store.list(gm, campaign.id, q='Fausse')[1] == 0
    assert observe(app, campaign, game, 'lead.false', title='Fausse piste', text='Encore')[1] == 'protected'
    assert store.list(gm, campaign.id, include_removed=True, q='Fausse')[1] == 1
    # A GM reclassification is protected as well: the AI's next record is not a key conflict.
    fact, _ = observe(app, campaign, game, 'fact.king', kind='fact', title='Le roi est mort')
    store.correct(gm, fact.id, 1, kind='lead', title='Le roi est-il mort ?')
    assert observe(app, campaign, game, 'fact.king', kind='fact', title='Le roi est mort')[1] == 'protected'
    restored = store.correct(gm, lead.id, removed.version, removed=False, status='closed')
    assert not restored.removed and restored.status == 'closed' and restored.ai_pending is None
    # A GM addition is protected from the start and carries the author.
    added = store.add(gm, campaign.id, kind='promise', title='Payer le passeur', session_id=game.id, lang='fr')
    assert added.source == 'gm' and added.gm_corrected and added.created_by == gm['sub'] and added.key is None
    # A retried GM addition (table timeout) returns the first entry, never a duplicate.
    once = store.add(service('table'), campaign.id, kind='fact', title='Le pont est coupé', acting_sub=gm['sub'], operation_id='op-1')
    assert store.add(service('table'), campaign.id, kind='fact', title='Le pont est coupé', acting_sub=gm['sub'],
                     operation_id='op-1').id == once.id
    assert store.list(gm, campaign.id, q='pont')[1] == 1
    expect(422, store.add, gm, campaign.id, kind='fact', title='x', operation_id='bad id')
    # The table relays a current human GM; the AI never corrects as GM.
    table_fix = store.correct(service('table'), lead.id, restored.version, text='Vue par le MJ', acting_sub=gm['sub'])
    assert table_fix.updated_by == gm['sub']
    expect(403, store.correct, service('gm-agents'), lead.id, table_fix.version, text='IA')
    expect(422, store.correct, service('table'), lead.id, table_fix.version, text='Sans MJ')
    expect(422, store.correct, service('table'), lead.id, table_fix.version, text='Joueur', acting_sub=alice['sub'])
    expect(403, store.correct, gm, lead.id, table_fix.version, text='Autre', acting_sub=alice['sub'])
    expect(409, store.correct, gm, lead.id, 1, text='Écran périmé')


def test_full_memory_is_gm_only_for_every_role(memory_setup):
    """§7 confidentialité : joueurs, étrangers et services non MJ ne voient ni ne modifient rien (404 = n'existe pas)."""
    app, (gm, alice, outsider), campaign = memory_setup
    store = app.state.memory
    game = plan(app, gm, campaign)
    row, _ = observe(app, campaign, game, 'secret', kind='fact', title='Le maire est le cultiste')
    for actor in (alice, outsider):
        expect(404, store.list, actor, campaign.id)
        expect(404, store.overview, actor, campaign.id)
        expect(404, store.get, actor, row.id)
        expect(404, store.correct, actor, row.id, 1, text='x')
        expect(404, store.add, actor, campaign.id, kind='fact', title='x')
    for actor in (alice, gm, service('table'), service('codex')):
        expect(403, store.record, actor, campaign.id, key='x', kind='fact', title='x', session_id=game.id)
    expect(404, store.add, service('codex'), campaign.id, kind='fact', title='x', acting_sub=gm['sub'])
    # A player sending someone else's acting_sub learns nothing either: 404, not 403.
    expect(404, store.correct, alice, row.id, 1, text='x', acting_sub=gm['sub'])
    # An allocated gm machine other than table / gm-agents never reads the memory.
    expect(404, store.list, service('codex'), campaign.id)
    expect(404, store.get, service('codex'), row.id)
    assert store.list(service('table'), campaign.id)[1] == 1
    expect(403, store.correct, gm | {'scope': ['hub:read']}, row.id, 1, text='x')
    # Leaving the campaign revokes immediately; a foreign campaign is invisible to this GM.
    app.state.campaigns.remove(gm, campaign.id, alice['sub'])
    expect(404, store.list, alice, campaign.id)
    foreign = app.state.campaigns.create(outsider, {'en': 'Other'}, 'codex:universe/demo', 'dnd5e-srd-5.2.1', 'human')
    expect(404, store.list, gm, foreign.id)
    other = plan(app, outsider, foreign)
    expect(422, observe, app, campaign, other, 'cross', title='Séance étrangère')
    with Session(app.state.accounts.engine) as db:
        client = db.get(ServiceClient, 'gm-agents'); client.campaigns = {}; db.add(client); db.commit()
    expect(404, observe, app, campaign, game, 'revoked', title='Plus alloué')


def test_validation_filters_pagination_and_concurrent_records(memory_setup):
    app, (gm, alice, outsider), campaign = memory_setup
    store = app.state.memory
    game, second = plan(app, gm, campaign), plan(app, gm, campaign)
    expect(422, observe, app, campaign, game, 'bad', kind='fact', title='x', attitude='hostile')
    expect(422, observe, app, campaign, game, 'Bad Key', title='x')
    expect(422, observe, app, campaign, game, 'bad', kind='rumour', title='x')
    expect(422, observe, app, campaign, game, 'bad', title=' ')
    expect(422, observe, app, campaign, game, 'bad', title='x', text='é'*4001)
    expect(422, store.record, service('gm-agents'), campaign.id, key='nosession', kind='fact', title='x', session_id=None)
    expect(422, store.add, gm, campaign.id, kind='fact', title='x', subject_ref='javascript:alert(1)')
    observe(app, campaign, game, 'same', kind='fact', title='x')
    expect(409, observe, app, campaign, game, 'same', kind='lead', title='x')
    row = store.add(gm, campaign.id, kind='npc', title='Garde', attitude='indifferent')
    assert store.correct(gm, row.id, 1, kind='fact').attitude is None
    expect(422, store.correct, gm, row.id, 2, attitude='hostile')
    expect(422, store.correct, gm, row.id, 2)
    expect(422, store.correct, gm, row.id, 2, title=None)
    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = list(pool.map(lambda _: observe(app, campaign, second, 'race', title='Course')[1], range(4)))
    assert sorted(outcomes) == ['created', 'unchanged', 'unchanged', 'unchanged']
    observe(app, campaign, second, 'tower', title='La tour de guet', text='Un 50% de chance')
    assert store.list(gm, campaign.id, q='TOUR guet')[1] == 1 and store.list(gm, campaign.id, q='50%')[1] == 1
    assert store.list(gm, campaign.id, q='_')[1] == 0
    assert store.list(gm, campaign.id, session=second.id.split('/')[1])[1] == 2
    assert store.list(gm, campaign.id, corrected=True)[1] == 1
    first, total = store.list(gm, campaign.id, limit=2)
    rest = store.list(gm, campaign.id, limit=2, offset=2)[0]
    assert total == 4 and len(first) == len(rest) == 2 and not {r.id for r in rest} & {r.id for r in first}
    expect(422, store.list, gm, campaign.id, limit=0)


def test_rest_and_mcp_share_projections_and_refuse_players(memory_setup):
    app, (gm, alice, outsider), campaign = memory_setup
    game = plan(app, gm, campaign)
    app.state.issuer.rotate()
    cid, sid = campaign.id.split('/')[1], game.id.split('/')[1]
    with TestClient(app, base_url=ORIGIN) as client:
        with Session(app.state.accounts.engine) as db:
            db.delete(db.get(ServiceClient, 'gm-agents')); db.commit()
        ai = machine(app, gm, campaign)
        body = {'key': 'npc.maelle', 'kind': 'npc', 'title': 'Maëlle', 'text': 'Gardienne du phare',
                'attitude': 'hostile', 'session_id': sid, 'scene_ref': 'scene/phare', 'lang': 'fr'}
        recorded = call(client, 'record_memory', {'ident': cid, 'body': body}, ai)
        assert not recorded.get('isError', False) and recorded['structuredContent']['outcome'] == 'created'
        entry = recorded['structuredContent']['entry']
        assert entry['session_ref'] == game.id and entry['scene_ref'] == 'scene/phare'
        rest = client.post('/api/v1/campaigns/'+cid+'/memory/records', json=body, headers=ai)
        assert rest.status_code == 200 and rest.json() == {'entry': entry, 'outcome': 'unchanged'}
        mid = entry['id'].split('/')[1]
        assert call(client, 'get_memory_entry', {'ident': mid}, ai)['structuredContent'] == \
            client.get('/api/v1/memory/'+mid, headers=ai).json()
        found = call(client, 'search_memory', {'ident': cid, 'kind': 'npc', 'q': 'phare', 'limit': 5}, ai)
        assert found['structuredContent'] == client.get('/api/v1/campaigns/'+cid+'/memory?kind=npc&q=phare&limit=5', headers=ai).json()
        assert found['structuredContent']['total'] == 1
        overview = call(client, 'get_memory_overview', {'ident': cid}, ai)['structuredContent']
        assert overview == client.get('/api/v1/campaigns/'+cid+'/memory/overview', headers=ai).json()
        assert overview['npcs'][0]['id'] == entry['id']
        # The GM corrects through MCP with their own token; the AI record then stays protected.
        gm_headers = token(app, 'admin')
        fixed = call(client, 'correct_memory', {'ident': mid, 'body': {'expected_version': 1, 'attitude': 'friendly'}}, gm_headers)
        assert fixed['structuredContent']['gm_corrected'] is True and fixed['structuredContent']['attitude'] == 'friendly'
        assert_error(call(client, 'correct_memory', {'ident': mid, 'body': {'expected_version': 1, 'text': 'x'}}, gm_headers), 'conflict')
        protected = call(client, 'record_memory', {'ident': cid, 'body': body}, ai)['structuredContent']
        assert protected['outcome'] == 'protected' and protected['entry']['attitude'] == 'friendly'
        assert_error(call(client, 'correct_memory', {'ident': mid, 'body': {'expected_version': 2, 'text': 'x'}}, ai), 'forbidden')
        added = call(client, 'add_memory', {'ident': cid, 'body': {'kind': 'promise', 'title': 'Payer le passeur'}}, gm_headers)
        assert added['structuredContent']['source'] == 'gm'
        # Players: same answer as a foreign campaign, on REST and MCP.
        player = token(app, 'alice')
        for name, args in (('search_memory', {'ident': cid}), ('get_memory_overview', {'ident': cid}),
                           ('get_memory_entry', {'ident': mid}),
                           ('correct_memory', {'ident': mid, 'body': {'expected_version': 3, 'text': 'x'}}),
                           ('add_memory', {'ident': cid, 'body': {'kind': 'fact', 'title': 'x'}})):
            assert_error(call(client, name, args, player), 'not_found')
        assert_error(call(client, 'record_memory', {'ident': cid, 'body': body}, player), 'forbidden')
        for path in ('/api/v1/campaigns/'+cid+'/memory', '/api/v1/campaigns/'+cid+'/memory/overview', '/api/v1/memory/'+mid):
            response = client.get(path, headers=player)
            assert response.status_code == 404 and 'Maëlle' not in response.text
        assert client.patch('/api/v1/memory/'+mid, json={'expected_version': 3, 'text': 'x'}, headers=player).status_code == 404
        assert_error(call(client, 'search_memory', {'ident': cid, 'kind': 'secret'}, ai), 'validation_error')
        assert client.get('/api/v1/campaigns/'+cid+'/memory?kind=secret', headers=ai).status_code == 422
        assert client.get('/api/v1/campaigns/'+cid+'/memory?unknown=1', headers=ai).status_code == 422
        # Cookie GM: Origin and CSRF are required for every memory mutation.
        _, cookie = app.state.accounts.login('admin', PASSWORD, 'cookie-test')
        client.cookies.set(app.state.settings.cookie_name, cookie)
        patch = {'expected_version': 2, 'status': 'closed'}
        assert client.patch('/api/v1/memory/'+mid, json=patch).status_code == 403
        csrf = client.get('/api/v1/auth/me').json()['csrf_token']
        closed = client.patch('/api/v1/memory/'+mid, json=patch, headers={'Origin': ORIGIN, 'X-CSRF-Token': csrf})
        assert closed.status_code == 200 and closed.json()['status'] == 'closed'
        listed = client.get('/api/v1/campaigns/'+cid+'/memory?status=closed').json()
        assert [item['id'] for item in listed['items']] == [entry['id']]
