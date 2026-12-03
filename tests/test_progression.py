"""Réglage de progression de la campagne (CDC XP et montée de niveau, XP-1, XP-6) et présence à une séance."""
from fastapi.testclient import TestClient
import pytest

from rpg_hub.core.accounts import AccountError
from test_mcp import ORIGIN, PASSWORD, call, machine
from test_sessions import plan, setup  # noqa: F401

ALICE = 'characters:character/alice'
DEFAULT = {'mode': 'xp', 'absents_included': True, 'hit_points': 'average'}


def login(client, username):
    response = client.post('/api/v1/auth/login', headers={'Origin': ORIGIN}, json={'username': username, 'password': PASSWORD})
    return {'Origin': ORIGIN, 'X-CSRF-Token': response.json()['csrf_token']}


def test_progression_chosen_at_creation_and_changed_between_sessions_only(setup):
    app, (gm, alice, outsider), campaign = setup
    store = app.state.campaigns
    assert store.get(gm, campaign.id).progression_mode == 'xp'
    chosen = store.create(gm, {'en': 'Milestones'}, 'codex:universe/demo', 'dnd5e-srd-5.2.1', 'ai',
                          progression={'mode': 'milestones', 'absents_included': False, 'hit_points': 'roll'})
    assert (chosen.progression_mode, chosen.absents_included, chosen.hit_points_mode) == ('milestones', False, 'roll')
    with pytest.raises(AccountError) as error:
        store.set_progression(alice, campaign.id, DEFAULT, 1)  # joueur : ni hôte ni MJ
    assert error.value.status == 404
    updated = store.set_progression(gm, campaign.id, {**DEFAULT, 'mode': 'milestones'}, 1)
    assert updated.progression_mode == 'milestones' and updated.version == 2
    with pytest.raises(AccountError) as error:
        store.set_progression(gm, campaign.id, DEFAULT, 1)
    assert error.value.status == 409 and error.value.code == 'conflict'
    game = plan(app, gm, campaign)
    app.state.sessions.update(gm, game.id, 1, state='open')
    with pytest.raises(AccountError) as error:  # une séance est ouverte : on attend la fin
        store.set_progression(gm, campaign.id, DEFAULT, 2)
    assert error.value.code == 'session_in_progress' and error.value.status == 409
    app.state.sessions.update(gm, game.id, 2, state='running')
    app.state.sessions.update(gm, game.id, 3, state='closed')
    assert store.set_progression(gm, campaign.id, DEFAULT, 2).progression_mode == 'xp'


def test_routes_project_progression_for_players_and_services(setup):
    app, (gm, alice, outsider), campaign = setup
    ident = campaign.id.split('/')[1]
    app.state.issuer.rotate()
    with TestClient(app, base_url=ORIGIN) as client:
        headers = login(client, 'admin')
        created = client.post('/api/v1/campaigns', headers=headers, json={
            'names': {'fr': 'Jalons'}, 'universe_ref': 'codex:universe/demo', 'edition_id': 'dnd5e-srd-5.2.1',
            'progression': {'mode': 'milestones', 'absents_included': True, 'hit_points': 'roll'}})
        assert created.status_code == 201, created.text
        assert created.json()['progression'] == {'mode': 'milestones', 'absents_included': True, 'hit_points': 'roll'}
        assert client.post('/api/v1/campaigns', headers=headers, json={
            'names': {'fr': 'X'}, 'universe_ref': 'codex:universe/demo', 'edition_id': 'dnd5e-srd-5.2.1',
            'progression': {'mode': 'roleplay'}}).status_code == 422
        response = client.put(f'/api/v1/campaigns/{ident}/progression', headers=headers,
                              json={'mode': 'xp', 'absents_included': False, 'hit_points': 'average', 'expected_version': 1})
        assert response.status_code == 200, response.text
        assert response.json()['progression'] == {'mode': 'xp', 'absents_included': False, 'hit_points': 'average'}
        assert client.put(f'/api/v1/campaigns/{ident}/progression', json={**DEFAULT, 'expected_version': 2}).status_code in (401, 403)
        service = machine(app, gm, campaign, scopes=('hub:read',), service='characters')
        read = client.get(f'/api/v1/campaigns/{ident}', headers=service).json()
        assert read['progression'] == {'mode': 'xp', 'absents_included': False, 'hit_points': 'average'}
        mcp = call(client, 'get_campaign', {'ident': ident}, service)
        assert mcp['structuredContent']['progression'] == read['progression']
        player = login(client, 'alice')
        assert client.get(f'/api/v1/campaigns/{ident}', headers=player).json()['progression']['mode'] == 'xp'
        assert client.put(f'/api/v1/campaigns/{ident}/progression', headers=player,
                          json={**DEFAULT, 'expected_version': 2}).status_code == 404


def test_attendance_lists_characters_present_at_a_session(setup):
    app, (gm, alice, outsider), campaign = setup
    app.state.issuer.rotate()
    app.state.campaigns.assign(alice, campaign.id, ALICE)
    game = plan(app, gm, campaign)
    app.state.sessions.update(gm, game.id, 1, state='open')
    app.state.sessions.presence(alice, game.id, ALICE)
    app.state.sessions.update(gm, game.id, 2, state='running')
    app.state.sessions.update(gm, game.id, 3, state='closed')
    url = '/api/v1/sessions/'+game.id.split('/')[1]+'/attendance'
    with TestClient(app, base_url=ORIGIN) as client:
        service = machine(app, gm, campaign, scopes=('hub:read',), service='characters')
        body = client.get(url, headers=service).json()
        assert body == {'session_ref': game.id, 'campaign_ref': campaign.id, 'state': 'closed', 'character_refs': [ALICE]}
        assert client.get(url, headers=login(client, 'admin')).json()['character_refs'] == [ALICE]
        assert client.get(url, headers=login(client, 'alice')).status_code == 404  # réservé au MJ et aux services
