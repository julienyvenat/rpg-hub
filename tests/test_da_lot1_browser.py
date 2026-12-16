"""CDC Direction artistique, lot 1 (DA-6, DA-7, §13) : parcours navigateur à 390 px dans le hub.

Connexion → tableau de bord → « Lancer une partie » (4 étapes) → salon de l'hôte → lien d'invitation →
« Rejoindre la partie » (siège du joueur) : chaque écran est audité par tests/audit_390.js (pas de défilement
horizontal, zones tactiles de 44 px, contraste du texte de 4,5:1), avec des noms longs et plusieurs joueurs.

Le test sert le bundle construit (frontend/dist) ; il est ignoré sans Playwright ou sans bundle (CI Python seule).
Captures facultatives : HUB_DA_SHOTS=<dossier>.
"""
import os
from contextlib import closing
import socket
import threading
import time
from pathlib import Path

import httpx
import pytest
from sqlmodel import Session, select

# Le job CI « parcours-390 » pose HUB_REQUIRE_PARCOURS=1 : sans Playwright ou sans bundle, le test échoue au lieu d'être ignoré.
REQUIRED = os.environ.get('HUB_REQUIRE_PARCOURS') == '1'
if REQUIRED:
    from playwright import sync_api
else:
    sync_api = pytest.importorskip('playwright.sync_api')

from rpg_hub.api.app import create_app  # noqa: E402
from rpg_hub.config import Settings  # noqa: E402
from rpg_hub.core.accounts import User, now  # noqa: E402
from rpg_hub.core.campaigns import Membership  # noqa: E402
from rpg_hub.core.sessions import SessionParticipant  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / 'frontend' / 'dist'
AUDIT = (Path(__file__).parent / 'audit_390.js').read_text()
PASSWORD = 'A-private-long-password'
UNIVERSE = 'codex:universe/phare-de-kerdonis'
EDITION = 'dnd5e-srd-5.2.1'
LONG_CAMPAIGN = 'La Malédiction des Brumes Éternelles sur le Phare de Kerdonis-les-Grèves'
LONG_GAME = "Le Dernier Soir avant la Marée d'Équinoxe — chapitre premier de la Complainte des Noyés"
PLAYERS = ('gwendolyn-de-kerdonis-du-vieux-port', 'bartholomew-ironquill', 'claire')

pytestmark = pytest.mark.skipif(not REQUIRED and not (DIST / 'index.html').exists(),
                                reason='bundle frontend absent (npm run build)')


class Dependencies:
    """Codex et characters simulés pour le catalogue du tableau de bord et la création de campagne."""

    def universe(self, *args): pass

    def character(self, *args): pass

    def read(self, service, path, actor, request_id):
        if service == 'codex':
            return {'items': [{'id': UNIVERSE.removeprefix('codex:'), 'edition_id': EDITION,
                               'name': {'text': 'Le Phare de Kerdonis et les Îles Englouties du Ponant'}}], 'total': 1}
        return {'items': [], 'total': 0}


class Platform:
    """Services voisins simulés (codex, characters, table) avec des libellés longs et réalistes."""
    origins = {'table': 'https://table.jdr.yvenat.eu', 'characters': 'https://characters.jdr.yvenat.eu'}

    def __init__(self):
        self.table = {}

    def grant_services(self, campaign_id): pass

    def bind_universe(self, *args, **kwargs): pass

    def prepare(self, user, session_id, lang, rid, settings=None):
        self.table = {'status': 'ready', 'table_ready': True, 'ai_gm': 'waiting_start', 'error_code': None,
                      'tv_url': 'https://table.jdr.yvenat.eu/tv', 'roster': []}
        return self.table

    def preparation(self, user, session_id, rid):
        return self.table

    def lifecycle(self, user, session_id, rid):  # ART-10 : table préparée = partie qui tourne
        return 'running' if self.table else None

    def universes(self, user, rid):
        return [{'id': UNIVERSE, 'name': 'Le Phare de Kerdonis et les Îles Englouties du Ponant', 'edition_id': EDITION},
                {'id': 'codex:universe/cendres', 'name': 'Royaume des Cendres', 'edition_id': EDITION}]

    def scenarios(self, user, universe_ref, rid):
        return [{'id': 'codex:scenario/complainte', 'name': 'La Complainte des Noyés de la Baie des Trépassés',
                 'summary': "Une nuit de tempête, la lanterne du phare s'éteint et les noyés remontent sur la grève."}]

    def characters(self, user, rid):
        return []

    def create_pregen(self, user, campaign, archetype, rid, mode='rules'):
        return 'characters:character/00000000-0000-4000-8000-0000000000' + str(abs(hash(user)) % 90 + 10)

    def sheet_mode(self, campaign, rid):
        return 'rules'

    def scenario(self, user, campaign, scenario_ref, rid, lang='fr'):
        return {'data': {}}  # sans prêts-à-jouer joints : la liste fixe du hub (R-5)

    def tvs(self, user, session_id, rid):
        return []


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


@pytest.fixture
def hub(tmp_path):
    import uvicorn
    port = free_port()
    origin = f'http://127.0.0.1:{port}'
    app = create_app(Settings(tmp_path, 'sqlite:///' + str(tmp_path / 'hub.sqlite'), origin=origin, development=True),
                     dependencies=Dependencies(), platform=Platform())
    accounts = app.state.accounts
    host = accounts.bootstrap('hote', PASSWORD)
    for name in PLAYERS:
        accounts.register(name, PASSWORD, accounts.invite(host.id))
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, log_level='warning'))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield app, origin
    server.should_exit = True
    thread.join(10)


def api(origin, username):
    client = httpx.Client(base_url=origin)
    response = client.post('/api/v1/auth/login', headers={'Origin': origin}, json={'username': username, 'password': PASSWORD})
    assert response.status_code == 200, response.text
    client.headers.update({'Origin': origin, 'X-CSRF-Token': response.json()['csrf_token']})
    return client


def test_player_screens_at_390px_are_readable_with_44px_targets_and_4_5_contrast(hub):
    app, origin = hub
    shots = os.environ.get('HUB_DA_SHOTS')
    problems = {}

    def audit(page, name):
        page.wait_for_load_state('networkidle')
        page.evaluate('document.fonts.ready')
        if shots:
            page.screenshot(path=f'{shots}/hub-{name}.png', full_page=True)
        found = page.evaluate(AUDIT)
        if found:
            problems[name] = found

    def tall(page, link, name):
        # L'audit exempte les liens dans une phrase (WCAG 2.5.8) ; sur le parcours du joueur, on les veut à 44 px.
        box = page.get_by_role('link', name=link).bounding_box()
        if box['height'] < 44:
            problems.setdefault(name, []).append(f'lien du parcours {link!r} : {box["height"]:.0f} px de haut')

    with closing(api(origin, 'hote')) as host_api:
        for name in (LONG_CAMPAIGN, 'Les Chroniques de la Forteresse Oubliée'):
            response = host_api.post('/api/v1/campaigns', json={'names': {'fr': name}, 'universe_ref': UNIVERSE,
                                                                'edition_id': EDITION, 'gm_type': 'ai'})
            assert response.status_code == 201, response.text

    with sync_api.sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            host = browser.new_context(viewport={'width': 390, 'height': 844}, base_url=origin).new_page()
            host.goto('/login')
            host.get_by_role('heading', name='Retrouvez votre table.').wait_for()
            audit(host, 'connexion')
            tall(host, 'Créer un compte', 'connexion')
            host.get_by_label('Identifiant', exact=True).fill('hote')
            host.get_by_label('Mot de passe', exact=True).fill(PASSWORD)
            host.get_by_role('button', name='Se connecter', exact=True).click()
            host.get_by_role('heading', name='Bonjour, hote.').wait_for()
            host.get_by_role('heading', name=LONG_CAMPAIGN).wait_for()
            audit(host, 'tableau-de-bord')

            # Lancement : les 4 étapes.
            host.get_by_role('link', name='Lancer une partie').click()
            host.get_by_text('Le Phare de Kerdonis et les Îles Englouties du Ponant').wait_for()
            audit(host, 'lancement-1-univers')
            host.get_by_text('Le Phare de Kerdonis et les Îles Englouties du Ponant').click()
            host.get_by_text('La Complainte des Noyés de la Baie des Trépassés').wait_for()
            audit(host, 'lancement-2-scenario')
            host.get_by_text('La Complainte des Noyés de la Baie des Trépassés').click()
            host.get_by_role('heading', name='Qui mène la partie ?').wait_for()
            audit(host, 'lancement-3-mj')
            host.get_by_role('button', name='MJ IA').click()
            host.get_by_role('heading', name='Les joueurs').wait_for()
            audit(host, 'lancement-4-joueurs')
            host.get_by_label('Nom de la partie · facultatif').fill(LONG_GAME)
            # Fournisseurs d'IA (FIP-1) : l'hôte prête son abonnement Claude, puis donne son accord avant le démarrage.
            host.get_by_label('Le MJ IA tourne avec').select_option('claude_subscription')
            host.get_by_role('button', name='Démarrer la partie').click()
            host.get_by_text("Salon de l'hôte").wait_for()
            lobby_url = host.url
            audit(host, 'salon-vide')
            join_url = host.get_by_label("Lien d'invitation").input_value()
            token = join_url.rsplit('/', 1)[1]

            # Deux joueurs arrivent par l'API ; l'un est prêt (présent à la table), l'autre choisit encore.
            session_id = lobby_url.rstrip('/').rsplit('/', 1)[1]
            for name in PLAYERS[1:]:
                with closing(api(origin, name)) as player_api:
                    assert player_api.post('/api/v1/join', json={'token': token}).status_code == 200
                    if name == PLAYERS[1]:
                        seat = player_api.put(f'/api/v1/games/{session_id}/seat',
                                              json={'pregen': 'guerriere-naine', 'private_audio': True})
                        assert seat.status_code == 200, seat.text
                        with Session(app.state.accounts.engine) as db:
                            user = db.exec(select(User).where(User.username == name)).one()
                            ref = db.exec(select(Membership).where(Membership.user_id == user.id,
                                                                   Membership.role == 'player')).first().character_ref
                            db.merge(SessionParticipant(session_id='session/' + session_id, user_id=user.id,
                                                      character_ref=ref, last_seen=now()))
                            db.commit()

            # Rejoindre : le joueur suit le lien, se connecte, choisit son personnage.
            player = browser.new_context(viewport={'width': 390, 'height': 844}, base_url=origin,
                                         locale='fr-FR').new_page()
            player.goto('/join/' + token)
            player.get_by_role('heading', name='Retrouvez votre table.').wait_for()
            audit(player, 'rejoindre-connexion')
            player.get_by_label('Identifiant', exact=True).fill(PLAYERS[0])
            player.get_by_label('Mot de passe', exact=True).fill(PASSWORD)
            player.get_by_role('button', name='Se connecter', exact=True).click()
            player.get_by_text('Rejoindre la partie').wait_for()
            player.get_by_text('Prêt-à-jouer : Brunhild').wait_for()
            audit(player, 'rejoindre')
            tall(player, 'Décris ton personnage en une phrase', 'rejoindre')
            tall(player, 'Créer un nouveau personnage pas à pas →', 'rejoindre')
            player.get_by_text('Prêt-à-jouer : Elarion').click()
            player.get_by_role('button', name='Je suis prêt').click()
            player.get_by_role('button', name='Mettre à jour').wait_for()
            audit(player, 'rejoindre-choisi')
            player.goto('/dashboard')
            player.get_by_role('heading', name=f'Bonjour, {PLAYERS[0]}.').wait_for()
            audit(player, 'tableau-de-bord-joueur')

            with closing(api(origin, 'hote')) as host_api:
                assert host_api.put('/api/v1/me/ai-providers/claude_subscription', json={}).status_code == 200
                request = host_api.get('/api/v1/me/ai-requests').json()['items'][0]['id'].split('/')[-1]
                assert host_api.post('/api/v1/me/ai-requests/' + request, json={'decision': 'accept'}).status_code == 200
            host.reload()
            host.locator('.member', has_text=PLAYERS[0]).wait_for()
            host.get_by_role('heading', name='Fournisseur du MJ IA').wait_for()
            audit(host, 'salon-joueurs')
            host.get_by_role('button', name='Démarrer la partie').click()
            host.get_by_role('link', name='Ouvrir la table de jeu →').wait_for()
            audit(host, 'salon-demarre')
        finally:
            browser.close()

    assert problems == {}, '\n'.join(f'{screen} :\n  ' + '\n  '.join(found) for screen, found in problems.items())
