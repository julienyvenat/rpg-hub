"""Parcours jusqu'à la première séance, lot 3 (PRS-1 à PRS-5) : assistant « Préparer ta première partie » de l'hôte.

Services voisins simulés comme dans test_games.py ; on vérifie les règles du hub : progression enregistrée et reprise,
démo masquée sans scénario de démo, lien d'invitation, barre de progression (comptes, personnages, fournisseur),
lancement complet ou avec les présents.
"""
from fastapi.testclient import TestClient
import pytest
from sqlmodel import Session

from rpg_hub.api.app import create_app
from rpg_hub.config import Settings
from rpg_hub.core.sessions import GameSession
from tests.test_games import FakePlatform, Dependencies, ORIGIN, PASSWORD, UNIVERSE, login

DEMO_UNIVERSE = 'codex:universe/demo-recette'
DEMO_SCENARIO = 'codex:scenario/demo-30-minutes'
EDITION = 'dnd5e-srd-5.2.1'


class DemoPlatform(FakePlatform):
    """Le codex expose en plus l'univers et le scénario de démo (lot 0)."""

    def universes(self, user, rid):
        return super().universes(user, rid) + [{'id': DEMO_UNIVERSE, 'name': 'Démo', 'edition_id': EDITION}]

    def scenarios(self, user, universe_ref, rid):
        if universe_ref == DEMO_UNIVERSE:
            return [{'id': DEMO_SCENARIO, 'name': 'La démo de 30 minutes', 'summary': None}]
        return super().scenarios(user, universe_ref, rid)


def build(tmp_path, platform, **settings):
    app = create_app(Settings(tmp_path, 'sqlite:///' + str(tmp_path / 'hub.sqlite'), origin=ORIGIN, **settings),
                     dependencies=Dependencies(), platform=platform)
    accounts = app.state.accounts
    host = accounts.bootstrap('admin', PASSWORD)
    for name in ('nouvel-hote', 'alice', 'bob', 'carol', 'dave'):
        accounts.register(name, PASSWORD, accounts.invite(host.id))
    return app


@pytest.fixture
def hub(tmp_path):
    platform = FakePlatform()
    app = build(tmp_path, platform)
    yield app, platform
    app.state.accounts.close()


def choose_universe(client, headers, **extra):
    body = {'step': 'gm', 'universe_source': 'existing', 'universe_ref': UNIVERSE, 'edition_id': EDITION,
            'scenario': {'id': 'codex:scenario/brumes', 'name': 'Les Brumes'}} | extra
    response = client.put('/api/v1/onboarding', json=body, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def seat_player(app, platform, name, game):
    """Un invité : lien, compte (déjà créé), puis personnage prêt à jouer avec la création guidée."""
    client = TestClient(app, base_url=ORIGIN)
    headers = login(client, name)
    token = game['game']['join_url'].rsplit('/', 1)[1]
    assert client.post('/api/v1/join', json={'token': token}, headers=headers).status_code == 200
    return client, headers


def test_registration_opens_the_assistant_and_progress_survives_leaving_it(hub):
    app, _ = hub
    with TestClient(app, base_url=ORIGIN) as client:
        # PRS-1 : le compte créé par l'inscription ouvre l'assistant, à l'étape « univers et scénario ».
        admin = TestClient(app, base_url=ORIGIN)
        invitation = admin.post('/api/v1/admin/account-invitations', headers=login(admin, 'admin')).json()['token']
        assert client.post('/api/v1/auth/register', headers={'Origin': ORIGIN}, json={
            'username': 'recrue', 'password': PASSWORD, 'invitation': invitation}).status_code == 201
        login(client, 'recrue')
        first = client.get('/api/v1/onboarding').json()
        assert first['status'] == 'active' and first['step'] == 'universe' and first['session_id'] is None
        # Un compte existant (créé hors inscription) n'a pas d'assistant avant de le demander.
        other = TestClient(app, base_url=ORIGIN)
        oh = login(other, 'alice')
        assert other.get('/api/v1/onboarding').json()['status'] == 'none'
        started = other.post('/api/v1/onboarding', headers=oh)
        assert started.status_code == 200 and started.json()['status'] == 'active'
        assert other.post('/api/v1/onboarding', headers=oh).json()['step'] == 'universe'  # idempotent
        # L'hôte quitte après le choix de l'univers : la progression est côté hub, un autre navigateur la retrouve.
        host = TestClient(app, base_url=ORIGIN)
        hh = login(host, 'nouvel-hote')
        assert host.post('/api/v1/onboarding', headers=hh).json()['step'] == 'universe'
        view = choose_universe(host, hh)
        assert view['step'] == 'gm' and view['universe_ref'] == UNIVERSE and view['scenario']['name'] == 'Les Brumes'
        elsewhere = TestClient(app, base_url=ORIGIN)
        login(elsewhere, 'nouvel-hote')
        resumed = elsewhere.get('/api/v1/onboarding').json()
        assert resumed['status'] == 'active' and resumed['step'] == 'gm'
        assert resumed['universe_ref'] == UNIVERSE and resumed['edition_id'] == EDITION and resumed['game'] is None


def test_choices_are_validated_and_need_the_csrf_header(hub):
    app, _ = hub
    with TestClient(app, base_url=ORIGIN) as client:
        headers = login(client, 'nouvel-hote')
        client.post('/api/v1/onboarding', headers=headers)
        assert client.put('/api/v1/onboarding', json={'step': 'gm'}).status_code == 403  # CSRF
        for bad in ({'step': 'lancer'}, {'universe_ref': 'universe/x'}, {'gm_type': 'robot'}, {'expected_players': 0},
                    {'ai': {'mode': 'gratuit'}}, {'universe_source': 'chat'}):
            assert client.put('/api/v1/onboarding', json=bad, headers=headers).status_code == 422, bad
        # On ne saute pas à « invitations » sans partie créée.
        assert client.put('/api/v1/onboarding', json={'step': 'invites'}, headers=headers).status_code == 409
        # La partie ne se crée pas tant que l'univers et le MJ ne sont pas choisis.
        assert client.post('/api/v1/onboarding/game', headers=headers).status_code == 409


def test_demo_is_offered_only_when_the_demo_scenario_exists(tmp_path):
    # PRS-2 : sans scénario de démo dans le codex, l'option est masquée et refusée.
    plain = FakePlatform()
    app = build(tmp_path / 'a', plain, demo_universe_ref=DEMO_UNIVERSE, demo_scenario_ref=DEMO_SCENARIO)
    with TestClient(app, base_url=ORIGIN) as client:
        headers = login(client, 'nouvel-hote')
        assert client.post('/api/v1/onboarding', headers=headers).json()['demo'] is None
        refused = client.put('/api/v1/onboarding', json={'universe_source': 'demo'}, headers=headers)
        assert refused.status_code == 409
    app.state.accounts.close()
    # Avec le scénario de démo, l'option apparaît et choisit l'univers, l'édition et le scénario de la démo.
    app = build(tmp_path / 'b', DemoPlatform(), demo_universe_ref=DEMO_UNIVERSE, demo_scenario_ref=DEMO_SCENARIO)
    with TestClient(app, base_url=ORIGIN) as client:
        headers = login(client, 'nouvel-hote')
        view = client.post('/api/v1/onboarding', headers=headers).json()
        assert view['demo'] == {'universe_ref': DEMO_UNIVERSE, 'edition_id': EDITION,
                                'scenario': {'id': DEMO_SCENARIO, 'name': 'La démo de 30 minutes'}}
        chosen = client.put('/api/v1/onboarding', json={'universe_source': 'demo', 'step': 'gm'}, headers=headers).json()
        assert (chosen['universe_ref'], chosen['edition_id'], chosen['scenario']['id']) == (
            DEMO_UNIVERSE, EDITION, DEMO_SCENARIO)
    # Pas de scénario de démo configuré : masquée aussi, même si le codex en a un.
    app.state.accounts.close()
    app = build(tmp_path / 'c', DemoPlatform())
    with TestClient(app, base_url=ORIGIN) as client:
        headers = login(client, 'nouvel-hote')
        assert client.post('/api/v1/onboarding', headers=headers).json()['demo'] is None
    app.state.accounts.close()


def test_game_creation_invitation_link_and_progress_bar(hub):
    app, platform = hub
    with TestClient(app, base_url=ORIGIN) as host:
        hh = login(host, 'nouvel-hote')
        host.post('/api/v1/onboarding', headers=hh)
        choose_universe(host, hh)
        step = host.put('/api/v1/onboarding', headers=hh, json={'step': 'invites', 'gm_type': 'human',
                                                                  'expected_players': 4})
        # La partie n'existe pas encore : on ne passe à « invitations » qu'en la créant.
        assert step.status_code == 409
        host.put('/api/v1/onboarding', headers=hh, json={'step': 'gm', 'gm_type': 'human', 'expected_players': 4})
        created = host.post('/api/v1/onboarding/game', headers=hh)
        assert created.status_code == 200, created.text
        view = created.json()
        assert view['step'] == 'invites' and view['session_id'] and view['game']['gm_type'] == 'human'
        assert view['game']['join_url'].startswith(ORIGIN + '/join/')  # PRS-4 : lien d'invitation
        assert host.post('/api/v1/onboarding/game', headers=hh).json()['session_id'] == view['session_id']  # idempotent
        assert [c[0] for c in platform.calls].count('grant') == 1
        assert view['game']['progress'] == {
            'accounts': {'done': 0, 'expected': 4}, 'characters': {'done': 0, 'expected': 4}, 'present': 0,
            'provider': {'required': False, 'accepted': True}, 'all_ready': False, 'can_launch': False}
        # Les choix ne bougent plus une fois la partie créée.
        assert host.put('/api/v1/onboarding', headers=hh, json={'gm_type': 'ai'}).status_code == 409
        # Quatre invités : compte, lien, puis personnage. « 3 joueurs sur 4 ont leur personnage ».
        players = [seat_player(app, platform, name, view) for name in ('alice', 'bob', 'carol', 'dave')]
        assert host.get('/api/v1/onboarding').json()['game']['progress']['accounts'] == {'done': 4, 'expected': 4}
        for client, headers in players[:3]:
            ident = view['session_id'].removeprefix('session/')
            done = client.put(f'/api/v1/games/{ident}/seat', json={'pregen': 'guerriere-naine'}, headers=headers)
            assert done.status_code == 200
        progress = host.get('/api/v1/onboarding').json()['game']['progress']
        assert progress['characters'] == {'done': 3, 'expected': 4} and progress['present'] == 3
        assert progress['all_ready'] is False and progress['can_launch'] is True
        # Chaque joueur voit sa part et celle du groupe (PRS-5).
        mine = players[3][0].get(f"/api/v1/games/{view['session_id'].removeprefix('session/')}/seat").json()
        assert mine['status'] == 'joining' and mine['progress']['characters'] == {'done': 3, 'expected': 4}


def test_launch_with_everyone_or_with_those_present(hub):
    app, platform = hub
    with TestClient(app, base_url=ORIGIN) as host:
        hh = login(host, 'nouvel-hote')
        host.post('/api/v1/onboarding', headers=hh)
        choose_universe(host, hh)
        host.put('/api/v1/onboarding', headers=hh, json={'step': 'gm', 'gm_type': 'human', 'expected_players': 2})
        view = host.post('/api/v1/onboarding/game', headers=hh).json()
        ident = view['session_id'].removeprefix('session/')
        # Personne de prêt : rien à lancer, même « quand même ».
        assert host.post('/api/v1/onboarding/launch', json={'anyway': True}, headers=hh).status_code == 409
        (alice, ah), (bob, bh) = [seat_player(app, platform, n, view) for n in ('alice', 'bob')]
        alice.put(f'/api/v1/games/{ident}/seat', json={'pregen': 'guerriere-naine'}, headers=ah)
        # Bob n'a pas son personnage : lancer sans « quand même » est refusé, avec les présents c'est permis.
        assert host.post('/api/v1/onboarding/launch', json={}, headers=hh).status_code == 409
        assert host.get('/api/v1/onboarding').json()['status'] == 'active'
        platform.running = True
        started = host.post('/api/v1/onboarding/launch', json={'anyway': True}, headers=hh)
        assert started.status_code == 200, started.text
        assert started.json()['status'] == 'done' and started.json()['game']['state'] == 'running'
        with Session(app.state.accounts.engine) as db:
            assert db.get(GameSession, view['session_id']).state == 'running'
        # Bob, retardataire, rejoint encore par le même lien (P-4).
        assert bob.put(f'/api/v1/games/{ident}/seat', json={'pregen': 'guerriere-naine'}, headers=bh).status_code == 200


def test_launch_when_everything_is_ready(hub):
    app, platform = hub
    with TestClient(app, base_url=ORIGIN) as host:
        hh = login(host, 'nouvel-hote')
        host.post('/api/v1/onboarding', headers=hh)
        choose_universe(host, hh)
        host.put('/api/v1/onboarding', headers=hh, json={'step': 'gm', 'gm_type': 'human', 'expected_players': 1})
        view = host.post('/api/v1/onboarding/game', headers=hh).json()
        ident = view['session_id'].removeprefix('session/')
        alice, ah = seat_player(app, platform, 'alice', view)
        alice.put(f'/api/v1/games/{ident}/seat', json={'pregen': 'guerriere-naine'}, headers=ah)
        assert host.get('/api/v1/onboarding').json()['game']['progress']['all_ready'] is True
        platform.running = True
        assert host.post('/api/v1/onboarding/launch', json={}, headers=hh).json()['status'] == 'done'


def test_ai_provider_acceptance_is_part_of_the_bar(hub):
    app, platform = hub
    with TestClient(app, base_url=ORIGIN) as host:
        hh = login(host, 'nouvel-hote')
        host.post('/api/v1/onboarding', headers=hh)
        choose_universe(host, hh)
        # PRS-3 : MJ IA avec une clé Claude API ; le fournisseur (l'hôte) doit encore donner son accord.
        host.put('/api/v1/onboarding', headers=hh, json={'step': 'gm', 'gm_type': 'ai', 'expected_players': 1,
                                                          'ai': {'mode': 'claude_api', 'model': 'claude-haiku-5-5'}})
        view = host.post('/api/v1/onboarding/game', headers=hh).json()
        provider = view['game']['progress']['provider']
        assert provider == {'required': True, 'accepted': False}
        ident = view['session_id'].removeprefix('session/')
        alice, ah = seat_player(app, platform, 'alice', view)
        alice.put(f'/api/v1/games/{ident}/seat', json={'pregen': 'guerriere-naine'}, headers=ah)
        progress = host.get('/api/v1/onboarding').json()['game']['progress']
        assert progress['all_ready'] is False and progress['can_launch'] is False
        # Sans l'accord du fournisseur, même « quand même » est refusé.
        assert host.post('/api/v1/onboarding/launch', json={'anyway': True}, headers=hh).status_code == 409
        # Le joueur voit lui aussi que le fournisseur n'a pas accepté.
        assert alice.get(f'/api/v1/games/{ident}/seat').json()['progress']['provider'] == {'required': True,
                                                                                            'accepted': False}


def test_dismiss_then_resume_and_foreign_games_are_refused(hub):
    app, platform = hub
    with TestClient(app, base_url=ORIGIN) as host:
        hh = login(host, 'nouvel-hote')
        host.post('/api/v1/onboarding', headers=hh)
        assert host.post('/api/v1/onboarding/dismiss', headers=hh).json()['status'] == 'dismissed'
        # « Plus tard » : l'assistant se reprend depuis le tableau de bord, avec ses choix.
        choose_universe(host, hh)
        assert host.post('/api/v1/onboarding', headers=hh).json()['status'] == 'active'
        assert host.get('/api/v1/onboarding').json()['universe_ref'] == UNIVERSE
        # Un autre compte ne voit rien de cette progression.
        other = TestClient(app, base_url=ORIGIN)
        login(other, 'alice')
        assert other.get('/api/v1/onboarding').json()['universe_ref'] is None
        # Pas de session : l'assistant est réservé aux comptes connectés.
        assert TestClient(app, base_url=ORIGIN).get('/api/v1/onboarding').status_code == 401


def test_demo_settings_are_validated(tmp_path):
    with pytest.raises(ValueError, match='HUB_DEMO_SCENARIO_REF'):
        Settings(tmp_path, 'sqlite://', origin=ORIGIN, demo_scenario_ref='scenario/demo')
    Settings(tmp_path, 'sqlite://', origin=ORIGIN, demo_universe_ref=DEMO_UNIVERSE, demo_scenario_ref=DEMO_SCENARIO)
