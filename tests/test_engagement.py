"""Character engagement lookup: same rule as the `assign` lock, machine callers only."""
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlmodel import Session

from rpg_hub.core.accounts import now
from rpg_hub.core.sessions import SessionParticipant
from test_mcp import ORIGIN, assert_error, call, machine, token
from test_sessions import plan, setup  # noqa: F401

ALICE = 'characters:character/alice'
OTHER = 'characters:character/unknown'


def url(campaign, character=ALICE):
    return '/api/v1/campaigns/'+campaign.id.split('/')[1]+'/character-engagement?character_ref='+character


def engaged(client, campaign, headers, character=ALICE):
    response = client.get(url(campaign, character), headers=headers)
    assert response.status_code == 200, response.text
    return response.json()['engaged']


def join(app, gm, alice, campaign):
    app.state.issuer.rotate()
    app.state.campaigns.assign(alice, campaign.id, ALICE)
    game = plan(app, gm, campaign)
    return game


def test_engagement_follows_session_state_and_ignores_presence_expiry(setup):
    app, (gm, alice, outsider), campaign = setup
    game = join(app, gm, alice, campaign)
    headers = machine(app, gm, campaign, scopes=('hub:read',))
    with TestClient(app, base_url=ORIGIN) as client:
        assert engaged(client, campaign, headers) is False  # planned, nobody present
        app.state.sessions.update(gm, game.id, 1, state='open')
        assert engaged(client, campaign, headers) is False  # open but alice not yet present
        app.state.sessions.presence(alice, game.id, ALICE)
        body = client.get(url(campaign), headers=headers).json()
        assert body == {'campaign_ref': campaign.id, 'character_ref': ALICE, 'engaged': True}
        assert engaged(client, campaign, headers, OTHER) is False  # unknown sheet
        # Presence older than 90 s: /context drops it, the lock (and engagement) survives.
        with Session(app.state.accounts.engine) as db:
            row = db.get(SessionParticipant, (game.id, alice['sub']))
            row.last_seen = now()-timedelta(hours=1); db.add(row); db.commit()
        context = client.get('/api/v1/sessions/'+game.id.split('/')[1]+'/context', headers=headers).json()
        assert context['total'] == 0 and context['participants'] == []
        assert engaged(client, campaign, headers) is True
        app.state.sessions.update(gm, game.id, 2, state='running')
        assert engaged(client, campaign, headers) is True
        app.state.sessions.update(gm, game.id, 3, state='closed')
        assert engaged(client, campaign, headers) is False


def test_excluded_participant_is_not_engaged(setup):
    app, (gm, alice, outsider), campaign = setup
    game = join(app, gm, alice, campaign)
    headers = machine(app, gm, campaign, scopes=('hub:read',))
    app.state.sessions.update(gm, game.id, 1, state='open')
    app.state.sessions.presence(alice, game.id, ALICE)
    with TestClient(app, base_url=ORIGIN) as client:
        assert engaged(client, campaign, headers) is True
        with Session(app.state.accounts.engine) as db:
            row = db.get(SessionParticipant, (game.id, alice['sub']))
            row.active = False; db.add(row); db.commit()
        assert engaged(client, campaign, headers) is False  # inactive participant row
        app.state.sessions.presence(alice, game.id, ALICE)
        assert engaged(client, campaign, headers) is True
        app.state.campaigns.remove(gm, campaign.id, alice['sub'])
        assert engaged(client, campaign, headers) is False


def test_two_campaigns_do_not_leak_and_authorization(setup):
    app, (gm, alice, outsider), campaign = setup
    game = join(app, gm, alice, campaign)
    app.state.sessions.update(gm, game.id, 1, state='open')
    app.state.sessions.presence(alice, game.id, ALICE)
    second = app.state.campaigns.create(gm, {'en': 'Second'}, 'codex:universe/demo', 'dnd5e-srd-5.2.1', 'human')
    second_game = plan(app, gm, second)
    app.state.sessions.update(gm, second_game.id, 1, state='open')
    headers = machine(app, gm, campaign, scopes=('hub:read',))
    headers_second = machine(app, gm, second, scopes=('hub:read',), service='table')
    with TestClient(app, base_url=ORIGIN) as client:
        assert engaged(client, campaign, headers) is True
        assert engaged(client, second, headers_second) is False  # same sheet, other campaign
        # Machine allocated to another campaign only: same 404 as an unknown campaign.
        assert client.get(url(second), headers=headers).status_code == 404
        assert client.get(url(campaign), headers=headers_second).status_code == 404
        # Humans (even members/GM) and anonymous callers are refused or hidden.
        assert client.get(url(campaign), headers=token(app, 'alice')).status_code == 403
        assert client.get(url(campaign), headers=token(app, 'admin')).status_code == 403
        assert client.get(url(campaign)).status_code == 401
        # Missing scope, malformed reference, unknown campaign.
        assert client.get(url(campaign), headers=machine(app, gm, campaign, scopes=('hub:append',), service='codex')).status_code == 403
        assert client.get(url(campaign, 'nope'), headers=headers).status_code == 422
        unknown = '/api/v1/campaigns/00000000-0000-4000-8000-000000000000/character-engagement?character_ref='+ALICE
        assert client.get(unknown, headers=headers).status_code == 404


def test_mcp_tool_matches_rest(setup):
    app, (gm, alice, outsider), campaign = setup
    game = join(app, gm, alice, campaign)
    app.state.sessions.update(gm, game.id, 1, state='open')
    app.state.sessions.presence(alice, game.id, ALICE)
    headers = machine(app, gm, campaign, scopes=('hub:read',))
    cid = campaign.id.split('/')[1]
    with TestClient(app, base_url=ORIGIN) as client:
        result = call(client, 'get_character_engagement', {'ident': cid, 'character_ref': ALICE}, headers)
        assert result['structuredContent'] == client.get(url(campaign), headers=headers).json()
        assert result['structuredContent']['engaged'] is True
        assert call(client, 'get_character_engagement', {'ident': cid, 'character_ref': OTHER}, headers)['structuredContent']['engaged'] is False
        assert_error(call(client, 'get_character_engagement', {'ident': cid, 'character_ref': 'bad'}, headers), 'validation_error')
        assert_error(call(client, 'get_character_engagement', {'ident': cid, 'character_ref': ALICE}, token(app, 'alice')), 'forbidden')
