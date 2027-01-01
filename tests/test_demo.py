"""Démo en deux clics (CDC « Parcours jusqu'à la première séance », lot 4 ; PRS-6, PRS-7).

« Essayer une démo » puis un personnage prêt : le hub sème l'univers de démo du codex, crée la partie au nom du compte
système « MJ de la démo », assoit le débutant comme joueur et lance la séance avec le MJ IA. Le contexte de séance dit
`demo: true`, ce qui autorise gm-agents à la jouer avec le faux fournisseur, sans clé.
"""
from datetime import datetime, timedelta, timezone
import threading
import time

from fastapi.testclient import TestClient
import pytest
from sqlmodel import Session, select

from rpg_hub.api.app import create_app
from rpg_hub.config import Settings
from rpg_hub.core.accounts import AccountError, User
from rpg_hub.core.campaigns import Campaign, Membership
from rpg_hub.core.demo import DEMO_HOST, DemoUniverse
from rpg_hub.core.platform import Platform
from rpg_hub.core.sessions import GameSession, SessionParticipant

ORIGIN = 'https://hub.test'
PASSWORD = 'A-private-long-password'
PACKAGE = {
    'version': 1,
    'universe': {'id': 'universe/cote-des-brumes', 'edition_id': 'dnd5e-srd-5.2.1',
                 'name': {'fr': 'La Côte des Brumes', 'en': 'The Mist Coast'}, 'description': {'fr': 'Baie.', 'en': 'Bay.'}},
    'scenario': 'scenario/phare-des-brumes',
    'entities': [{'id': 'scenario/phare-des-brumes', 'type': 'scenario',
                  'name': {'fr': 'Le Phare des Brumes', 'en': 'The Mist Lighthouse'}}]
                + [{'id': f'npc/figurant-{n}', 'type': 'npc', 'name': {'fr': f'Figurant {n}', 'en': f'Extra {n}'}}
                   for n in range(14)],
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
        self.codex = {}  # slug -> ids des entités du codex simulé ; `posts` : chaque écriture reçue (univers ou entité)
        self.posts, self.fail_post, self.down, self.gate, self.stale_get = [], None, False, None, False
        self.refused, self.gets = False, []  # codex qui refuse les écritures (403/404) ; chaque lecture reçue
        self.origins = {'table': 'https://table.test', 'characters': 'https://characters.test'}

    def demo_package(self, user, rid):
        self.calls.append(('package', user))
        if self.down:
            raise AccountError('dependency_unavailable', 503)
        return PACKAGE

    def seed_demo(self, user, slug, package, rid):
        self.calls.append(('seed', user, slug))
        Platform.seed_demo(self, user, slug, package, rid)  # le vrai semis, contre le codex simulé de `call`

    def call(self, service, method, path, user, rid, *, body=None, accept=(), **options):
        """Transport simulé du codex : compte les écritures, refuse en 409 ce qui existe déjà."""
        assert service == 'codex'
        if self.down:
            raise AccountError('dependency_unavailable', 503)
        if method == 'GET':
            self.gets.append(path)
            return {} if path.rsplit('/', 1)[-1] in self.codex and not self.stale_get else None
        if self.refused:
            raise AccountError('dependency_refused', 409)
        if self.gate is not None:
            self.gate.wait(10)
        self.posts.append((method, path))
        if self.fail_post is not None and len(self.posts) == self.fail_post:
            raise AccountError('dependency_unavailable', 503)
        if path == '/api/v1/universes':
            slug = body['id'].removeprefix('universe/')
            existing = slug in self.codex
            self.codex.setdefault(slug, set())
            self.universes.setdefault(slug, user)
        else:
            entities = self.codex[path.split('/')[4]]
            existing = body['id'] in entities
            entities.add(body['id'])
        if existing:
            if 409 in accept:
                return None
            raise AccountError('dependency_refused', 409)
        return {}

    def universe_present(self, user, slug, rid):
        return Platform.universe_present(self, user, slug, rid)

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
    yield from build(tmp_path)


def build(tmp_path, **settings):
    platform = FakePlatform()
    app = create_app(Settings(tmp_path, 'sqlite:///' + str(tmp_path / 'hub.sqlite'), origin=ORIGIN, **settings),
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


def wait_for(condition, seconds=10):
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, 'condition jamais remplie'
        time.sleep(0.02)


def noted(app):
    with Session(app.state.accounts.engine) as db:
        return [row.slug for row in db.exec(select(DemoUniverse))]


def test_start_after_preparation_posts_nothing_to_the_codex(hub):
    """YVE-549, critère 1 : l'univers est semé avant le clic, le clic n'écrit plus rien dans le codex."""
    app, platform = hub
    app.state.demo.prepare('00000000-0000-4000-8000-000000000001')
    assert len(platform.posts) == 1 + len(PACKAGE['entities']) and len(noted(app)) == 1
    before = list(platform.posts)
    with TestClient(app, base_url=ORIGIN) as client:
        for name in ('alice', 'bob'):
            started = client.post('/api/v1/demo', headers=login(client, name), json={'character': 'guerriere-naine'})
            assert started.status_code == 201, started.text
    assert platform.posts == before
    assert [c[0] for c in platform.calls].count('seed') == 1


def test_click_without_preparation_seeds_once_and_notes_it(hub):
    app, platform = hub
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.post('/api/v1/demo', headers=login(client, 'alice'), json={'character': 'clerc-elfe'}).status_code == 201
        assert len(platform.posts) == 1 + len(PACKAGE['entities']) and len(noted(app)) == 1
        assert client.post('/api/v1/demo', headers=login(client, 'bob'), json={'character': 'clerc-elfe'}).status_code == 201
    assert len(platform.posts) == 1 + len(PACKAGE['entities'])  # le second débutant ne sème rien


def test_hub_prepares_the_demo_at_startup_and_retries_while_the_codex_is_down(tmp_path):
    """YVE-549, critère 2 : le hub démarre codex arrêté, réessaie, puis sème sans aucune requête d'utilisateur."""
    app, platform = next(build(tmp_path, demo_prepare=True))
    platform.down = True
    app.state.demo.retry_seconds = 0.01
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.get('/api/v1/auth/me', params={'optional': 'true'}).status_code == 200  # démarré malgré tout
        wait_for(lambda: [c[0] for c in platform.calls].count('package') >= 3)
        assert noted(app) == [] and platform.posts == []
        platform.down = False
        wait_for(lambda: len(noted(app)) == 1)
    assert len(platform.posts) == 1 + len(PACKAGE['entities'])
    app.state.accounts.close()


def test_hub_prepares_the_demo_at_startup_with_a_reachable_codex(tmp_path):
    app, platform = next(build(tmp_path, demo_prepare=True))
    with TestClient(app, base_url=ORIGIN):
        wait_for(lambda: len(noted(app)) == 1)
    assert [c[0] for c in platform.calls if c[0] in ('package', 'pregen')] == ['package']  # personne n'a cliqué
    app.state.accounts.close()


def test_interrupted_preparation_is_not_noted_and_the_next_click_finishes_it(hub):
    """YVE-549, critère 3 : échec au 10e POST, rien n'est noté ; le clic suivant complète l'univers."""
    app, platform = hub
    platform.fail_post = 10
    with pytest.raises(AccountError):
        app.state.demo.prepare('00000000-0000-4000-8000-000000000002')
    assert len(platform.posts) == 10 and noted(app) == []
    with TestClient(app, base_url=ORIGIN) as client:
        started = client.post('/api/v1/demo', headers=login(client, 'alice'), json={'character': 'guerriere-naine'})
        assert started.status_code == 201, started.text
    (slug,) = noted(app)
    assert platform.codex[slug] == {e['id'] for e in PACKAGE['entities']}


def test_demo_page_prepares_in_the_background_without_making_the_page_wait(hub):
    app, platform = hub
    platform.gate = threading.Event()
    with TestClient(app, base_url=ORIGIN) as client:
        login(client, 'alice')
        begun = time.monotonic()
        assert client.get('/api/v1/demo', params={'lang': 'fr'}).status_code == 200
        assert time.monotonic() - begun < 5 and noted(app) == []  # la page n'a pas attendu le semis
        platform.gate.set()
        wait_for(lambda: len(noted(app)) == 1)
        seeds = [c[0] for c in platform.calls].count('seed')
        assert client.get('/api/v1/demo', params={'lang': 'fr'}).status_code == 200
        time.sleep(0.2)
        assert [c[0] for c in platform.calls].count('seed') == seeds  # univers complet : plus rien à préparer


def test_two_simultaneous_preparations_do_not_break_each_other(hub):
    """Démarrage et clic en même temps : le 409 de l'univers ou d'une entité déjà créés est accepté."""
    app, platform = hub
    app.state.demo.prepare('00000000-0000-4000-8000-000000000003')
    platform.stale_get = True  # l'autre préparation a lu « univers absent » avant que la première l'ait créé
    app.state.demo.prepare('00000000-0000-4000-8000-000000000004')
    assert len(noted(app)) == 1


def test_universe_created_by_the_other_preparation_is_accepted_by_the_codex_409(hub):
    """YVE-551, critère 1 : la seconde préparation lit encore 404, le POST d'univers rend 409 : accepté, pas une erreur."""
    app, platform = hub
    host = app.state.demo.host()
    platform.seed_demo(host, 'demo-x', PACKAGE, 'r1')
    platform.stale_get = True
    platform.seed_demo(host, 'demo-x', PACKAGE, 'r2')
    assert platform.codex['demo-x'] == {e['id'] for e in PACKAGE['entities']}


def test_note_of_a_universe_missing_from_the_codex_is_erased_and_the_seeding_redone(hub):
    """YVE-551, critère 2 : codex restauré sans son volume, base du hub gardée."""
    app, platform = hub
    app.state.demo.prepare('00000000-0000-4000-8000-000000000005')
    (slug,) = noted(app)
    platform.codex.clear()
    platform.posts.clear()
    app.state.demo.prepare('00000000-0000-4000-8000-000000000006')
    assert noted(app) == [slug] and platform.codex[slug] == {e['id'] for e in PACKAGE['entities']}
    assert len(platform.posts) == 1 + len(PACKAGE['entities'])
    platform.gets.clear()
    with TestClient(app, base_url=ORIGIN) as client:  # le clic ne vérifie rien de plus
        assert client.post('/api/v1/demo', headers=login(client, 'alice'), json={'character': 'clerc-elfe'}).status_code == 201
    assert platform.gets == []


def test_refused_preparation_stops_and_warns_once_until_the_next_demo_page(tmp_path, caplog):
    """YVE-551, critère 3 : le codex refuse (403/404) : pas de réessai toutes les 5 s, un seul avertissement."""
    app, platform = next(build(tmp_path))
    platform.refused = True
    demo = app.state.demo
    demo.retry_seconds = 0.01
    caplog.set_level('WARNING', logger='rpg.hub')
    demo.prepare_later(retry=True)
    wait_for(lambda: not demo.preparing.locked())
    time.sleep(0.2)
    packages = lambda: [c[0] for c in platform.calls].count('package')
    assert packages() == 1 and len([r for r in caplog.records if 'not prepared' in r.message]) == 1
    with TestClient(app, base_url=ORIGIN) as client:  # la page de démo relance une tentative
        login(client, 'alice')
        client.get('/api/v1/demo', params={'lang': 'fr'})
        wait_for(lambda: packages() == 3 and not demo.preparing.locked())  # page + nouvel essai
    app.state.accounts.close()


def test_unavailable_codex_is_retried_but_warned_once_per_change_of_state(tmp_path, caplog):
    app, platform = next(build(tmp_path))
    platform.down = True
    demo = app.state.demo
    demo.retry_seconds = 0.01
    caplog.set_level('WARNING', logger='rpg.hub')
    demo.prepare_later(retry=True)
    wait_for(lambda: [c[0] for c in platform.calls].count('package') >= 5)
    demo.stop()
    wait_for(lambda: not demo.preparing.locked())
    assert len([r for r in caplog.records if 'not prepared' in r.message]) == 1
    app.state.accounts.close()
