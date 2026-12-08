"""Fournisseurs d'IA, lots 0 et 1 (§13) : parcours navigateur à 390 px — enregistrer une clé, la tester, créer une
partie avec MJ IA, accepter la demande d'accord, puis voir le fournisseur prêt dans le salon ; lot 5 : la joueuse voit
le fournisseur à sa place. La clé n'apparaît jamais dans une page. Ignoré sans Playwright ou sans bundle, sauf dans le job CI « parcours-390 » (HUB_REQUIRE_PARCOURS=1)."""
from contextlib import closing
import os
import threading
import time

from cryptography.fernet import Fernet
import httpx
import pytest

from test_da_lot1_browser import AUDIT, DIST, PASSWORD, REQUIRED, Dependencies, Platform, api, free_port

if REQUIRED:
    from playwright import sync_api
else:
    sync_api = pytest.importorskip('playwright.sync_api')

from rpg_hub.api.app import create_app  # noqa: E402
from rpg_hub.config import Settings  # noqa: E402

KEY = 'sk-ant-api03-browser-secret-key-Lm42'
pytestmark = pytest.mark.skipif(not REQUIRED and not (DIST / 'index.html').exists(),
                                reason='bundle frontend absent (npm run build)')


def anthropic(request):
    valid = request.headers.get('x-api-key') == KEY
    return httpx.Response(200 if valid else 401, json={'content': []})


@pytest.fixture
def hub(tmp_path):
    import uvicorn
    folder = tmp_path / 'keys'
    folder.mkdir(mode=0o700)
    master = folder / 'master.key'
    master.write_bytes(Fernet.generate_key())
    os.chmod(master, 0o600)
    port = free_port()
    origin = f'http://127.0.0.1:{port}'
    app = create_app(Settings(tmp_path, 'sqlite:///' + str(tmp_path / 'hub.sqlite'), origin=origin, development=True,
                              provider_key_file=str(master)),
                     dependencies=Dependencies(), platform=Platform(), provider_transport=httpx.MockTransport(anthropic))
    accounts = app.state.accounts
    host = accounts.bootstrap('hote', PASSWORD)
    accounts.register('claire', PASSWORD, accounts.invite(host.id))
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


def test_register_a_key_create_a_game_and_accept_the_request(hub):
    app, origin = hub
    problems, pages = {}, []

    def audit(page, name):
        page.wait_for_load_state('networkidle')
        found = page.evaluate(AUDIT)
        if found:
            problems[name] = found
        pages.append(page.content())

    with sync_api.sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            host = browser.new_context(viewport={'width': 390, 'height': 844}, base_url=origin).new_page()
            host.goto('/login')
            host.get_by_label('Identifiant', exact=True).fill('hote')
            host.get_by_label('Mot de passe', exact=True).fill(PASSWORD)
            host.get_by_role('button', name='Se connecter', exact=True).click()
            host.get_by_role('heading', name='Bonjour, hote.').wait_for()

            # Lot 0 : enregistrer la clé une fois, la tester ; seuls ses 4 derniers caractères restent visibles.
            host.get_by_role('link', name="Fournisseurs d'IA").click()
            host.get_by_role('heading', name="Mes fournisseurs d'IA").wait_for()
            claude = host.locator('section', has=host.get_by_role('heading', name='Clé Claude API'))
            claude.get_by_label('Nouvelle clé').fill(KEY)
            claude.get_by_role('button', name='Enregistrer la clé').click()
            claude.get_by_label('Fin de la clé Clé Claude API').wait_for()
            assert claude.get_by_label('Fin de la clé Clé Claude API').inner_text() == '••••Lm42'
            assert claude.get_by_label('Nouvelle clé').input_value() == ''
            claude.get_by_role('button', name='Tester').click()
            claude.get_by_role('status').filter(has_text='Clé valide').wait_for()
            audit(host, 'fournisseurs')

            # Lot 1 : créer une partie avec MJ IA sur sa clé Claude API ; l'accord est demandé.
            host.get_by_role('link', name='Campagnes').click()
            host.get_by_role('link', name='Lancer une partie').click()
            host.get_by_text('Le Phare de Kerdonis et les Îles Englouties du Ponant').click()
            host.get_by_text('La Complainte des Noyés de la Baie des Trépassés').click()
            host.get_by_role('button', name='MJ IA').click()
            host.get_by_label('Le MJ IA tourne avec').select_option('claude_api')
            host.get_by_label('Modèle').select_option('claude-haiku-5-5')
            host.get_by_role('button', name='Démarrer la partie').click()
            host.get_by_text("Salon de l'hôte").wait_for()
            lobby = host.url
            host.get_by_text("En attente de l'accord de : hote").wait_for()
            audit(host, 'salon-accord-demande')

            # La demande arrive dans le hub (notification) ; l'hôte accepte pour cette partie.
            host.get_by_label("1 demande d'accord").wait_for()
            host.get_by_role('link', name="Fournisseurs d'IA").click()
            host.get_by_role('button', name='Accepter pour cette partie').click()
            host.get_by_role('button', name='Retirer mon accord').wait_for()
            audit(host, 'accord-donne')
            host.goto(lobby)
            host.get_by_role('heading', name='Fournisseur du MJ IA').wait_for()
            host.get_by_text('hote · Clé Claude API (claude-haiku-5-5) · Accord donné').wait_for()
            assert host.get_by_text("En attente de l'accord de").count() == 0
            audit(host, 'salon-pret')

            # Lot 5 (FIP-21, FIP-22) : à sa place, la joueuse voit quel fournisseur et quel modèle font tourner le MJ
            # IA, avec la clé de qui, et à qui partent les échanges ; elle peut quitter la partie. Aucun montant.
            with closing(api(origin, 'hote')) as owner:
                game = owner.get('/api/v1/games/' + lobby.rstrip('/').rsplit('/', 1)[1]).json()
            player = browser.new_context(viewport={'width': 390, 'height': 844}, base_url=origin,
                                         locale='fr-FR').new_page()
            player.goto('/login')
            player.get_by_label('Identifiant', exact=True).fill('claire')
            player.get_by_label('Mot de passe', exact=True).fill(PASSWORD)
            player.get_by_role('button', name='Se connecter', exact=True).click()
            player.get_by_role('heading', name='Bonjour, claire.').wait_for()
            player.goto('/join/' + game['join_url'].rsplit('/', 1)[1])
            player.get_by_role('heading', name='Le MJ IA de la partie').wait_for()
            player.get_by_text('MJ IA : Claude Haiku 5.5, clé de hote').wait_for()
            assert 'envoyés à Anthropic' in player.get_by_role('note').inner_text()
            assert player.get_by_role('button', name='Quitter la partie').is_visible()
            assert '$' not in player.locator('body').inner_text()
            audit(player, 'place-du-joueur-fournisseur')
        finally:
            browser.close()

    with closing(api(origin, 'claire')) as other:
        assert other.get('/api/v1/me/ai-providers').json()['items'] == []  # chacun ne voit que ses clés
    assert not any(KEY in page or KEY[-12:] in page for page in pages)
    assert problems == {}, '\n'.join(f'{screen} :\n  ' + '\n  '.join(found) for screen, found in problems.items())
