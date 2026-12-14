"""CDC Parcours jusqu'à la première séance, lot 3 (PRS-1 à PRS-5, § 13) : un nouvel hôte va du compte au lancement.

Dans un vrai navigateur à 390 px, sur le bundle construit : inscription par invitation, première connexion (l'assistant
« Préparer ta première partie » s'ouvre), univers et scénario, MJ humain, quatre invités par le lien (compte puis
personnage prêt à jouer), barre de progression, « Lancer la partie ». La durée du parcours est mesurée et affichée
(`pytest -s`) ; la limite du CDC est de 15 minutes pour 4 joueurs.

Le test sert le bundle construit (frontend/dist) ; il est ignoré sans Playwright ou sans bundle (CI Python seule).
"""
import os
from contextlib import closing
import re
import threading
import time
from itertools import count
from pathlib import Path

import httpx
import pytest

# Le job CI « parcours-390 » pose HUB_REQUIRE_PARCOURS=1 : sans Playwright ou sans bundle, le test échoue au lieu d'être ignoré.
REQUIRED = os.environ.get('HUB_REQUIRE_PARCOURS') == '1'
if REQUIRED:
    from playwright import sync_api
else:
    sync_api = pytest.importorskip('playwright.sync_api')

from rpg_hub.api.app import create_app  # noqa: E402
from rpg_hub.config import Settings  # noqa: E402
from tests.test_da_lot1_browser import Dependencies, Platform as BasePlatform, free_port  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / 'frontend' / 'dist'
PASSWORD = 'A-private-long-password'
BUDGET_SECONDS = 15 * 60
PLAYERS = ('alice', 'bob', 'carol', 'dave')

pytestmark = pytest.mark.skipif(not REQUIRED and not (DIST / 'index.html').exists(),
                                reason='bundle frontend absent (npm run build)')


class Platform(BasePlatform):
    """Comme le parcours DA, avec un personnage prêt à jouer distinct par joueur."""

    def __init__(self):
        super().__init__()
        self.numbers = count(1)

    def create_pregen(self, user, campaign, archetype, rid, mode='rules'):
        return 'characters:character/00000000-0000-4000-8000-%012d' % next(self.numbers)


@pytest.fixture
def hub(tmp_path):
    import uvicorn
    port = free_port()
    origin = f'http://127.0.0.1:{port}'
    app = create_app(Settings(tmp_path, 'sqlite:///' + str(tmp_path / 'hub.sqlite'), origin=origin, development=True),
                     dependencies=Dependencies(), platform=Platform())
    accounts = app.state.accounts
    admin = accounts.bootstrap('admin', PASSWORD)
    for name in PLAYERS:
        accounts.register(name, PASSWORD, accounts.invite(admin.id))
    invitation = accounts.invite(admin.id)
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, log_level='warning'))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield app, origin, invitation
    server.should_exit = True
    thread.join(10)


def api(origin, username):
    client = httpx.Client(base_url=origin)
    response = client.post('/api/v1/auth/login', headers={'Origin': origin}, json={'username': username, 'password': PASSWORD})
    assert response.status_code == 200, response.text
    client.headers.update({'Origin': origin, 'X-CSRF-Token': response.json()['csrf_token']})
    return client


def test_new_host_goes_from_account_to_launch_with_four_players(hub):
    app, origin, invitation = hub
    started = time.monotonic()
    with sync_api.sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_context(viewport={'width': 390, 'height': 844}, base_url=origin, locale='fr-FR').new_page()
            # Étape 1 : le compte, créé par l'invitation reçue de l'administrateur.
            page.goto('/register?invitation=' + invitation)
            page.get_by_label('Identifiant', exact=True).fill('nouvel-hote')
            page.get_by_label('Mot de passe · 12 caractères minimum').fill(PASSWORD)
            page.get_by_role('button', name='Créer le compte').click()
            page.get_by_role('heading', name='Retrouvez votre table.').wait_for()
            page.get_by_label('Identifiant', exact=True).fill('nouvel-hote')
            page.get_by_label('Mot de passe', exact=True).fill(PASSWORD)
            page.get_by_role('button', name='Se connecter', exact=True).click()
            # L'assistant s'ouvre tout seul à la première connexion.
            page.get_by_role('heading', name='Préparer ta première partie').wait_for()
            page.get_by_text('Étape 2 sur 4 · Univers et scénario').wait_for()
            # On quitte puis on reprend : la progression est côté hub.
            page.get_by_role('link', name='Quitter pour plus tard').click()
            page.get_by_role('link', name='Reprendre « Préparer ta première partie »').click()
            # Étape 2 : univers et scénario.
            page.get_by_text('Royaume des Cendres').wait_for()
            page.get_by_role('button', name=re.compile('Le Phare de Kerdonis')).click()
            page.get_by_role('button', name=re.compile('La Complainte des Noyés')).click()
            # Étape 3 : MJ humain et quatre joueurs.
            page.get_by_text('Étape 3 sur 4 · Maître de jeu').wait_for()
            page.get_by_role('button', name=re.compile('MJ humain')).click()
            page.get_by_label('Nombre de joueurs attendus').fill('4')
            page.get_by_role('button', name='Créer la partie et les invitations').click()
            # Étape 4 : le lien d'invitation, les quatre invités, la barre de progression.
            page.get_by_text('Étape 4 sur 4 · Invitations et personnages').wait_for()
            join_url = page.get_by_label("Lien d'invitation").input_value()
            token = join_url.rsplit('/', 1)[1]
            page.get_by_text('0 joueurs sur 4 ont leur personnage').wait_for()
            assert page.get_by_role('button', name='Lancer la partie').is_disabled()
            ident = None
            for name in PLAYERS[:3]:
                with closing(api(origin, name)) as guest:
                    joined = guest.post('/api/v1/join', json={'token': token})
                    assert joined.status_code == 200, joined.text
                    ident = joined.json()['session_id'].removeprefix('session/')
                    assert guest.put(f'/api/v1/games/{ident}/seat', json={'pregen': 'guerriere-naine'}).status_code == 200
            # « 3 joueurs sur 4 ont leur personnage » : on peut déjà lancer avec les présents, pas lancer tout court.
            page.get_by_text('3 joueurs sur 4 ont leur personnage').wait_for(timeout=15000)
            assert page.get_by_role('button', name='Lancer la partie').is_disabled()
            assert page.get_by_role('button', name='Lancer quand même avec les présents (3)').is_enabled()
            # Le quatrième invité suit le lien dans son navigateur : connexion, puis « Rejoindre la partie ».
            guest_page = browser.new_context(viewport={'width': 390, 'height': 844}, base_url=origin, locale='fr-FR').new_page()
            guest_page.goto('/join/' + token)
            guest_page.get_by_label('Identifiant', exact=True).fill(PLAYERS[3])
            guest_page.get_by_label('Mot de passe', exact=True).fill(PASSWORD)
            guest_page.get_by_role('button', name='Se connecter', exact=True).click()
            guest_page.get_by_text('Rejoindre la partie').wait_for()
            guest_page.get_by_text('Ta part').wait_for()
            guest_page.get_by_text('3 joueurs sur 4 ont leur personnage').wait_for()
            guest_page.get_by_text('Prêt-à-jouer : Elarion').click()
            guest_page.get_by_role('button', name='Je suis prêt').click()
            guest_page.get_by_text('Ton personnage est prêt').wait_for()
            # Tout est prêt : le bouton s'allume, l'hôte lance, et arrive sur le salon de la partie.
            page.get_by_text('4 joueurs sur 4 ont leur personnage').wait_for(timeout=15000)
            launch = page.get_by_role('button', name='Lancer la partie')
            launch.wait_for()
            for _ in range(50):
                if launch.is_enabled():
                    break
                time.sleep(0.1)
            assert launch.is_enabled()
            launch.click()
            page.get_by_text("Salon de l'hôte").wait_for()
            assert page.url.endswith('/games/' + ident)
        finally:
            browser.close()
    duration = time.monotonic() - started
    print(f'\nparcours de l\'hôte : {duration:.1f} s pour 4 joueurs (limite du CDC : {BUDGET_SECONDS} s)')
    assert duration < BUDGET_SECONDS
    with closing(api(origin, 'nouvel-hote')) as host:
        assert host.get('/api/v1/onboarding').json()['status'] == 'done'
        assert host.get(f'/api/v1/games/{ident}').json()['state'] == 'running'
