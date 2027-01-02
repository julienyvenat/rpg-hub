"""CDC « Direction artistique par univers », lot 6 (DAU-17, DAU-18) : les pages d'une campagne ou d'une séance prennent
l'accent et la police de titres de l'univers ; le reste de la charte ne change pas (audit 390 px), et le thème part avec
la page (tableau de bord à nouveau dans la charte)."""
from contextlib import closing

import pytest

from tests.test_da_lot1_browser import (AUDIT, EDITION, PASSWORD, UNIVERSE, Dependencies, Platform, api, free_port,
                                        pytestmark, sync_api)  # noqa: F401
from tests.test_universe_theme import THEME

KEPT = ['--da-bg', '--da-surface', '--da-text', '--da-muted', '--da-danger', '--da-move', '--da-bonus', '--da-reaction',
        '--da-private', '--da-font-story', '--da-font-ui', '--da-touch', '--da-hexagon']
READ = """names => { const root = getComputedStyle(document.documentElement);
  return Object.fromEntries(names.map(name => [name, root.getPropertyValue(name).trim()])); }"""
GOLD = "getComputedStyle(document.documentElement).getPropertyValue('--da-gold').trim()"


def wait_gold(page, value):
    """La CSP du hub interdit l'évaluation de chaînes (wait_for_function) : on relit la variable."""
    for _ in range(50):
        if page.evaluate('() => ' + GOLD) == value:
            return
        page.wait_for_timeout(100)
    raise AssertionError(f"--da-gold reste {page.evaluate('() => ' + GOLD)}, attendu {value}")


class CampaignDependencies(Dependencies):
    def campaign_model(self, ident, actor, request_id, body=None):  # choix du modèle du MJ IA, ici sans intérêt
        return {'campaign_ref': 'campaign/' + str(ident), 'model_id': None, 'effective_model_id': 'claude-sonnet-5-5',
                'choices': [], 'version': 0, 'server_default': True}


class ThemedPlatform(Platform):
    def theme(self, user, universe_ref, campaign_ref, rid):
        return THEME if universe_ref == UNIVERSE else None


@pytest.fixture
def hub(tmp_path):
    import threading
    import time
    import uvicorn
    from rpg_hub.api.app import create_app
    from rpg_hub.config import Settings
    port = free_port()
    origin = f'http://127.0.0.1:{port}'
    app = create_app(Settings(tmp_path, 'sqlite:///' + str(tmp_path / 'hub.sqlite'), origin=origin, development=True),
                     dependencies=CampaignDependencies(), platform=ThemedPlatform())
    app.state.accounts.bootstrap('hote', PASSWORD)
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


def test_the_campaign_page_takes_the_universe_theme_and_gives_it_back(hub):
    app, origin = hub
    with closing(api(origin, 'hote')) as host_api:
        response = host_api.post('/api/v1/campaigns', json={'names': {'fr': 'Les Étoiles de Cendre'}, 'universe_ref': UNIVERSE,
                                                            'edition_id': EDITION, 'gm_type': 'ai'})
        assert response.status_code == 201, response.text
        campaign = response.json()['id'].removeprefix('campaign/')
    with sync_api.sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_context(viewport={'width': 390, 'height': 844}, base_url=origin).new_page()
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.on('response', lambda r: errors.append(f'{r.status} {r.url}') if r.status >= 400 else None)
            page.goto('/login')
            page.get_by_label('Identifiant', exact=True).fill('hote')
            page.get_by_label('Mot de passe', exact=True).fill(PASSWORD)
            page.get_by_role('button', name='Se connecter', exact=True).click()
            page.get_by_role('heading', name='Bonjour, hote.').wait_for()
            charter, kept = page.evaluate('() => ' + GOLD), page.evaluate(READ, KEPT)
            assert charter == '#d4af64'
            page.get_by_role('link', name='Les Étoiles de Cendre').first.click()
            page.wait_for_url(f'**/campaigns/{campaign}')
            wait_gold(page, '#5fedff')
            heading = page.get_by_role('heading', name='Les Étoiles de Cendre')
            assert heading.evaluate('h => getComputedStyle(h).fontFamily').startswith('Tektur')
            assert page.evaluate(READ, KEPT) == kept  # DAU-18 : le reste de la charte est inchangé
            page.wait_for_load_state('networkidle')
            page.evaluate('document.fonts.ready')
            assert errors == []
            assert page.evaluate(AUDIT) == []
            assert page.evaluate("document.fonts.load('600 20px Tektur').then(found => found.length)") >= 1
            page.get_by_role('link', name='← Vos campagnes').click()
            page.get_by_role('heading', name='Bonjour, hote.').wait_for()
            wait_gold(page, '#d4af64')  # la page partie, son thème part avec elle
            assert errors == []
        finally:
            browser.close()
