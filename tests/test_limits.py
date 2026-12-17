"""Garde-fous de table, lot 0 (GF-1 à GF-4) : « Mes limites », privées pour chaque joueur, regroupées sans nom pour le
MJ IA. Tests par rôle (§13) : joueur, hôte, MJ IA ; aucune route ni aucun journal n'associe une limite à un joueur."""
import logging

from fastapi.testclient import TestClient
import pytest

from rpg_hub.core.accounts import AccountError
from rpg_hub.core.limits import THEMES
from test_mcp import assert_error, call, machine, token
from test_sessions import setup, plan, ORIGIN, PASSWORD

SECRET = 'Les noyades, même évoquées'


def browser(client, app, username):
    """Client cookie du hub (pages « Mes limites ») : Origin et CSRF sur chaque modification."""
    _, cookie = app.state.accounts.login(username, PASSWORD, 'limits-test')
    client.cookies.set(app.state.settings.cookie_name, cookie)
    csrf = client.get('/api/v1/auth/me').json()['csrf_token']
    return {'Origin': ORIGIN, 'X-CSRF-Token': csrf}


def as_user(client, app, username, method, path, **kwargs):
    headers = browser(client, app, username)
    try:
        return client.request(method, path, headers=headers, **kwargs)
    finally:
        client.cookies.clear()


def test_theme_catalog_is_translated_with_stable_ids(setup):
    app, _, _ = setup
    with TestClient(app, base_url=ORIGIN) as client:
        fr = as_user(client, app, 'alice', 'GET', '/api/v1/limits/themes?lang=fr').json()
        en = as_user(client, app, 'alice', 'GET', '/api/v1/limits/themes?lang=en').json()
    assert [t['id'] for t in fr['items']] == [t['id'] for t in en['items']] == list(THEMES)
    assert len(THEMES) >= 10 and all(t['label'] for t in fr['items'] + en['items'])
    label = {t['id']: t['label'] for t in fr['items']}['spiders-insects']
    assert label != {t['id']: t['label'] for t in en['items']}['spiders-insects']


def test_profile_defaults_apply_to_each_campaign_until_the_player_changes_them(setup):
    app, (gm, alice, outsider), campaign = setup
    store = app.state.limits
    assert store.mine(alice) == {'scope': 'profile', 'source': 'profile', 'items': []}
    store.save(alice, [{'type': 'line', 'theme': 'torture'}, {'type': 'veil', 'text': SECRET}])
    # GF-2 : la limite par défaut du profil est reprise dans chaque campagne, nouvelle ou existante.
    mine = store.mine(alice, campaign.id)
    assert mine['source'] == 'profile' and mine['scope'] == 'campaign'
    assert mine['items'] == [{'type': 'line', 'theme': 'torture', 'text': None},
                             {'type': 'veil', 'theme': None, 'text': SECRET}]
    second = app.state.campaigns.create(gm, {'en': 'Second'}, 'codex:universe/demo', 'dnd5e-srd-5.2.1', 'ai')
    app.state.campaigns.accept(alice, app.state.campaigns.invite(gm, second.id))
    assert store.mine(alice, second.id)['items'] == mine['items']
    # Modifiables à tout moment, par campagne : le profil ne change pas, l'autre campagne non plus.
    store.save(alice, [{'type': 'veil', 'theme': 'torture'}], campaign.id)
    assert store.mine(alice, campaign.id) == {'scope': 'campaign', 'source': 'campaign',
                                              'items': [{'type': 'veil', 'theme': 'torture', 'text': None}]}
    assert store.mine(alice, second.id)['source'] == 'profile'
    # Revenir aux limites du profil.
    store.reset(alice, campaign.id)
    assert store.mine(alice, campaign.id)['source'] == 'profile'
    # Une campagne dont on n'est pas membre : même réponse qu'une campagne inconnue.
    for operation in (lambda: store.mine(outsider, campaign.id), lambda: store.save(outsider, [], campaign.id)):
        with pytest.raises(AccountError) as error:
            operation()
        assert error.value.status == 404


@pytest.mark.parametrize('items', [
    [{'type': 'line', 'theme': 'unknown-theme'}],
    [{'type': 'line', 'theme': 'torture'}, {'type': 'veil', 'theme': 'torture'}],
    [{'type': 'line', 'theme': 'torture', 'text': 'Et du texte'}],
    [{'type': 'line'}],
    [{'type': 'never', 'theme': 'torture'}],
    [{'type': 'line', 'text': 'x' * 201}],
    [{'type': 'line', 'text': '   '}],
])
def test_invalid_limits_are_refused(setup, items):
    app, (gm, alice, outsider), campaign = setup
    with pytest.raises(AccountError) as error:
        app.state.limits.save(alice, items)
    assert error.value.status == 422
    with TestClient(app, base_url=ORIGIN) as client:
        assert as_user(client, app, 'alice', 'PUT', '/api/v1/me/limits', json={'items': items}).status_code == 422


def test_ai_gm_receives_table_limits_grouped_without_names(setup):
    app, (gm, alice, outsider), campaign = setup
    bob = app.state.accounts.register('bob', PASSWORD, app.state.accounts.invite(gm['sub']))
    bob_actor = {'sub': bob.id, 'token_use': 'user', 'scope': ['hub:read'], 'campaigns': {}}
    app.state.campaigns.accept(bob_actor, app.state.campaigns.invite(gm, campaign.id))
    store = app.state.limits
    store.save(alice, [{'type': 'line', 'theme': 'torture'}, {'type': 'veil', 'theme': 'gore'},
                       {'type': 'line', 'text': SECRET}])
    store.save(bob_actor, [{'type': 'veil', 'theme': 'torture'}, {'type': 'veil', 'theme': 'gore'},
                           {'type': 'veil', 'text': 'Les araignées géantes'}], campaign.id)
    # Le profil de bob n'est pas celui de la campagne : seul celui de la campagne compte.
    store.save(bob_actor, [{'type': 'line', 'theme': 'slavery'}])
    ai = {'sub': 'service/gm-agents', 'token_use': 'service', 'scope': ['hub:read'], 'campaigns': {}}
    _, cookie = app.state.accounts.login('admin', PASSWORD, 'limits-test')
    app.state.issuer.register_service(gm['sub'], cookie, 'gm-agents', {'rpg-hub': ['hub:read']}, {campaign.id: 'gm'})
    table = store.table(ai, campaign.id, 'fr')
    # Une ligne l'emporte sur un voile du même thème ; doublons fusionnés ; ordre stable, sans lien avec les joueurs.
    assert [t['id'] for t in table['lines']] == ['torture'] and [t['id'] for t in table['veils']] == ['gore']
    assert table['lines'][0]['label'] == 'Torture'
    assert table['free_lines'] == [SECRET] and table['free_veils'] == ['Les araignées géantes']
    flat = repr(table)
    for person in (alice['sub'], bob.id, 'alice', 'bob'):
        assert person not in flat
    # Un membre retiré n'impose plus ses limites.
    app.state.campaigns.remove(gm, campaign.id, bob.id)
    assert store.table(ai, campaign.id, 'fr')['free_veils'] == []


def test_no_route_or_log_associates_a_limit_with_a_player_by_role(setup, caplog):
    """§13 : joueur, hôte et MJ ; REST et MCP ; les journaux du hub ne portent ni texte ni joueur."""
    app, (gm, alice, outsider), campaign = setup
    game = plan(app, gm, campaign)
    app.state.issuer.rotate()
    cid = campaign.id.split('/')[1]
    caplog.set_level(logging.DEBUG)
    with TestClient(app, base_url=ORIGIN) as client:
        ai = machine(app, gm, campaign, scopes=('hub:read',))
        table_service = machine(app, gm, campaign, scopes=('hub:read',), service='table')
        saved = as_user(client, app, 'alice', 'PUT', '/api/v1/me/campaigns/'+cid+'/limits',
                        json={'items': [{'type': 'line', 'text': SECRET}, {'type': 'line', 'theme': 'torture'}]})
        assert saved.status_code == 200 and saved.json()['source'] == 'campaign'
        assert 'user' not in saved.text and alice['sub'] not in saved.text
        # Le joueur relit ses limites ; personne d'autre ne les obtient, l'hôte compris.
        assert SECRET in as_user(client, app, 'alice', 'GET', '/api/v1/me/campaigns/'+cid+'/limits').text
        assert SECRET not in as_user(client, app, 'admin', 'GET', '/api/v1/me/campaigns/'+cid+'/limits').text
        assert as_user(client, app, 'outside', 'GET', '/api/v1/me/campaigns/'+cid+'/limits').status_code == 404
        # Vue regroupée : MJ IA (service gm-agents) seulement ; ni l'hôte, ni un joueur, ni un autre service.
        grouped = client.get('/api/v1/campaigns/'+cid+'/limits/table?lang=fr', headers=ai)
        assert grouped.status_code == 200 and grouped.json()['free_lines'] == [SECRET]
        assert alice['sub'] not in grouped.text and 'alice' not in grouped.text
        mcp = call(client, 'get_table_limits', {'ident': cid, 'lang': 'fr'}, ai)
        assert not mcp.get('isError', False) and mcp['structuredContent'] == grouped.json()
        for headers in (token(app, 'admin'), token(app, 'alice'), token(app, 'outside'), table_service):
            response = client.get('/api/v1/campaigns/'+cid+'/limits/table', headers=headers)
            assert response.status_code in (403, 404) and SECRET not in response.text
            result = call(client, 'get_table_limits', {'ident': cid}, headers)
            assert result['isError'] is True and SECRET not in repr(result)
        for username in ('admin', 'alice'):
            assert as_user(client, app, username, 'GET', '/api/v1/campaigns/'+cid+'/limits/table').status_code == 403
        # Les autres lectures de la campagne (membres, contexte de séance) n'exposent jamais les limites.
        for path in ('/api/v1/campaigns/'+cid, '/api/v1/campaigns/'+cid+'/members',
                     '/api/v1/sessions/'+game.id.split('/')[1]+'/context'):
            for headers in (token(app, 'admin'), ai):
                response = client.get(path, headers=headers)
                assert SECRET not in response.text and 'torture' not in response.text
    logged = ' '.join(repr(record.__dict__) for record in caplog.records)
    assert SECRET not in logged and 'torture' not in logged and alice['sub'] not in logged


def test_host_is_warned_anonymously_in_the_lobby_when_a_theme_crosses_a_line(tmp_path):
    """§13 : un scénario avec un thème sur la ligne d'un joueur déclenche l'avertissement anonyme au lancement ; le
    hub relaie le contrôle de gm-agents au seul hôte, avec le thème seul, ne le refait que pour le même groupe, et ne
    bloque jamais le lancement."""
    import test_games
    hub = test_games.hub.__wrapped__(tmp_path)
    app, platform = next(hub)
    calls = []

    class Checker(test_games.Dependencies):
        result = {'status': 'checked', 'warnings': [{'theme': 'torture'}, {'theme': 'inconnu'}], 'free_text': 'checked'}

        def launch_check(self, campaign_id, scenario_ref, lang, actor, request_id):
            calls.append((campaign_id, scenario_ref, lang, actor['sub']))
            if isinstance(self.result, Exception):
                raise self.result
            return self.result

    app.state.games.dependencies = checker = Checker()
    with TestClient(app, base_url=ORIGIN) as client:
        hh = test_games.login(client, 'hote')
        game = test_games.launch(client, hh)
        path = '/api/v1/games/'+game['session_id'].split('/')[1]+'/limits-check'
        token = game['join_url'].rsplit('/', 1)[1]

        def join(username):
            player = TestClient(app, base_url=ORIGIN)
            assert player.post('/api/v1/join', json={'token': token},
                               headers=test_games.login(player, username)).status_code == 200

        # Rien n'est contrôlé sans que l'hôte le demande, ni sans joueur ; lire le verdict ne relance rien.
        assert client.get(path).json() == {'status': 'waiting', 'warnings': [], 'complete': False}
        assert client.post(path, headers=hh).status_code == 409 and calls == []
        assert client.post(path).status_code == 403  # cookie sans Origin ni CSRF
        join('alice')
        checker.result = RuntimeError('gm-agents down')
        assert client.post(path, headers=hh).json() == {'status': 'unavailable', 'warnings': [], 'complete': False,
                                                         'stale': False}
        checker.result = Checker.result  # en panne, le contrôle peut être refait
        warned = {'status': 'checked', 'warnings': [{'theme': 'torture', 'label': 'Torture'}], 'complete': True,
                  'stale': False}
        assert client.post(path, headers=hh).json() == warned and client.get(path).json() == warned
        assert calls[-1] == (game['campaign_id'], 'codex:scenario/brumes', 'fr', calls[0][3]) and len(calls) == 2
        # Même groupe (après une adaptation du scénario) : le contrôle est refait.
        checker.result = {'status': 'checked', 'warnings': [], 'free_text': 'none'}
        assert client.post(path, headers=hh).json()['warnings'] == [] and len(calls) == 3
        # Un joueur arrive : refaire le contrôle le désignerait. Le verdict est gardé, marqué ancien, sans appel.
        checker.result = {'status': 'checked', 'warnings': [{'theme': 'gore'}], 'free_text': 'none'}
        join('bob')
        stale = {'status': 'checked', 'warnings': [], 'complete': True, 'stale': True}
        assert client.post(path, headers=hh).json() == stale and client.get(path).json() == stale and len(calls) == 3
        client.cookies.clear()
        ah = test_games.login(client, 'alice')
        assert client.get(path).status_code == 404  # un joueur ne voit ni ne lance le contrôle de l'hôte
        assert client.post(path, headers=ah).status_code == 404
        table = {'sub': 'service/table', 'token_use': 'service', 'scope': ['hub:read'], 'campaigns': {}}
        with pytest.raises(AccountError):  # un service, même alloué MJ, n'obtient pas le contrôle de l'hôte
            app.state.games.run_limits_check(table, game['session_id'], 'rid')
        client.cookies.clear()
        free = test_games.launch(client, test_games.login(client, 'hote'), scenario=None)
        assert client.get('/api/v1/games/'+free['session_id'].split('/')[1]+'/limits-check').json() == {
            'status': 'no_scenario', 'warnings': [], 'complete': True}
    next(hub, None)


def test_launch_check_reaches_gm_agents_as_the_host_with_a_read_token(tmp_path):
    import httpx
    from test_campaign_model import world
    from rpg_hub.identity.claims import verify_token
    fixture = world.__wrapped__(tmp_path)
    app, client, user, campaign, _ = next(fixture)
    seen = []

    def upstream(request):
        seen.append(request)
        claims = verify_token(request.headers['Authorization'].removeprefix('Bearer '), app.state.issuer.jwks(),
                              issuer=ORIGIN, audience='rpg-gm-agents')
        assert claims['sub'] == user.id and claims['scope'] == ['gm-agents:launch_check']
        assert request.method == 'POST' and request.url.path == '/api/v1/campaigns/'+campaign.id.split('/')[1]+'/launch-check'
        assert request.content and b'codex:scenario/brumes' in request.content
        return httpx.Response(200, json={'status': 'checked', 'warnings': [{'theme': 'gore'}], 'free_text': 'none'})

    app.state.dependencies.transport = httpx.MockTransport(upstream)
    actor = {'sub': user.id, 'token_use': 'user'}
    assert app.state.dependencies.launch_check(campaign.id, 'codex:scenario/brumes', 'fr', actor, 'rid')['warnings'] == [
        {'theme': 'gore'}]
    app.state.dependencies.transport = httpx.MockTransport(lambda request: httpx.Response(500))
    with pytest.raises(AccountError):
        app.state.dependencies.launch_check(campaign.id, 'codex:scenario/brumes', 'fr', actor, 'rid')
    next(fixture, None)


def test_player_routes_take_the_cookie_only_and_csrf_guards_every_change(setup):
    """Un jeton Bearer (même du joueur) ou un service n'ouvre jamais « Mes limites » ; Origin et CSRF obligatoires."""
    app, (gm, alice, outsider), campaign = setup
    app.state.issuer.rotate()
    cid = campaign.id.split('/')[1]
    app.state.limits.save(alice, [{'type': 'line', 'text': SECRET}])
    with TestClient(app, base_url=ORIGIN) as client:
        for path in ('/api/v1/me/limits', '/api/v1/me/campaigns/'+cid+'/limits'):
            response = client.get(path, headers=token(app, 'alice'))
            assert response.status_code == 401 and SECRET not in response.text
            assert client.put(path, json={'items': []}, headers=token(app, 'alice')).status_code in (401, 403)
        headers = browser(client, app, 'alice')
        for path in ('/api/v1/me/limits', '/api/v1/me/campaigns/'+cid+'/limits'):
            assert client.put(path, json={'items': []}).status_code == 403  # ni Origin ni CSRF
            assert client.put(path, json={'items': []}, headers={'Origin': ORIGIN}).status_code == 403
            assert client.put(path, json={'items': []}, headers={**headers, 'Origin': 'https://evil.test'}).status_code == 403
        assert client.delete('/api/v1/me/campaigns/'+cid+'/limits', headers={'Origin': ORIGIN}).status_code == 403
        assert app.state.limits.mine(alice)['items'][0]['text'] == SECRET


def test_a_host_never_gets_the_launch_check_scope_from_the_browser_flow(setup):
    """Le contrôle de gm-agents n'est ouvert qu'au jeton signé par le hub (verdict gardé par groupe) : /auth/token ne
    l'émet jamais, même au MJ de la campagne, sinon l'hôte le relancerait après chaque arrivée."""
    from rpg_hub.identity.claims import verify_token
    app, (gm, alice, outsider), campaign = setup
    app.state.issuer.rotate()
    _, cookie = app.state.accounts.login('admin', PASSWORD, 'scope-test')
    token = app.state.issuer.user_token(cookie, 'rpg-gm-agents')['access_token']
    claims = verify_token(token, app.state.issuer.jwks(), issuer=ORIGIN, audience='rpg-gm-agents')
    assert campaign.id in claims['campaigns'] and 'gm-agents:read' in claims['scope']
    assert 'gm-agents:launch_check' not in claims['scope']


def test_table_service_reads_only_the_line_themes_for_random_tables(setup, caplog):
    """Tables aléatoires, lot 5 (TA-9) : le tirage du MJ humain sur la table écarte les thèmes sur la ligne d'un joueur.
    Le service table (alloué MJ) ne lit que les identifiants de ces thèmes : ni voile, ni texte libre, ni joueur."""
    app, (gm, alice, outsider), campaign = setup
    plan(app, gm, campaign)
    app.state.issuer.rotate()
    cid = campaign.id.split('/')[1]
    caplog.set_level(logging.DEBUG)
    with TestClient(app, base_url=ORIGIN) as client:
        path = '/api/v1/campaigns/'+cid+'/limits/lines'
        table_service = machine(app, gm, campaign, scopes=('hub:read',), service='table')
        ai = machine(app, gm, campaign, scopes=('hub:read',))
        assert client.get(path, headers=table_service).json() == {'lines': []}
        as_user(client, app, 'alice', 'PUT', '/api/v1/me/campaigns/'+cid+'/limits', json={'items': [
            {'type': 'line', 'text': SECRET}, {'type': 'line', 'theme': 'spiders-insects'}, {'type': 'veil', 'theme': 'gore'},
            {'type': 'line', 'theme': 'torture'}]})
        for headers in (table_service, ai):
            response = client.get(path, headers=headers)
            # Ordre du catalogue des thèmes, jamais celui des joueurs.
            assert response.status_code == 200 and response.json() == {'lines': [t for t in THEMES if t in ('torture', 'spiders-insects')]}
            assert SECRET not in response.text and 'gore' not in response.text and alice['sub'] not in response.text
        # Ni l'hôte, ni un joueur, ni un service sans hub:read.
        for username in ('admin', 'alice', 'outside'):
            assert client.get(path, headers=token(app, username)).status_code in (403, 404)
        assert client.get(path, headers=machine(app, gm, campaign, scopes=('hub:append',), service='table')).status_code == 403
    logged = ' '.join(repr(record.__dict__) for record in caplog.records)
    assert SECRET not in logged and 'torture' not in logged and 'spiders-insects' not in logged
