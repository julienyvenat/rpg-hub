"""Garde-fous de table, lot 0 (§13) : parcours navigateur « fixer ses limites » à 390 px.

Un joueur ouvre « Mes limites », coche une ligne et un voile, écrit sa propre limite, enregistre, puis retrouve ses
choix dans une campagne (limites par défaut du profil). L'hôte de la campagne ouvre la même page et ne voit rien des
limites du joueur ; le MJ IA les reçoit regroupées, sans nom. Même bundle et même serveur que le parcours DA lot 1."""
from contextlib import closing

import pytest

from test_da_lot1_browser import AUDIT, DIST, EDITION, REQUIRED, UNIVERSE, api, hub, sync_api  # noqa: F401

pytestmark = pytest.mark.skipif(not REQUIRED and not (DIST / 'index.html').exists(),
                                reason='bundle frontend absent (npm run build)')
CAMPAIGN = 'La Complainte des Noyés'
PLAYER = 'claire'
SECRET = 'Les noyades, même évoquées'


def login(context, username):
    page = context.new_page()
    page.goto('/login')
    page.get_by_label('Identifiant', exact=True).fill(username)
    page.get_by_label('Mot de passe', exact=True).fill('A-private-long-password')
    page.get_by_role('button', name='Se connecter', exact=True).click()
    page.get_by_role('heading', name=f'Bonjour, {username}.').wait_for()
    return page


def test_player_sets_private_limits_in_the_browser(hub):
    app, origin = hub
    with closing(api(origin, 'hote')) as host_api, closing(api(origin, PLAYER)) as player_api:
        created = host_api.post('/api/v1/campaigns', json={'names': {'fr': CAMPAIGN}, 'universe_ref': UNIVERSE,
                                                          'edition_id': EDITION, 'gm_type': 'ai'})
        assert created.status_code == 201, created.text
        campaign = created.json()['id']
        token = host_api.post('/api/v1/campaigns/'+campaign.split('/')[1]+'/invitations').json()['token']
        assert player_api.post('/api/v1/campaign-invitations/accept', json={'token': token}).status_code == 200

    with sync_api.sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            player = login(browser.new_context(viewport={'width': 390, 'height': 844}, base_url=origin), PLAYER)
            player.get_by_role('link', name='Mes limites').click()
            player.get_by_role('heading', name='Mes limites').wait_for()
            player.get_by_label('Torture', exact=True).select_option('line')
            player.get_by_label('Gore et mutilations', exact=True).select_option('veil')
            player.get_by_label('Votre limite', exact=True).fill(SECRET)
            player.get_by_role('button', name='Ajouter').click()
            player.get_by_role('button', name='Enregistrer mes limites').click()
            player.get_by_text('Action effectuée.', exact=True).wait_for()
            player.wait_for_load_state('networkidle')
            assert player.evaluate(AUDIT) == []
            # Les choix sont gardés, et repris par défaut dans la campagne.
            player.reload()
            assert player.get_by_label('Torture', exact=True).input_value() == 'line'
            player.get_by_label('Pour', exact=True).select_option(label=CAMPAIGN)
            player.get_by_text("Vos limites par défaut s'appliquent", exact=False).wait_for()
            assert player.get_by_label('Gore et mutilations', exact=True).input_value() == 'veil'
            assert player.get_by_role('list', name='Vos limites écrites').get_by_text(SECRET).is_visible()

            # L'hôte ouvre la même page : il ne voit que ses propres limites (aucune).
            host = login(browser.new_context(viewport={'width': 390, 'height': 844}, base_url=origin), 'hote')
            host.goto('/profile/limits')
            host.get_by_label('Pour', exact=True).select_option(label=CAMPAIGN)
            host.get_by_text("Vos limites par défaut s'appliquent", exact=False).wait_for()
            assert host.get_by_label('Torture', exact=True).input_value() == ''
            assert SECRET not in host.content()
        finally:
            browser.close()

    _, cookie = app.state.accounts.login('hote', 'A-private-long-password', 'limits-browser')
    owner = app.state.accounts.authenticate(cookie)[0]
    app.state.issuer.register_service(owner.id, cookie, 'gm-agents', {'rpg-hub': ['hub:read']}, {campaign: 'gm'})
    table = app.state.limits.table({'sub': 'service/gm-agents', 'token_use': 'service', 'scope': ['hub:read'],
                                    'campaigns': {}}, campaign, 'fr')
    assert table == {'lines': [{'id': 'torture', 'label': 'Torture'}],
                     'veils': [{'id': 'gore', 'label': 'Gore et mutilations'}],
                     'free_lines': [SECRET], 'free_veils': []}
