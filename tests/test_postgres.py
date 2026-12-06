"""Real PostgreSQL tests; schemas are temporary inside a dedicated test database."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import os
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlmodel import Session

from rpg_hub.api.app import create_app
from rpg_hub.config import Settings
from rpg_hub.core.accounts import AccountError, now
from rpg_hub.core.sessions import SessionParticipant
from rpg_hub.identity.issuer import ServiceClient

PASSWORD = 'A-private-long-password'
ORIGIN = 'https://hub.test'


@pytest.fixture
def postgres(tmp_path):
    value = os.environ.get('HUB_TEST_POSTGRES_URL')
    if not value:
        pytest.skip('HUB_TEST_POSTGRES_URL is required for real PostgreSQL validation')
    url = make_url(value)
    if url.drivername != 'postgresql+psycopg':
        raise ValueError('PostgreSQL psycopg test URL required')
    schema = 'hub_test_'+uuid4().hex
    administration = create_engine(url)
    with administration.begin() as db:
        db.execute(text('CREATE SCHEMA '+schema))
    database = url.update_query_dict({'options': '-csearch_path='+schema}).render_as_string(hide_password=False)
    app = None
    try:
        app = create_app(Settings(tmp_path, database, origin=ORIGIN))
        gm = app.state.accounts.bootstrap('admin', PASSWORD)
        alice = app.state.accounts.register('alice', PASSWORD, app.state.accounts.invite(gm.id))
        actors = [{'sub': u.id, 'token_use': 'user', 'scope': ['hub:read', 'hub:append', 'hub:state'], 'campaigns': {}} for u in (gm, alice)]
        campaign = app.state.campaigns.create(actors[0], {'en': 'Campaign'}, 'codex:universe/demo', 'dnd5e-srd-5.2.1', 'human')
        app.state.campaigns.accept(actors[1], app.state.campaigns.invite(actors[0], campaign.id))
        yield app, actors, campaign
    finally:
        if app: app.state.accounts.close()
        with administration.begin() as db:
            db.execute(text('DROP SCHEMA '+schema+' CASCADE'))
        administration.dispose()


def test_postgres_session_versions_and_journal_sequences_visibility_and_replay(postgres):
    app, (gm, alice), campaign = postgres
    game = app.state.sessions.plan(gm, campaign.id, {'en': 'Session', 'fr': 'Séance'}, now())
    def opening(_):
        try: return app.state.sessions.update(gm, game.id, 1, state='open').version
        except AccountError as error: return error.status
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(opening, range(2))) == [2, 409]
    event = str(uuid4())
    def append(_):
        return app.state.journal.append(gm, game.id, event_id=event, type='roll', text='20').id
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert len(set(pool.map(append, range(4)))) == 1
    def unique(_):
        return app.state.journal.append(gm, game.id, event_id=str(uuid4()), type='narration', text='Public').sequence
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sorted(pool.map(unique, range(8))) == list(range(2, 10))
    app.state.journal.append(gm, game.id, event_id=str(uuid4()), type='message', text='GM secret', visibility='gm')
    assert app.state.journal.list(alice, game.id)[1] == 9
    assert 'GM secret' not in app.state.journal.markdown(alice, game.id)
    assert app.state.journal.list(gm, game.id)[1] == 10
    another = app.state.sessions.plan(gm, campaign.id, {'en': 'Other'}, now())
    assert app.state.journal.append(gm, another.id, event_id=event, type='roll', text='20').sequence == 1
    app.state.campaigns.remove(gm, campaign.id, alice['sub'])
    with pytest.raises(AccountError): app.state.journal.list(alice, game.id)
    with TestClient(app, base_url=ORIGIN) as client:
        health = client.get('/healthz').json()
        assert health['status'] == 'ok' and health['service'] == 'rpg-hub' and health['dependencies']['database']['status'] == 'ok'


def test_postgres_account_and_campaign_invitations_are_consumed_once(postgres):
    app, (gm, alice), campaign = postgres
    invitation = app.state.accounts.invite(gm['sub'])
    def registering(index):
        try: return app.state.accounts.register('player'+str(index), PASSWORD, invitation).id
        except AccountError as error: return error.status
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(registering, range(2)))
    assert sum(isinstance(result, str) for result in results) == 1 and results.count(403) == 1
    # Serialized PostgreSQL writes also enforce invitation replay at campaign scope.
    token = app.state.campaigns.invite(gm, campaign.id)
    user = next(result for result in results if isinstance(result, str))
    actor = gm | {'sub': user}
    with ThreadPoolExecutor(max_workers=2) as pool:
        def accept(_):
            try: return app.state.campaigns.accept(actor, token)
            except AccountError as error: return error.status
        results = list(pool.map(accept, range(2)))
    assert results.count(campaign.id) == 1 and results.count(403) == 1


def test_postgres_character_engagement_follows_lock_rule(postgres):
    app, (gm, alice), campaign = postgres
    ref = 'characters:character/alice'
    service = {'sub': 'service/gm-agents', 'token_use': 'service', 'scope': ['hub:read'], 'campaigns': {campaign.id: 'gm'}}
    with Session(app.state.accounts.engine) as db:
        db.add(ServiceClient(service='gm-agents', secret_hash='x', grants={'rpg-hub': ['hub:read']}, campaigns={campaign.id: 'gm'}))
        db.commit()
    app.state.campaigns.assign(alice, campaign.id, ref)
    game = app.state.sessions.plan(gm, campaign.id, {'en': 'S'}, now()+timedelta(days=1))
    engaged = lambda: app.state.campaigns.engagement(service, campaign.id, ref)['engaged']
    assert engaged() is False
    app.state.sessions.update(gm, game.id, 1, state='open')
    app.state.sessions.presence(alice, game.id, ref)
    assert engaged() is True
    with Session(app.state.accounts.engine) as db:
        row = db.get(SessionParticipant, (game.id, alice['sub']))
        row.last_seen = now()-timedelta(hours=1); db.add(row); db.commit()
    assert engaged() is True
    app.state.sessions.update(gm, game.id, 2, state='running')
    app.state.sessions.update(gm, game.id, 3, state='closed')
    assert engaged() is False
