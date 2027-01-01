"""« Lancer une partie » et « Rejoindre » (lot 3) : orchestration du hub avec des services voisins simulés.

Le parcours complet face aux vrais services (codex, characters, table, gm-agents) est le test de bout en bout de
rpg-platform ; ici on vérifie les règles du hub : étapes, salon, statuts, démarrage, retardataires, erreurs.
"""
from datetime import timedelta
from urllib.parse import urlencode

from fastapi.testclient import TestClient
import pytest
from sqlmodel import Session

from rpg_hub.api.app import create_app
from rpg_hub.config import Settings
from rpg_hub.core.accounts import AccountError, now
from rpg_hub.core.campaigns import Campaign, Membership
from rpg_hub.core.platform import Platform
from rpg_hub.core.sessions import GameSession, SessionParticipant

ORIGIN = 'https://hub.test'
PASSWORD = 'A-private-long-password'
UNIVERSE = 'codex:universe/phare'


class Dependencies:
    def universe(self, *args): pass
    def character(self, *args): pass


class FakePlatform:
    """Codex, characters et table simulés ; enregistre les appels du hub."""

    def __init__(self):
        self.calls, self.fail_table, self.sheets, self.versions = [], None, {}, {}
        self.origins = {'table': 'https://table.test', 'characters': 'https://characters.test'}
        self.table = {}

    def grant_services(self, campaign_id):
        self.calls.append(('grant', campaign_id))

    def bind_universe(self, user, universe_ref, campaign_id, rid, version_from):
        self.calls.append(('bind', universe_ref, campaign_id))
        self.versions[campaign_id] = version_from

    def prepare(self, user, session_id, lang, rid, settings=None):
        self.calls.append(('prepare', user, session_id))
        self.settings = settings
        if self.fail_table:
            raise AccountError(self.fail_table, 503)
        self.table = {'status': 'ready' if self.running else 'pending', 'table_ready': True,
                      'ai_gm': 'connected' if self.running else 'waiting_start', 'error_code': None,
                      'tv_url': 'https://table.test/tv', 'roster': []}
        return self.table

    def preparation(self, user, session_id, rid):
        self.calls.append(('status', session_id))
        return self.table

    def universes(self, user, rid):
        return [{'id': UNIVERSE, 'name': 'Le Phare', 'edition_id': 'dnd5e-srd-5.2.1'}]

    def scenarios(self, user, universe_ref, rid):
        return [{'id': 'codex:scenario/brumes', 'name': 'Les Brumes', 'summary': None}]

    def characters(self, user, rid):
        return list(self.sheets.values())

    def character(self, user, ref, rid):
        return self.sheets[ref.split('/')[-1]]

    def attach(self, user, sheet, campaign_id, rid):
        self.calls.append(('attach', sheet['id'], campaign_id))
        sheet['campaign_ref'] = campaign_id

    def tvs(self, user, session_id, rid):
        return []

    def scenario(self, user, campaign, ref, rid, lang='fr'):
        return {'id': ref.removeprefix('codex:'), 'data': {}}

    def sheet_mode(self, campaign, rid):
        return 'rules'

    # Pause de la table (ART-10) : statut tenu par la table, lu et changé par le hub au nom du MJ.
    lifecycles, fail_lifecycle = {}, None

    def lifecycle(self, user, session_id, rid):
        self.calls.append(('lifecycle', session_id))
        if self.fail_lifecycle:
            raise AccountError(self.fail_lifecycle, 503)
        return self.lifecycles.get(session_id, 'running')

    def pause(self, user, session_id, rid):
        self.calls.append(('pause', user, session_id))
        self.lifecycles[session_id] = 'paused'

    def resume(self, user, session_id, rid):
        self.calls.append(('resume', user, session_id))
        self.lifecycles[session_id] = 'running'

    def end(self, user, session_id, rid):
        self.calls.append(('end', user, session_id))
        self.lifecycles[session_id] = 'ended'

    def create_pregen(self, user, campaign, archetype, rid, mode='rules'):
        self.calls.append(('pregen', user, archetype['name']))
        return 'characters:character/00000000-0000-4000-8000-00000000000' + str(len(self.calls) % 10)

    running = False


@pytest.fixture
def hub(tmp_path):
    platform = FakePlatform()
    platform.lifecycles = {}
    app = create_app(Settings(tmp_path, 'sqlite:///' + str(tmp_path / 'hub.sqlite'), origin=ORIGIN),
                     dependencies=Dependencies(), platform=platform)
    accounts = app.state.accounts
    host = accounts.bootstrap('hote', PASSWORD)
    for name in ('alice', 'bob', 'intrus'):
        accounts.register(name, PASSWORD, accounts.invite(host.id))
    yield app, platform
    accounts.close()


def login(client, name):
    response = client.post('/api/v1/auth/login', headers={'Origin': ORIGIN}, json={'username': name, 'password': PASSWORD})
    assert response.status_code == 200
    return {'Origin': ORIGIN, 'X-CSRF-Token': response.json()['csrf_token']}


def launch(client, headers, **extra):
    body = {'universe_ref': UNIVERSE, 'edition_id': 'dnd5e-srd-5.2.1', 'gm_type': 'ai', 'expected_players': 2,
            'scenario': {'id': 'codex:scenario/brumes', 'name': 'Les Brumes'}} | extra
    response = client.post('/api/v1/games', json=body, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def test_launch_creates_everything_and_prepares_the_table(hub):
    app, platform = hub
    with TestClient(app, base_url=ORIGIN) as client:
        h = login(client, 'hote')
        assert client.get('/api/v1/games/universes').json()['items'][0]['id'] == UNIVERSE
        assert client.get('/api/v1/games/scenarios', params={'universe_ref': UNIVERSE}).json()['items'][0]['name'] == 'Les Brumes'
        assert client.post('/api/v1/games', json={'universe_ref': UNIVERSE, 'edition_id': 'x'}).status_code == 403  # CSRF
        game = launch(client, h)
        assert game['state'] == 'open' and game['gm_type'] == 'ai' and game['name'] == 'Les Brumes'
        assert game['scenario'] == {'id': 'codex:scenario/brumes', 'name': 'Les Brumes'}
        assert game['join_url'].startswith(ORIGIN + '/join/') and 'join_token' not in game
        assert game['table'] == platform.table and game['tvs'] == [] and game['tvs_unavailable'] is False
        assert game['players'] == [] and game['can_start'] is False and game['table_url'] is None
        assert [c[0] for c in platform.calls] == ['grant', 'bind', 'prepare']
        session_id = game['session_id']
        with Session(app.state.accounts.engine) as db:
            row = db.get(GameSession, session_id)
            assert row.state == 'open'
        qr = client.get(game['qr_url'])
        assert qr.status_code == 200 and qr.headers['content-type'] == 'image/svg+xml' and b'<svg' in qr.content
        # Scénario de la partie dans le contexte de session : l'IA de mémoire en tire les lieux prévus (mémoire, lot 1).
        context = client.get(f"/api/v1/sessions/{session_id.removeprefix('session/')}/context")
        assert context.status_code == 200 and context.json()['scenario_ref'] == 'codex:scenario/brumes'
        # Séance suivante de la même campagne (mémoire, lot 6) : elle reprend le scénario de la partie, pour les scènes
        # de la table et les lieux prévus de l'IA de mémoire.
        campaign = game['campaign_id'].removeprefix('campaign/')
        later = client.post(f'/api/v1/campaigns/{campaign}/sessions', headers=h, json={
            'names': {'fr': 'Séance 2', 'en': None}, 'scheduled_at': '2026-12-08T19:00:00+01:00'})
        assert later.status_code == 201, later.text
        context = client.get(f"/api/v1/sessions/{later.json()['id'].removeprefix('session/')}/context")
        assert context.status_code == 200 and context.json()['scenario_ref'] == 'codex:scenario/brumes'


def test_player_joins_picks_a_pregen_and_host_starts(hub):
    app, platform = hub
    with TestClient(app, base_url=ORIGIN) as host:
        player = TestClient(app, base_url=ORIGIN)
        hh, ph = login(host, 'hote'), login(player, 'alice')
        game = launch(host, hh)
        ident = game['session_id'].removeprefix('session/')
        token = game['join_url'].rsplit('/', 1)[1]
        assert player.get('/api/v1/games/' + ident).status_code == 404  # pas encore membre
        joined = player.post('/api/v1/join', json={'token': token}, headers=ph)
        assert joined.status_code == 200 and joined.json()['session_id'] == game['session_id']
        assert player.post('/api/v1/join', json={'token': token}, headers=ph).status_code == 200  # idempotent
        assert player.get('/api/v1/games/' + ident).status_code == 404  # salon réservé à l'hôte
        seat = player.get(f'/api/v1/games/{ident}/seat').json()
        assert seat['status'] == 'joining' and {p['id'] for p in seat['pregens']} >= {'guerriere-naine'}
        # PRS-10 (lot 6) : création guidée ou en une phrase, dans la campagne, avec retour sur cette place.
        back = urlencode({'campaign_ref': game['campaign_id'], 'universe_ref': game['universe_ref'],
                          'edition_id': 'dnd5e-srd-5.2.1', 'return_to': f'/games/{ident}/seat'})
        assert seat['describe_url'] == platform.origins['characters'] + '/characters/describe?' + back
        assert seat['create_url'] == platform.origins['characters'] + '/characters/new?' + back
        lobby = host.get('/api/v1/games/' + ident).json()
        assert [(p['username'], p['status']) for p in lobby['players']] == [('alice', 'joining')]
        assert host.post(f'/api/v1/games/{ident}/start', headers=hh).status_code == 409  # P-4 : personne de prêt
        bad = player.put(f'/api/v1/games/{ident}/seat', json={'private_audio': True}, headers=ph)
        assert bad.status_code == 422
        seated = player.put(f'/api/v1/games/{ident}/seat', json={'pregen': 'guerriere-naine', 'private_audio': True},
                            headers=ph)
        assert seated.status_code == 200, seated.text
        assert seated.json()['status'] == 'ready' and seated.json()['private_audio'] is True
        assert platform.calls[-1][0] == 'pregen' and platform.calls[-1][2] == 'Brunhild'
        lobby = host.get('/api/v1/games/' + ident).json()
        assert lobby['players'][0]['status'] == 'ready' and lobby['players'][0]['private_audio'] is True
        assert lobby['can_start'] is True
        platform.running = True
        started = host.post(f'/api/v1/games/{ident}/start', headers=hh)
        assert started.status_code == 200
        started = started.json()
        assert started['state'] == 'running' and started['table']['ai_gm'] == 'connected'
        assert started['table_url'] == 'https://table.test/sessions/' + ident
        assert player.get(f'/api/v1/games/{ident}/seat').json()['table_url'] == started['table_url']
        # Retardataire (P-4) : le lien marche encore en cours de partie.
        late = TestClient(app, base_url=ORIGIN)
        bh = login(late, 'bob')
        assert late.post('/api/v1/join', json={'token': token}, headers=bh).status_code == 200
        assert [p['username'] for p in host.get('/api/v1/games/' + ident).json()['players']] == ['alice', 'bob']
        # Partie close : le lien ne vaut plus rien.
        with Session(app.state.accounts.engine) as db:
            row = db.get(GameSession, game['session_id']); row.state = 'closed'; db.add(row); db.commit()
        intruder = TestClient(app, base_url=ORIGIN)
        ih = login(intruder, 'intrus')
        assert intruder.post('/api/v1/join', json={'token': token}, headers=ih).status_code == 403
        assert intruder.post('/api/v1/join', json={'token': 'x' * 32}, headers=ih).status_code == 403


def test_existing_character_is_attached_and_absent_after_presence_expiry(hub):
    app, platform = hub
    with TestClient(app, base_url=ORIGIN) as host:
        player = TestClient(app, base_url=ORIGIN)
        hh, ph = login(host, 'hote'), login(player, 'alice')
        game = launch(host, hh)
        ident = game['session_id'].removeprefix('session/')
        player.post('/api/v1/join', json={'token': game['join_url'].rsplit('/', 1)[1]}, headers=ph)
        alice = player.get('/api/v1/auth/me').json()['user']['id']
        sheet_id = '11111111-1111-4111-8111-111111111111'
        platform.sheets = {
            sheet_id: {'id': 'character/' + sheet_id, 'name': 'Kael', 'owner_sub': alice, 'version': 3,
                       'edition_id': 'dnd5e-srd-5.2.1', 'universe_ref': None, 'campaign_ref': None},
            'other': {'id': 'character/other', 'name': 'Ailleurs', 'owner_sub': alice, 'version': 1,
                      'edition_id': 'dnd5e-srd-5.2.1', 'universe_ref': 'codex:universe/autre', 'campaign_ref': 'campaign/x'}}
        seat = player.get(f'/api/v1/games/{ident}/seat').json()
        assert seat['characters'] == [{'ref': 'characters:character/' + sheet_id, 'name': 'Kael', 'in_campaign': False,
                                      'continuation': False}]
        result = player.put(f'/api/v1/games/{ident}/seat', headers=ph,
                            json={'character_ref': 'characters:character/' + sheet_id})
        assert result.status_code == 200 and result.json()['status'] == 'ready' and result.json()['private_audio'] is False
        assert ('attach', 'character/' + sheet_id, game['campaign_id']) in platform.calls
        with Session(app.state.accounts.engine) as db:
            participant = db.get(SessionParticipant, (game['session_id'], alice))
            participant.last_seen = now() - timedelta(seconds=91)
            db.add(participant); db.commit()
            assert db.get(Membership, (game['campaign_id'], alice)).character_ref == 'characters:character/' + sheet_id
        lobby = host.get('/api/v1/games/' + ident).json()
        assert lobby['players'][0]['status'] == 'absent' and lobby['can_start'] is False


def test_table_failure_is_shown_and_retry_only_redoes_what_is_missing(hub):
    app, platform = hub
    platform.fail_table = 'dependency_unavailable'
    with TestClient(app, base_url=ORIGIN) as client:
        h = login(client, 'hote')
        game = launch(client, h)
        assert game['table']['status'] == 'failed' and game['table']['step'] == 'table'
        assert game['table']['error_code'] == 'dependency_unavailable'
        ident = game['session_id'].removeprefix('session/')
        platform.fail_table = None
        retried = client.post(f'/api/v1/games/{ident}/prepare', headers=h)
        assert retried.status_code == 200 and retried.json()['table']['status'] == 'pending'
        assert retried.json()['table']['tv_url'] == 'https://table.test/tv'
        assert [c[0] for c in platform.calls].count('bind') == 2  # rejoué : idempotent côté codex
        intruder = TestClient(app, base_url=ORIGIN)
        ih = login(intruder, 'intrus')
        assert intruder.post(f'/api/v1/games/{ident}/prepare', headers=ih).status_code == 404
        assert intruder.get(f'/api/v1/games/{ident}/qr.svg').status_code == 404


def test_validation(hub):
    app, _ = hub
    with TestClient(app, base_url=ORIGIN) as client:
        h = login(client, 'hote')
        for body in ({'universe_ref': 'universe/x', 'edition_id': 'e'},
                     {'universe_ref': UNIVERSE, 'edition_id': 'e', 'expected_players': 0},
                     {'universe_ref': UNIVERSE, 'edition_id': 'e', 'gm_type': 'robot'},
                     {'universe_ref': UNIVERSE, 'edition_id': 'e', 'scenario': {'id': 'scenario/x', 'name': 'x'}}):
            assert client.post('/api/v1/games', json=body, headers=h).status_code == 422
        assert client.get('/api/v1/games/scenarios', params={'universe_ref': 'x'}).status_code == 422


def test_new_campaign_is_granted_to_platform_services_without_new_tokens(tmp_path):
    """P-2 : les services voient la partie juste créée, même avec un jeton émis avant (claims en retard)."""
    app = create_app(Settings(tmp_path, 'sqlite:///' + str(tmp_path / 'hub.sqlite'), origin=ORIGIN),
                     dependencies=Dependencies())
    accounts, issuer, campaigns = app.state.accounts, app.state.issuer, app.state.campaigns
    host = accounts.bootstrap('hote', PASSWORD)
    issuer.rotate()
    cookie = accounts.login('hote', PASSWORD, 'test')[1]
    secret = issuer.register_service(host.id, cookie, 'table', {'rpg-hub': ['hub:read', 'hub:membership']}, {})
    issuer.register_service(host.id, cookie, 'media', {'rpg-hub': ['hub:membership']}, {})
    before = issuer.service_token('table', secret, 'rpg-hub', ['hub:read', 'hub:membership'])
    import jwt
    caller = jwt.decode(before['access_token'], options={'verify_signature': False})
    actor = {'sub': host.id, 'token_use': 'user', 'scope': ['hub:read', 'hub:write'], 'campaigns': {}}
    campaign = campaigns.create(actor, {'fr': 'Partie'}, UNIVERSE, 'dnd5e-srd-5.2.1', 'ai')
    with pytest.raises(AccountError):
        campaigns.check(caller, host.id, campaign.id)
    platform = Platform(issuer, app.state.settings)
    platform.grant_services(campaign.id)
    platform.grant_services(campaign.id)  # idempotent
    assert campaign.id not in caller['campaigns']
    assert campaigns.check(caller, host.id, campaign.id) == {'subject': host.id, 'campaign_ref': campaign.id,
                                                             'active': True, 'role': 'gm'}
    with Session(accounts.engine) as db:
        from rpg_hub.identity.issuer import ServiceClient
        assert db.get(ServiceClient, 'media').campaigns == {campaign.id: 'gm'}
        assert db.get(ServiceClient, 'gm-agents') is None  # jamais créé implicitement
    issuer.revoke_service(host.id, cookie, 'table')
    with pytest.raises(AccountError):
        campaigns.check(caller, host.id, campaign.id)
    accounts.close()


def test_new_game_starts_from_the_base_or_from_a_previous_campaign_version(hub):
    """Mémoire de campagne, MC-13 : la nouvelle partie repart de l'univers de base ou de la version d'une campagne
    précédente du même univers menée par l'hôte ; le codex en reçoit le choix au rattachement."""
    app, platform = hub
    with TestClient(app, base_url=ORIGIN) as host:
        other = TestClient(app, base_url=ORIGIN)
        hh, oh = login(host, 'hote'), login(other, 'bob')
        first = launch(host, hh)
        first_campaign = first['campaign_id']
        assert platform.versions[first_campaign] == 'base'
        sources = host.get('/api/v1/games/universe-versions', params={'universe_ref': UNIVERSE,
                                                                       'edition_id': 'dnd5e-srd-5.2.1'}).json()['items']
        assert [s['id'] for s in sources] == ['base', first_campaign] and sources[1]['name'] == 'Les Brumes'
        assert host.get('/api/v1/games/universe-versions', params={'universe_ref': 'codex:universe/autre'}).json()['items'] == [
            {'id': 'base', 'name': None, 'kind': 'base'}]
        assert host.get('/api/v1/games/universe-versions', params={'universe_ref': 'x'}).status_code == 422
        assert other.get('/api/v1/games/universe-versions', params={'universe_ref': UNIVERSE}).json()['items'][1:] == []

        second = launch(host, hh, universe_version=first_campaign, name='Suite')
        assert platform.versions[second['campaign_id']] == first_campaign
        campaign = host.get('/api/v1/campaigns/' + second['campaign_id'].removeprefix('campaign/')).json()
        assert campaign['universe_version'] == first_campaign

        # Seulement une campagne du même univers et de la même édition, que l'on mène encore.
        response = other.post('/api/v1/games', headers=oh, json={'universe_ref': UNIVERSE, 'edition_id': 'dnd5e-srd-5.2.1',
                                                                  'universe_version': first_campaign})
        assert response.status_code == 422 and response.json()['error']['details'] == [{'code': 'invalid_universe_version'}], response.text
        response = host.post('/api/v1/games', headers=hh, json={'universe_ref': 'codex:universe/autre',
                                                                'edition_id': 'dnd5e-srd-5.2.1', 'universe_version': first_campaign})
        assert response.status_code == 422
        for bad in ('campaign/x', 'universe/phare', ''):
            assert host.post('/api/v1/games', headers=hh, json={'universe_ref': UNIVERSE, 'edition_id': 'e',
                                                                'universe_version': bad}).status_code == 422

        # Campagne d'avant les versions : elle reçoit la sienne, copiée de la base, à sa prochaine préparation.
        with Session(app.state.accounts.engine) as db:
            row = db.get(Campaign, first_campaign)
            row.universe_version = None
            db.add(row); db.commit()
        platform.versions.clear()
        assert host.post('/api/v1/games/' + first['session_id'].removeprefix('session/') + '/prepare', headers=hh).status_code == 200
        assert platform.versions == {first_campaign: 'base'}


def test_launch_settings_reach_the_table_and_the_lobby(hub):
    """H-7 : délai de retour au scénario et aide du joueur, choisis au lancement, transmis à « prépare-toi »."""
    app, platform = hub
    with TestClient(app, base_url=ORIGIN) as client:
        h = login(client, 'hote')
        game = launch(client, h)
        assert platform.settings == {'return_delay_minutes': 15, 'assistance_all': True}
        assert game['settings'] == {'return_delay_minutes': 15, 'assistance_all': True}
        game = launch(client, h, return_delay_minutes=30, player_assistance=False)
        assert platform.settings == {'return_delay_minutes': 30, 'assistance_all': False}
        # « Réessayer » renvoie les mêmes réglages ; la table ne les applique qu'une fois.
        ident = game['session_id'].removeprefix('session/')
        assert client.post(f'/api/v1/games/{ident}/prepare', headers=h).status_code == 200
        assert platform.settings == {'return_delay_minutes': 30, 'assistance_all': False}
        for wrong in ({'return_delay_minutes': 2}, {'return_delay_minutes': 121}, {'return_delay_minutes': '15'},
                      {'player_assistance': 'yes'}):
            body = {'universe_ref': UNIVERSE, 'edition_id': 'dnd5e-srd-5.2.1'} | wrong
            assert client.post('/api/v1/games', json=body, headers=h).status_code == 422


def test_bind_universe_lets_the_table_improvise_in_the_campaign_version():
    """Préparation du scénario, lot 6 (PS-13) : la table réintègre les improvisations du MJ, les autres services lisent ;
    carte du monde, lot 4 : la table note les lieux entendus ou visités (délégation `reveal`)."""
    calls = []
    platform = Platform.__new__(Platform)
    platform.call = lambda service, method, path, user, rid, **kw: calls.append((service, method, path, kw.get('body')))
    platform.bind_universe('user/hote', UNIVERSE, 'campaign/c1', 'rid', 'base')
    assert calls[0] == ('codex', 'POST', '/api/v1/universes/phare/campaigns', {'campaign_ref': 'campaign/c1', 'version_from': 'base'})
    grants = {body['service_sub']: body['operations'] for _, _, path, body in calls[1:] if path.endswith('/service-grants')}
    # Carte du monde, lot 4 (MO-12) : la table note aussi, pour le MJ humain et le MJ IA, les lieux entendus ou visités.
    assert grants == {'service/table': ['read', 'reveal', 'write'], 'service/gm-agents': ['read'], 'service/characters': ['read']}


def test_current_games_put_running_first_with_resume_and_direct_links(hub):
    """ART-2, ART-3 : les parties en cours du compte, « Reprendre » vers sa place et lien direct vers la table."""
    app, platform = hub
    with TestClient(app, base_url=ORIGIN) as host:
        player, other, intruder = (TestClient(app, base_url=ORIGIN) for _ in range(3))
        hh, ph, bh, ih = login(host, 'hote'), login(player, 'alice'), login(other, 'bob'), login(intruder, 'intrus')
        game = launch(host, hh, name='Les Brumes du phare')
        ident = game['session_id'].removeprefix('session/')
        player.post('/api/v1/join', json={'token': game['join_url'].rsplit('/', 1)[1]}, headers=ph)
        [lobby] = host.get('/api/v1/games/current').json()['items']
        assert lobby == {'session_id': game['session_id'], 'campaign_id': game['campaign_id'], 'name': 'Les Brumes du phare',
                         'state': 'open', 'gm_type': 'ai', 'role': 'gm', 'host': True, 'character_ref': None,
                         'last_seen': None, 'table_url': None, 'resume_url': '/games/' + ident, 'paused': None}
        [seat] = player.get('/api/v1/games/current').json()['items']
        assert seat['role'] == 'player' and seat['host'] is False and seat['resume_url'] == f'/games/{ident}/seat'
        # Un MJ qui n'est pas l'hôte n'a ni place de joueur ni salon d'hôte : il va au lobby de la séance.
        alice_id = player.get('/api/v1/auth/me').json()['user']['id']
        with Session(app.state.accounts.engine) as db:
            member = db.get(Membership, (game['campaign_id'], alice_id)); member.role = 'gm'; db.add(member); db.commit()
        [cogm] = player.get('/api/v1/games/current').json()['items']
        assert cogm['role'] == 'gm' and cogm['host'] is False and cogm['resume_url'] == f'/sessions/{ident}/lobby'
        with Session(app.state.accounts.engine) as db:
            member = db.get(Membership, (game['campaign_id'], alice_id)); member.role = 'player'; db.add(member); db.commit()
        # Un jeton machine n'a pas de parties en cours à lui : il doit dire de quel compte (voir le sélecteur de la table).
        with pytest.raises(AccountError) as refused:
            app.state.games.current({'sub': 'service/table', 'token_use': 'service', 'scope': ['hub:read'],
                                     'campaigns': {}}, 'https://table.test')
        assert refused.value.status == 422
        player.put(f'/api/v1/games/{ident}/seat', json={'pregen': 'guerriere-naine'}, headers=ph)
        platform.running = True
        assert host.post(f'/api/v1/games/{ident}/start', headers=hh).status_code == 200
        # Une partie de Bob où Alice n'est pas : invisible pour elle, en tête pour Bob une fois lancée.
        other_game = launch(other, bh, name='Ailleurs')
        [running] = player.get('/api/v1/games/current').json()['items']
        table = 'https://table.test/sessions/' + ident
        assert running['state'] == 'running' and running['table_url'] == running['resume_url'] == table
        assert running['character_ref'] and running['last_seen'] is not None
        assert [(g['session_id'], g['resume_url']) for g in host.get('/api/v1/games/current').json()['items']] == [
            (game['session_id'], table)]  # l'hôte d'une partie lancée va à la table, pas au salon
        assert intruder.get('/api/v1/games/current').json() == {'items': []}
        # En cours avant ouvertes ; un membre exclu ne voit plus la partie.
        other.post('/api/v1/join', json={'token': game['join_url'].rsplit('/', 1)[1]}, headers=bh)
        late = other.get('/api/v1/games/current').json()['items']
        assert [g['session_id'] for g in late] == [game['session_id'], other_game['session_id']]
        # Sans personnage, « Reprendre » mène d'abord à sa place sur le hub ; le lien direct reste la table.
        assert late[0]['resume_url'] == f'/games/{ident}/seat' and late[0]['table_url'] == table
        with Session(app.state.accounts.engine) as db:
            bob = db.get(Membership, (game['campaign_id'], other.get('/api/v1/auth/me').json()['user']['id']))
            bob.active = False; db.add(bob)
            row = db.get(GameSession, other_game['session_id']); row.state = 'closed'; db.add(row); db.commit()
        assert other.get('/api/v1/games/current').json() == {'items': []}
        assert TestClient(app, base_url=ORIGIN).get('/api/v1/games/current').status_code == 401


def ready_game(host, hh, player, ph, **extra):
    """Une partie ouverte avec un joueur prêt : l'hôte peut la démarrer."""
    game = launch(host, hh, **extra)
    ident = game['session_id'].removeprefix('session/')
    assert player.post('/api/v1/join', json={'token': game['join_url'].rsplit('/', 1)[1]}, headers=ph).status_code == 200
    assert player.put(f'/api/v1/games/{ident}/seat', json={'pregen': 'guerriere-naine'}, headers=ph).status_code == 200
    return game, ident


def test_human_gm_leads_one_active_game_and_is_offered_to_pause_the_first(hub):
    """ART-10 : refus serveur de la deuxième partie active d'un MJ humain, avec la partie à mettre en pause."""
    app, platform = hub
    platform.running = True
    with TestClient(app, base_url=ORIGIN) as host:
        player = TestClient(app, base_url=ORIGIN)
        hh, ph = login(host, 'hote'), login(player, 'alice')
        first, one = ready_game(host, hh, player, ph, gm_type='human', name='Première')
        second, two = ready_game(host, hh, player, ph, gm_type='human', name='Seconde')
        assert host.post(f'/api/v1/games/{one}/start', headers=hh).status_code == 200
        refused = host.post(f'/api/v1/games/{two}/start', headers=hh)
        assert refused.status_code == 409, refused.text
        assert refused.json()['error']['details'] == [
            {'code': 'gm_game_active', 'session_id': first['session_id'], 'name': 'Première'}]
        assert host.get(f'/api/v1/games/{two}').json()['state'] == 'open'  # rien n'a changé
        # La même règle vaut pour le passage en cours par la séance elle-même.
        with Session(app.state.accounts.engine) as db:
            version = db.get(GameSession, second['session_id']).version
        patched = host.patch(f'/api/v1/sessions/{two}', headers=hh, json={'expected_version': version, 'state': 'running'})
        assert patched.status_code == 409 and patched.json()['error']['details'][0]['code'] == 'gm_game_active'
        # Un joueur ne met pas la partie en pause ; l'hôte, si.
        assert player.post(f'/api/v1/games/{one}/pause', headers=ph).status_code == 404
        paused = host.post(f'/api/v1/games/{one}/pause', headers=hh)
        assert paused.status_code == 200 and paused.json()['paused'] is True
        assert ('pause', host.get('/api/v1/auth/me').json()['user']['id'], first['session_id']) in platform.calls
        assert host.post(f'/api/v1/games/{one}/pause', headers=hh).status_code == 200  # déjà en pause
        assert host.post(f'/api/v1/games/{two}/start', headers=hh).status_code == 200
        # La première, en pause, reste en cours : son salon le dit et « Reprendre » y mène, pas à la table figée.
        lobby = host.get(f'/api/v1/games/{one}').json()
        assert lobby['state'] == 'running' and lobby['paused'] is True
        current = {g['session_id']: g for g in host.get('/api/v1/games/current').json()['items']}
        assert current[first['session_id']]['paused'] is True and current[first['session_id']]['resume_url'] == f'/games/{one}'
        assert current[second['session_id']]['paused'] is False
        # Reprendre la première est refusé tant que la seconde est active, avec la même proposition.
        again = host.post(f'/api/v1/games/{one}/resume', headers=hh)
        assert again.status_code == 409
        assert again.json()['error']['details'][0] == {'code': 'gm_game_active', 'session_id': second['session_id'],
                                                       'name': 'Seconde'}
        assert host.post(f'/api/v1/games/{two}/pause', headers=hh).status_code == 200
        resumed = host.post(f'/api/v1/games/{one}/resume', headers=hh)
        assert resumed.status_code == 200 and resumed.json()['paused'] is False
        assert platform.lifecycles[first['session_id']] == 'running'
        # Les joueurs voient l'état de pause sans rien changer à leur place.
        [mine] = [g for g in player.get('/api/v1/games/current').json()['items'] if g['session_id'] == first['session_id']]
        assert mine['paused'] is None and mine['resume_url'] == 'https://table.test/sessions/' + one


def test_ai_games_and_unreachable_tables_under_the_one_active_game_rule(hub):
    """Une partie menée par le MJ IA n'est pas concernée ; une table injoignable ne laisse pas passer en silence."""
    app, platform = hub
    platform.running = True
    with TestClient(app, base_url=ORIGIN) as host:
        player = TestClient(app, base_url=ORIGIN)
        hh, ph = login(host, 'hote'), login(player, 'alice')
        _, human = ready_game(host, hh, player, ph, gm_type='human', name='Humaine')
        _, ai = ready_game(host, hh, player, ph, name='Avec le MJ IA')
        _, other = ready_game(host, hh, player, ph, gm_type='human', name='Autre')
        assert host.post(f'/api/v1/games/{human}/start', headers=hh).status_code == 200
        assert host.post(f'/api/v1/games/{ai}/start', headers=hh).status_code == 200
        assert not [c for c in platform.calls if c[0] == 'lifecycle' and c[1].endswith(ai)]
        platform.fail_lifecycle = 'dependency_unavailable'
        down = host.post(f'/api/v1/games/{other}/start', headers=hh)
        assert down.status_code == 503 and host.get(f'/api/v1/games/{other}').json()['state'] == 'open'
        # Accueil et salon restent lisibles sans la table : l'état de pause est seulement inconnu.
        assert all(g['paused'] is None for g in host.get('/api/v1/games/current').json()['items'])
        assert host.get(f'/api/v1/games/{human}').json()['paused'] is None


def test_retrying_the_preparation_does_not_make_a_second_active_game(hub):
    """ART-10 : une table jamais préparée ne compte pas ; « Réessayer » sa préparation pendant qu'une autre partie
    tourne est refusé comme un démarrage. Une transition invalide est refusée sans interroger la table."""
    app, platform = hub
    platform.running = True
    with TestClient(app, base_url=ORIGIN) as host:
        player = TestClient(app, base_url=ORIGIN)
        hh, ph = login(host, 'hote'), login(player, 'alice')
        first, one = ready_game(host, hh, player, ph, gm_type='human', name='Première')
        _, two = ready_game(host, hh, player, ph, gm_type='human', name='Seconde')
        assert host.post(f'/api/v1/games/{one}/start', headers=hh).status_code == 200
        platform.lifecycles[first['session_id']] = None  # préparation en échec : aucune table
        assert host.post(f'/api/v1/games/{two}/start', headers=hh).status_code == 200
        # Créer et préparer une autre partie, sans la lancer, reste possible pendant que la seconde tourne.
        _, three = ready_game(host, hh, player, ph, gm_type='human', name='Troisième')
        assert host.post(f'/api/v1/games/{three}/prepare', headers=hh).status_code == 200
        retried = host.post(f'/api/v1/games/{one}/prepare', headers=hh)
        assert retried.status_code == 409, retried.text
        assert retried.json()['error']['details'][0]['name'] == 'Seconde'
        platform.fail_lifecycle = 'dependency_unavailable'
        with Session(app.state.accounts.engine) as db:
            version = db.get(GameSession, first['session_id']).version
        again = host.patch(f'/api/v1/sessions/{one}', headers=hh, json={'expected_version': version, 'state': 'running'})
        assert again.status_code == 409 and again.json()['error']['details'][0]['code'] == 'invalid_transition', again.text


def test_current_games_for_the_table_service(hub):
    """Sélecteur de parties de la table (ART-7) : la table lit les parties du compte connecté avec son jeton machine,
    seulement dans les campagnes qui lui sont allouées ; jamais l'état de pause (pas d'appel en retour vers la table)."""
    app, platform = hub
    from rpg_hub.identity.issuer import ServiceClient
    with TestClient(app, base_url=ORIGIN) as host:
        player = TestClient(app, base_url=ORIGIN)
        hh, ph = login(host, 'hote'), login(player, 'alice')
        game, ident = ready_game(host, hh, player, ph, name='Allouée')
        hidden, _ = ready_game(host, hh, player, ph, name='Non allouée')
        alice = player.get('/api/v1/auth/me').json()['user']['id']
        with Session(app.state.accounts.engine) as db:
            db.add(ServiceClient(service='table', secret_hash='x', grants={'rpg-hub': ['hub:read']},
                                 campaigns={game['campaign_id']: 'gm'}))
            db.commit()
        service = {'sub': 'service/table', 'token_use': 'service', 'scope': ['hub:read'], 'campaigns': {}}
        [item] = app.state.games.current(service, 'https://table.test', subject=alice)
        assert item['session_id'] == game['session_id'] and item['role'] == 'player' and 'paused' not in item
        assert app.state.games.current(service, 'https://table.test', subject='user/00000000-0000-4000-8000-000000000000') == []
        calls = len(platform.calls)
        for bad, status in ((None, 422), ('pas-un-compte', 422)):
            with pytest.raises(AccountError) as refused:
                app.state.games.current(service, 'https://table.test', subject=bad)
            assert refused.value.status == status
        assert len(platform.calls) == calls
        # Un compte ne lit pas les parties d'un autre, un autre service non plus (gm-agents a aussi hub:read).
        assert player.get('/api/v1/games/current', params={'subject': alice}).status_code == 403
        with pytest.raises(AccountError) as refused:
            app.state.games.current({**service, 'sub': 'service/gm-agents'}, 'https://table.test', subject=alice)
        assert refused.value.status == 403


def test_table_pause_is_versioned_idempotent_and_retried_once():
    """ART-10, côté client du hub : pause et reprise passent par les commandes versionnées de la table."""
    calls, states = [], []
    platform = Platform.__new__(Platform)

    def call(service, method, path, user, rid, **kw):
        calls.append((method, path, kw.get('body')))
        if method == 'GET':
            return states.pop(0)
        if states and states[0] == 'conflict':
            states.pop(0)
            raise AccountError('dependency_refused', 409)
        return {}
    platform.call = call
    states[:] = [{'status': 'running', 'version': 7}]
    platform.pause('user/mj', 'session/abc', 'rid')
    assert [c[:2] for c in calls] == [('GET', '/api/v1/sessions/abc/lifecycle'), ('POST', '/api/v1/sessions/abc/pause')]
    assert calls[1][2]['expected_version'] == 7 and len(calls[1][2]['operation_id']) == 36
    calls.clear(); states[:] = [{'status': 'paused', 'version': 8}]
    platform.pause('user/mj', 'session/abc', 'rid')  # déjà en pause : rien n'est envoyé
    assert [c[0] for c in calls] == ['GET']
    calls.clear(); states[:] = [{'status': 'paused', 'version': 8}, 'conflict', {'status': 'paused', 'version': 9}]
    platform.resume('user/mj', 'session/abc', 'rid')  # la table a bougé entre-temps : relue puis renvoyée une fois
    assert [(c[0], c[2] and c[2]['expected_version']) for c in calls] == [('GET', None), ('POST', 8), ('GET', None),
                                                                           ('POST', 9)]
    calls.clear(); states[:] = [{'status': 'paused', 'version': 8}, 'conflict', {'status': 'paused', 'version': 9}, 'conflict']
    with pytest.raises(AccountError):
        platform.resume('user/mj', 'session/abc', 'rid')


def test_closing_the_game_ends_its_table_for_every_screen(hub):
    """YVE-544 : « Terminer la session » au hub termine aussi la table (au nom du MJ) : chaque écran reçoit la fin."""
    app, platform = hub
    platform.running = True
    with TestClient(app, base_url=ORIGIN) as host:
        player = TestClient(app, base_url=ORIGIN)
        hh, ph = login(host, 'hote'), login(player, 'alice')
        game, ident = ready_game(host, hh, player, ph)
        assert host.post(f'/api/v1/games/{ident}/start', headers=hh).status_code == 200
        with Session(app.state.accounts.engine) as db:
            version = db.get(GameSession, game['session_id']).version
        closed = host.patch(f'/api/v1/sessions/{ident}', headers=hh, json={'expected_version': version, 'state': 'closed'})
        assert closed.status_code == 200 and closed.json()['state'] == 'closed'
        assert ('end', host.get('/api/v1/auth/me').json()['user']['id'], game['session_id']) in platform.calls
        assert platform.lifecycles[game['session_id']] == 'ended'
