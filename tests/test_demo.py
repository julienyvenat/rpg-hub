"""Démo en deux clics (CDC « Parcours jusqu'à la première séance », lot 4 ; PRS-6, PRS-7).

« Essayer une démo » puis un personnage prêt : le hub sème l'univers de démo du codex, crée la partie au nom du compte
système « MJ de la démo », assoit le débutant comme joueur et lance la séance avec le MJ IA. Le contexte de séance dit
`demo: true`, ce qui autorise gm-agents à la jouer avec le faux fournisseur, sans clé.
"""
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
import pytest
from sqlmodel import Session, select

from rpg_hub.api.app import create_app
from rpg_hub.config import Settings
from rpg_hub.core.accounts import AccountError, User
from rpg_hub.core.campaigns import Campaign, Membership
from rpg_hub.core.demo import DEMO_HOST
from rpg_hub.core.sessions import GameSession, SessionParticipant

ORIGIN = 'https://hub.test'
PASSWORD = 'A-private-long-password'
PACKAGE = {
    'version': 1,
    'universe': {'id': 'universe/cote-des-brumes', 'edition_id': 'dnd5e-srd-5.2.1',
                 'name': {'fr': 'La Côte des Brumes', 'en': 'The Mist Coast'}, 'description': {'fr': 'Baie.', 'en': 'Bay.'}},
    'scenario': 'scenario/phare-des-brumes',
    'entities': [{'id': 'scenario/phare-des-brumes', 'type': 'scenario',
                  'name': {'fr': 'Le Phare des Brumes', 'en': 'The Mist Lighthouse'}}],
    'passages': [],
    'characters': [
        {'id': 'guerriere-naine', 'name': 'Brunhild', 'label': {'fr': 'Guerrière naine', 'en': 'Dwarf fighter'},
         'pitch': {'fr': 'Solide.', 'en': 'Sturdy.'},
         'build': {'class_ref': 'class/fighter', 'species_ref': 'species/dwarf', 'background_ref': 'background/soldier'}},
        {'id': 'clerc-elfe', 'name': 'Liraël', 'label': {'fr': 'Clerc elfe', 'en': 'Elf cleric'},
         'pitch': {'fr': 'Soigne.', 'en': 'Heals.'},
         'build': {'class_ref': 'class/cleric', 'species_ref': 'species/elf', 'background_ref': 'background/acolyte'}}]}


class Dependencies:
    def universe(self, *args): pass
    def character(self, *args): pass


class FakePlatform:
    """Codex, characters et table simulés ; enregistre les appels du hub."""

    def __init__(self):
        self.calls, self.universes, self.sheets, self.table = [], {}, {}, {}
        self.origins = {'table': 'https://table.test', 'characters': 'https://characters.test'}

    def demo_package(self, user, rid):
        self.calls.append(('package', user))
        return PACKAGE

    def seed_demo(self, user, slug, package, rid):
        self.calls.append(('seed', user, slug))
        self.universes.setdefault(slug, user)

    def create_demo_pregen(self, user, campaign, character, rid):
        ident = f'character/00000000-0000-4000-8000-{len(self.sheets):012d}'
        self.sheets[ident] = {'id': ident, 'owner_sub': user, 'edition_id': campaign.edition_id, 'campaign_ref': campaign.id,
                              'version': 1, 'name': character['name']}
        self.calls.append(('pregen', user, character['build']['class_ref'], campaign.id))
        return 'characters:' + ident

    def character(self, user, ref, rid):
        return self.sheets[ref.removeprefix('characters:')]

    def characters(self, user, rid):
        return [s for s in self.sheets.values() if s['owner_sub'] == user]

    def sheet_mode(self, campaign, rid):
        return 'rules'

    def scenario(self, user, campaign, scenario_ref, rid, lang='fr'):
        return {'data': {}}  # sans prêts-à-jouer joints : la liste fixe du hub (R-5)

    def tvs(self, user, session_id, rid):
        return []

    def grant_services(self, campaign_id):
        self.calls.append(('grant', campaign_id))

    def bind_universe(self, user, universe_ref, campaign_id, rid, version_from):
        self.calls.append(('bind', user, universe_ref, campaign_id))

    def prepare(self, user, session_id, lang, rid, settings=None):
        self.calls.append(('prepare', user, session_id))
        self.table = {'status': 'ready', 'table_ready': True, 'ai_gm': 'connected', 'error_code': None, 'roster': []}
        return self.table


@pytest.fixture
def hub(tmp_path):
    platform = FakePlatform()
    app = create_app(Settings(tmp_path, 'sqlite:///' + str(tmp_path / 'hub.sqlite'), origin=ORIGIN),
                     dependencies=Dependencies(), platform=platform)
    accounts = app.state.accounts
    host = accounts.bootstrap('hote', PASSWORD)
    for name in ('alice', 'bob'):
        accounts.register(name, PASSWORD, accounts.invite(host.id))
    yield app, platform
    accounts.close()


def login(client, name):
    response = client.post('/api/v1/auth/login', headers={'Origin': ORIGIN}, json={'username': name, 'password': PASSWORD})
    assert response.status_code == 200
    return {'Origin': ORIGIN, 'X-CSRF-Token': response.json()['csrf_token']}


def context(client, session_id):
    response = client.get(f"/api/v1/sessions/{session_id.removeprefix('session/')}/context")
    assert response.status_code == 200, response.text
    return response.json()


def test_demo_starts_in_two_clicks_as_a_player_of_the_demo_host(hub):
    app, platform = hub
    with TestClient(app, base_url=ORIGIN) as client:
        h = login(client, 'alice')
        # Premier clic : « Essayer une démo » affiche les personnages prêts du paquet du codex.
        page = client.get('/api/v1/demo', params={'lang': 'fr'})
        assert page.status_code == 200, page.text
        assert page.json() == {'scenario': {'id': 'codex:scenario/phare-des-brumes', 'name': 'Le Phare des Brumes'},
                               'characters': [{'id': 'guerriere-naine', 'name': 'Brunhild', 'label': 'Guerrière naine',
                                               'pitch': 'Solide.'},
                                              {'id': 'clerc-elfe', 'name': 'Liraël', 'label': 'Clerc elfe',
                                               'pitch': 'Soigne.'}]}
        assert client.post('/api/v1/demo', json={'character': 'clerc-elfe'}).status_code == 403  # CSRF
        # Second clic : le personnage choisi, et la table s'ouvre.
        started = client.post('/api/v1/demo', headers=h, json={'character': 'clerc-elfe', 'lang': 'fr'})
        assert started.status_code == 201, started.text
        game = started.json()
        session_id = game['session_id']
        assert game['table_url'] == 'https://table.test/sessions/' + session_id.removeprefix('session/')
        with Session(app.state.accounts.engine) as db:
            demo_host = db.exec(select(User).where(User.username == DEMO_HOST)).one()
            alice = db.exec(select(User).where(User.username == 'alice')).one()
            row = db.get(GameSession, session_id)
            campaign = db.get(Campaign, row.campaign_id)
            assert row.state == 'running' and campaign.gm_type == 'ai' and campaign.owner_id == demo_host.id
            assert db.get(Membership, (campaign.id, demo_host.id)).role == 'gm'
            player = db.get(Membership, (campaign.id, alice.id))
            assert player.role == 'player' and player.character_ref.startswith('characters:character/')
        slug = campaign.universe_ref.removeprefix('codex:universe/')
        assert slug.startswith('demo-') and platform.universes == {slug: demo_host.id}  # univers du MJ de la démo
        assert ('pregen', alice.id, 'class/cleric', campaign.id) in platform.calls  # fiche du joueur, dans la démo
        assert ('prepare', demo_host.id, session_id) in platform.calls
        ctx = context(client, session_id)
        assert ctx['demo'] is True and ctx['gm_type'] == 'ai' and ctx['scenario_ref'] == 'codex:scenario/phare-des-brumes'
        assert [p['user_id'] for p in ctx['participants']] == [alice.id]


def test_demo_resumes_and_each_beginner_gets_their_own(hub):
    app, platform = hub
    with TestClient(app, base_url=ORIGIN) as client:
        h = login(client, 'alice')
        first = client.post('/api/v1/demo', headers=h, json={'character': 'guerriere-naine'}).json()
        again = client.post('/api/v1/demo', headers=h, json={'character': 'clerc-elfe'})
        assert again.status_code == 201 and again.json()['session_id'] == first['session_id']  # démo en cours reprise
        assert [c for c in platform.calls if c[0] == 'pregen'][1:] == []
        h = login(client, 'bob')
        other = client.post('/api/v1/demo', headers=h, json={'character': 'guerriere-naine'}).json()
        assert other['session_id'] != first['session_id']
        assert len(platform.universes) == 1  # même paquet : même univers de démo, semé une fois par version
        assert client.get(f"/api/v1/games/{first['session_id'].removeprefix('session/')}/seat").status_code == 404


def test_demo_resumes_after_the_player_was_away(hub):
    """Le débutant revient à sa démo plus de 90 s après l'avoir quittée : son second clic le rend présent (YVE-290)."""
    app, platform = hub
    with TestClient(app, base_url=ORIGIN) as client:
        h = login(client, 'alice')
        first = client.post('/api/v1/demo', headers=h, json={'character': 'guerriere-naine'}).json()
        with Session(app.state.accounts.engine) as db:
            for participant in db.exec(select(SessionParticipant)):
                participant.last_seen = datetime.now(timezone.utc) - timedelta(minutes=4)
                db.add(participant)
            db.commit()
        again = client.post('/api/v1/demo', headers=h, json={'character': 'guerriere-naine'})
        assert again.status_code == 201, again.text
        assert again.json()['session_id'] == first['session_id']


def test_real_games_are_not_demos_and_the_demo_host_cannot_sign_in(hub):
    app, platform = hub
    with TestClient(app, base_url=ORIGIN) as client:
        h = login(client, 'hote')
        launched = client.post('/api/v1/games', headers=h, json={
            'universe_ref': 'codex:universe/phare', 'edition_id': 'dnd5e-srd-5.2.1', 'gm_type': 'ai',
            'scenario': {'id': 'codex:scenario/phare-des-brumes', 'name': 'Le Phare des Brumes'}})
        assert launched.status_code == 201, launched.text
        assert context(client, launched.json()['session_id'])['demo'] is False  # même scénario : pas une démo
        login(client, 'alice')
        client.post('/api/v1/demo', headers=login(client, 'alice'), json={'character': 'guerriere-naine'})
        assert client.post('/api/v1/auth/login', headers={'Origin': ORIGIN},
                           json={'username': DEMO_HOST, 'password': PASSWORD}).status_code in (401, 422)


def test_unknown_character_is_refused(hub):
    app, platform = hub
    with TestClient(app, base_url=ORIGIN) as client:
        h = login(client, 'alice')
        response = client.post('/api/v1/demo', headers=h, json={'character': 'barde-gnome'})
        assert response.status_code == 422 and 'invalid_character' in response.text, response.text
        assert not [c for c in platform.calls if c[0] in ('seed', 'pregen')]
