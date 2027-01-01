"""Télé rattachée par l'hôte (P-5), création depuis « Rejoindre » (R-1/R-2), univers sans règles (R-4) et prêts-à-jouer
du scénario (R-5), avec le VRAI `Platform` du hub face à des services simulés au niveau HTTP (tests/fake_services.py)."""
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from sqlmodel import Session

from rpg_hub.api.app import create_app
from rpg_hub.config import Settings
from rpg_hub.core.accounts import AccountError
from rpg_hub.core.sessions import GameSession
from fake_services import FakeServices, MODULE_EDITION, RULES_EDITION, TEXT_EDITION, module_pregens

ORIGIN = 'https://hub.test'
PASSWORD = 'A-private-long-password'


@pytest.fixture
def hub(tmp_path):
    app = create_app(Settings(tmp_path, 'sqlite:///' + str(tmp_path / 'hub.sqlite'), origin=ORIGIN))
    accounts = app.state.accounts
    host = accounts.bootstrap('hote', PASSWORD)
    for name in ('alice', 'bob'):
        accounts.register(name, PASSWORD, accounts.invite(host.id))
    app.state.issuer.rotate()
    fake = FakeServices(app.state.issuer, ORIGIN)
    app.state.platform.transport = app.state.dependencies.transport = fake.transport
    clients = {}
    with TestClient(app, base_url=ORIGIN) as client:
        for name in ('hote', 'alice', 'bob'):
            c = client if name == 'hote' else TestClient(app, base_url=ORIGIN)
            response = c.post('/api/v1/auth/login', headers={'Origin': ORIGIN}, json={'username': name, 'password': PASSWORD})
            c.headers.update({'Origin': ORIGIN, 'X-CSRF-Token': response.json()['csrf_token']})
            clients[name] = c
        yield app, fake, clients


def launch(client, universe='demo', edition=RULES_EDITION, scenario='crypte', lang='fr'):
    body = {'universe_ref': 'codex:universe/' + universe, 'edition_id': edition, 'gm_type': 'ai', 'expected_players': 2,
            'lang': lang}
    if scenario:
        body['scenario'] = {'id': 'codex:scenario/' + scenario, 'name': scenario.capitalize()}
    response = client.post('/api/v1/games', json=body)
    assert response.status_code == 201, response.text
    game = response.json()
    return game, game['session_id'].removeprefix('session/')


def join(client, game):
    assert client.post('/api/v1/join', json={'token': game['join_url'].rsplit('/', 1)[1]}).status_code == 200


def me(client):
    return client.get('/api/v1/auth/me').json()['user']['id']


def test_host_attaches_and_detaches_a_tv_others_are_refused(hub):
    app, fake, c = hub
    game, ident = launch(c['hote'])
    assert game['tvs'] == [] and game['tvs_unavailable'] is False
    assert 'tv_code' not in game['table'] and game['table']['tv_url'] == 'https://table.jdr.yvenat.eu/tv'
    join(c['alice'], game)
    # Joueur et inconnu : ni rattacher, ni détacher, ni voir le salon ; la table n'est même pas appelée.
    before = len(fake.calls)
    for name in ('alice', 'bob'):
        assert c[name].post(f'/api/v1/games/{ident}/tv', json={'code': '4F7K2M'}).status_code == 404
        assert c[name].delete(f'/api/v1/games/{ident}/tv/{uuid4()}').status_code == 404
    assert len(fake.calls) == before and '4F7K2M' in fake.tv_codes
    assert c['hote'].post(f'/api/v1/games/{ident}/tv', json={'code': '4F7K2M'}, headers={'X-CSRF-Token': 'x'}).status_code == 403
    paired = c['hote'].post(f'/api/v1/games/{ident}/tv', json={'code': ' 4f-7k-2m '})
    assert paired.status_code == 200, paired.text
    tvs = paired.json()['tvs']
    assert len(tvs) == 1 and set(tvs[0]) == {'id', 'paired_at', 'last_seen_at'}
    call = [x for x in fake.calls if x[0] == 'table' and x[1] == 'POST' and x[2].endswith('/tv-pairings')][-1]
    assert call[2] == f'/api/v1/sessions/{ident}/tv-pairings' and call[3] == {'code': '4F7K2M'}
    assert c['hote'].get('/api/v1/games/' + ident).json()['tvs'] == tvs
    # Code inconnu ou expiré : erreur claire pour l'écran ; trop d'essais : 429.
    unknown = c['hote'].post(f'/api/v1/games/{ident}/tv', json={'code': 'ZZZZZZ'})
    assert unknown.status_code == 422 and unknown.json()['error']['details'] == [{'code': 'tv_code_unknown'}]
    assert c['hote'].post(f'/api/v1/games/{ident}/tv', json={'code': 'trop-long-code'}).status_code == 422
    # ES-5 : six caractères ; un ancien code à quatre caractères est refusé sans appeler la table.
    before = len(fake.calls)
    short = c['hote'].post(f'/api/v1/games/{ident}/tv', json={'code': '4F7K'})
    assert short.status_code == 422 and short.json()['error']['details'] == [{'code': 'tv_code_unknown'}]
    assert len(fake.calls) == before
    # Seul error.code de l'enveloppe de la table compte : un autre 404 (session inconnue…) reste un refus générique.
    import httpx
    from fake_services import envelope
    table = fake.table
    for body in (envelope('not_found'), {'detail': 'tv_code_unknown'}):
        fake.table = lambda *args, body=body: httpx.Response(404, json=body)
        assert c['hote'].post(f'/api/v1/games/{ident}/tv', json={'code': 'Q9TV3P'}).json()['error']['details'] == [
            {'code': 'dependency_refused'}]
    fake.table = table
    fake.failures[ident] = 10
    limited = c['hote'].post(f'/api/v1/games/{ident}/tv', json={'code': 'Q9TV3P'})
    assert limited.status_code == 429 and limited.json()['error']['details'] == [{'code': 'tv_rate_limited'}]
    assert limited.headers['Retry-After'] == '60'
    detached = c['hote'].delete(f'/api/v1/games/{ident}/tv/{tvs[0]["id"]}')
    assert detached.status_code == 200 and detached.json()['tvs'] == []
    assert c['hote'].delete(f'/api/v1/games/{ident}/tv/{tvs[0]["id"]}').status_code == 200  # déjà détachée
    # Table injoignable : le salon reste lisible, sans télés.
    fake.down.add('table')
    view = c['hote'].get('/api/v1/games/' + ident).json()
    assert view['tvs'] == [] and view['tvs_unavailable'] is True
    assert c['hote'].post(f'/api/v1/games/{ident}/tv', json={'code': 'Q9TV3P'}).status_code == 503


def test_hosted_games_lists_only_unfinished_games_one_hosts(hub):
    app, fake, c = hub
    first, _ = launch(c['hote'])
    second, _ = launch(c['hote'], scenario=None)
    join(c['alice'], first)
    assert c['alice'].get('/api/v1/games', params={'role': 'host'}).json()['items'] == []
    assert c['hote'].get('/api/v1/games').status_code == 422
    with Session(app.state.accounts.engine) as db:
        row = db.get(GameSession, second['session_id']); row.state = 'closed'; db.add(row); db.commit()
    assert c['hote'].get('/api/v1/games', params={'role': 'host'}).json()['items'] == [
        {'session_id': first['session_id'], 'name': 'Crypte', 'state': 'open'}]


def test_seat_links_to_character_creation_with_return_to(hub):
    app, fake, c = hub
    game, ident = launch(c['hote'])
    join(c['alice'], game)
    seat = c['alice'].get(f'/api/v1/games/{ident}/seat').json()
    for key, path in (('create_url', '/characters/new'), ('describe_url', '/characters/describe')):
        url = urlsplit(seat[key])
        assert url.scheme + '://' + url.netloc + url.path == 'https://characters.jdr.yvenat.eu' + path
        assert parse_qs(url.query) == {'campaign_ref': [game['campaign_id']], 'universe_ref': ['codex:universe/demo'],
                                       'edition_id': [RULES_EDITION], 'return_to': [f'/games/{ident}/seat']}


def test_scenario_pregen_is_created_in_the_players_name_and_stays_theirs(hub):
    app, fake, c = hub
    game, ident = launch(c['hote'])
    join(c['alice'], game)
    seat = c['alice'].get(f'/api/v1/games/{ident}/seat').json()
    assert seat['sheet_mode'] == 'rules'
    # Variante règles : seul le prêt-à-jouer avec ses trois références est proposé, jamais la liste fixe.
    assert seat['pregens'] == [{'id': 'ysolde', 'name': 'Ysolde', 'label': None, 'summary': 'Garde du phare, ne recule jamais.',
                                'class_ref': 'class/fighter', 'species_ref': 'species/dwarf',
                                'background_ref': 'background/soldier', 'has_portrait': True}]
    seated = c['alice'].put(f'/api/v1/games/{ident}/seat', json={'pregen': 'ysolde'})
    assert seated.status_code == 200, seated.text
    alice = me(c['alice'])
    [sheet] = fake.sheets.values()
    assert sheet['owner_sub'] == alice and sheet['name'] == 'Ysolde' and sheet['campaign_ref'] == game['campaign_id']
    assert sheet['description'] == 'Garde du phare, ne recule jamais.'
    assert sheet['data']['creation']['class_ref'] == 'class/fighter' and sheet['data']['creation']['species_ref'] == 'species/dwarf'
    assert seated.json()['character_ref'] == 'characters:' + sheet['id'] and seated.json()['status'] == 'ready'
    base = '/api/v1/characters/' + sheet['id'].split('/')[1]
    # Le portrait n'est pas lancé en aveugle : le joueur passe par l'étape portrait de rpg-characters (R-3), consigne
    # préremplie, qui associe l'image à sa fiche puis le ramène sur ce siège.
    # YVE-537 : le même calcul que la démo (rpg-characters, équipement de départ), armure de départ portée.
    assert [x[2] for x in fake.calls if x[0] == 'characters' and x[1] == 'POST'] == ['/api/v1/characters/pregen', base + '/state']
    assert fake.initialized[sheet['id']]['wear_armor'] is True
    step = urlsplit(seated.json()['portrait_step_url'])
    assert step.path == '/characters/' + sheet['id'].split('/')[1] + '/portrait-step'
    assert parse_qs(step.query) == {'lang': ['fr'], 'prompt': ['Naine en armure, lanterne à la main'],
                                    'return_to': parse_qs(urlsplit(seated.json()['create_url']).query)['return_to']}
    assert c['alice'].get(f'/api/v1/games/{ident}/seat').json().get('portrait_step_url') is None
    # Le scénario est lu dans la version d'univers de la campagne, avec le jeton de l'hôte (pas celui du joueur) ;
    # la fiche, elle, est créée avec celui du joueur.
    assert {x[4] for x in fake.calls if '/entities/scenario/' in x[2]} == {me(c['hote'])}
    assert {x[4] for x in fake.calls if x[0] == 'characters' and x[1] == 'POST'} == {alice}
    assert c['alice'].put(f'/api/v1/games/{ident}/seat', json={'pregen': 'guerriere-naine'}).status_code == 422
    assert c['alice'].put(f'/api/v1/games/{ident}/seat', json={'pregen': 'Pas Un Id'}).status_code == 422
    # « Reste sa propriété » : la campagne se détache, la fiche est proposée dans une nouvelle partie du même univers ;
    # rpg-characters garde une seule histoire de campagne par fiche : le rattachement est refusé, le hub en ouvre la suite.
    fake.detach(sheet['id'])
    later, later_ident = launch(c['hote'], scenario='vide')
    join(c['alice'], later)
    view = c['alice'].get(f'/api/v1/games/{later_ident}/seat').json()
    assert view['characters'] == [{'ref': 'characters:' + sheet['id'], 'name': 'Ysolde', 'in_campaign': False,
                                   'continuation': False}]  # la liste ne dit rien de l'histoire : repli au refus
    assert [p['id'] for p in view['pregens']] == ['guerriere-naine', 'magicien-humain']  # scénario sans prêts-à-jouer
    assert c['bob'].get(f'/api/v1/games/{later_ident}/seat').status_code == 404
    seated = c['alice'].put(f'/api/v1/games/{later_ident}/seat', json={'character_ref': 'characters:' + sheet['id']})
    assert seated.status_code == 200, seated.text
    [suite] = [s for s in fake.sheets.values() if s.get('continued_from') == 'characters:' + sheet['id']]
    assert seated.json()['character_ref'] == 'characters:' + suite['id'] and seated.json()['status'] == 'ready'
    assert suite['owner_sub'] == alice and suite['campaign_ref'] == later['campaign_id'] and suite['name'] == 'Ysolde'
    assert suite['portrait_asset'] is None and sheet['campaign_ref'] is None  # la source reste à Alice, intacte
    calls = [x[2] for x in fake.calls if x[0] == 'characters' and x[1] in ('PATCH', 'POST')][-2:]
    assert calls == [base + '/campaign', base + '/continuations']
    assert not any(x[2].endswith('/portrait-jobs') for x in fake.calls[-8:])  # pas de portrait pour une suite
    # La source déjà continuée ici n'est plus proposée : sa suite l'est.
    assert c['alice'].get(f'/api/v1/games/{later_ident}/seat').json()['characters'] == [
        {'ref': 'characters:' + suite['id'], 'name': 'Ysolde', 'in_campaign': True, 'continuation': False}]


def test_sheet_of_another_campaign_is_continued_archived_and_foreign_ones_are_hidden(hub):
    app, fake, c = hub
    first, first_ident = launch(c['hote'])
    join(c['alice'], first)
    c['alice'].put(f'/api/v1/games/{first_ident}/seat', json={'pregen': 'ysolde'})
    [sheet] = fake.sheets.values()
    alice = me(c['alice'])
    for suffix, extra in (('1', {'archived_at': '2026-11-01T00:00:00Z'}), ('2', {'universe_ref': 'codex:universe/songe'}),
                          ('3', {'edition_id': 'autre'}), ('4', {'owner_sub': 'user/autre'})):
        ident = '00000000-0000-4000-8000-00000000000' + suffix
        fake.sheets[ident] = {'id': 'character/' + ident, 'name': 'Caché', 'owner_sub': alice, 'version': 1,
                              'edition_id': RULES_EDITION, 'universe_ref': None, 'campaign_ref': None, **extra}
    second, ident = launch(c['hote'], scenario='vide')
    join(c['alice'], second)
    view = c['alice'].get(f'/api/v1/games/{ident}/seat').json()
    assert view['characters'] == [{'ref': 'characters:' + sheet['id'], 'name': 'Ysolde', 'in_campaign': False,
                                   'continuation': True}]
    assert c['alice'].put(f'/api/v1/games/{ident}/seat', json={'character_ref': 'characters:character/00000000-0000-4000-8000-000000000001'}).status_code == 422
    seated = c['alice'].put(f'/api/v1/games/{ident}/seat', json={'character_ref': 'characters:' + sheet['id']})
    assert seated.status_code == 200, seated.text
    suite = fake.sheets[seated.json()['character_ref'].split('/')[-1]]
    assert suite['continued_from'] == 'characters:' + sheet['id'] and suite['owner_sub'] == alice
    assert sheet['campaign_ref'] == first['campaign_id']  # la fiche d'origine reste dans sa campagne
    assert not any(x[2].endswith('/campaign') for x in fake.calls if x[1] == 'PATCH')
    # Deuxième suite de la même fiche dans la même campagne : refusée par rpg-characters (409).
    assert c['alice'].put(f'/api/v1/games/{ident}/seat', json={'character_ref': 'characters:' + sheet['id']}).status_code == 409


def test_pregen_seat_never_depends_on_media_and_host_cannot_take_a_seat(hub):
    app, fake, c = hub
    fake.portrait_fails = True
    game, ident = launch(c['hote'])
    join(c['alice'], game)
    seated = c['alice'].put(f'/api/v1/games/{ident}/seat', json={'pregen': 'ysolde'}).json()
    assert seated['status'] == 'ready' and seated['portrait_step_url']
    assert not any(x[2].endswith('/portrait-jobs') for x in fake.calls)  # la génération est faite par le joueur, à l'étape
    assert c['bob'].put(f'/api/v1/games/{ident}/seat', json={'pregen': 'ysolde'}).status_code == 404


def test_no_scenario_falls_back_to_fixed_archetypes(hub):
    app, fake, c = hub
    game, ident = launch(c['hote'], scenario=None)
    join(c['alice'], game)
    assert [p['id'] for p in c['alice'].get(f'/api/v1/games/{ident}/seat').json()['pregens']] == ['guerriere-naine',
                                                                                                  'magicien-humain']
    assert c['alice'].put(f'/api/v1/games/{ident}/seat', json={'pregen': 'magicien-humain'}).status_code == 200
    [sheet] = fake.sheets.values()
    assert sheet['name'] == 'Elarion' and sheet['data']['creation']['class_ref'] == 'class/wizard'
    assert not any(x[2].endswith('/portrait-jobs') for x in fake.calls)


def test_universe_without_rules_plays_with_text_sheets(hub):
    app, fake, c = hub
    game, ident = launch(c['hote'], 'songe', TEXT_EDITION, 'reve')
    join(c['alice'], game)
    seat = c['alice'].get(f'/api/v1/games/{ident}/seat').json()
    assert seat['sheet_mode'] == 'text' and [p['id'] for p in seat['pregens']] == ['conteuse']
    assert 'edition_id=' + TEXT_EDITION in seat['create_url']
    seated = c['alice'].put(f'/api/v1/games/{ident}/seat', json={'pregen': 'conteuse'})
    assert seated.status_code == 200, seated.text
    [sheet] = fake.sheets.values()
    assert sheet['sheet_mode'] == 'text' and sheet['data'] == {'text_sheet': 'Mira, conteuse. Atouts : mémoire, charme.'}
    assert sheet['owner_sub'] == me(c['alice']) and sheet['edition_id'] == TEXT_EDITION
    assert not any(x[2].endswith('/state') or 'character-mechanics' in x[2] for x in fake.calls)
    # Sans prêts-à-jouer dans le scénario, la liste fixe sert aussi en texte seul.
    other, other_ident = launch(c['hote'], 'songe', TEXT_EDITION, None)
    join(c['alice'], other)
    assert c['alice'].put(f'/api/v1/games/{other_ident}/seat', json={'pregen': 'guerriere-naine'}).status_code == 200
    assert [s['data'] for s in fake.sheets.values()][-1] == {'text_sheet': 'Guerrière naine. Solide, protège le groupe au contact.'}


def test_module_edition_plays_ready_made_rules_sheets(hub):
    """YVE-505 : une édition dont le module de règles fournit la création (Starfinder 2e) propose les prêts-à-jouer en
    variante règles ; rpg-characters choisit les options depuis le module, sans catalogue ni état de jeu 5e."""
    app, fake, c = hub
    game, ident = launch(c['hote'], 'kepler', MODULE_EDITION, 'panne')
    join(c['alice'], game)
    seat = c['alice'].get(f'/api/v1/games/{ident}/seat').json()
    assert seat['sheet_mode'] == 'rules' and [p['id'] for p in seat['pregens']] == ['mecanicienne']
    assert (seat['pregens'][0]['class_ref'], seat['pregens'][0]['species_ref']) == ('class/operative', 'ancestry/human')
    assert 'edition_id=' + MODULE_EDITION in seat['create_url']
    seated = c['alice'].put(f'/api/v1/games/{ident}/seat', json={'pregen': 'mecanicienne'})
    assert seated.status_code == 200, seated.text
    [sheet] = fake.sheets.values()
    assert sheet['data'] == {'module_choices': {'class_ref': 'class/operative', 'ancestry_ref': 'ancestry/human',
                                                'background_ref': 'background/bounty-hunter'}}
    assert sheet['owner_sub'] == me(c['alice']) and sheet['edition_id'] == MODULE_EDITION
    assert sheet['description'] == 'Mécanicienne de bord.'
    assert not any(x[2].endswith('/state') or 'character-mechanics' in x[2] for x in fake.calls)
    # Sans prêt-à-jouer au profil du module, la liste fixe (5e) ne s'applique pas : aucun prêt-à-jouer proposé.
    fake.scenarios['kepler']['panne'] = module_pregens()[1:]
    other, other_ident = launch(c['hote'], 'kepler', MODULE_EDITION, 'panne')
    join(c['alice'], other)
    assert c['alice'].get(f'/api/v1/games/{other_ident}/seat').json()['pregens'] == []


def test_universe_dependency_accepts_only_a_rules_404(hub):
    app, fake, c = hub
    actor = {'sub': me(c['hote']), 'token_use': 'user'}
    check = app.state.dependencies.universe
    check('codex:universe/songe', TEXT_EDITION, actor, str(uuid4()))
    with pytest.raises(AccountError) as error:  # l'univers doit exister AVEC cette édition
        check('codex:universe/demo', TEXT_EDITION, actor, str(uuid4()))
    assert error.value.status == 422
    with pytest.raises(AccountError):
        check('codex:universe/absent', TEXT_EDITION, actor, str(uuid4()))
    fake.down.add('rules')  # une panne des règles n'est pas « sans règles »
    with pytest.raises(AccountError) as error:
        check('codex:universe/songe', TEXT_EDITION, actor, str(uuid4()))
    assert error.value.status == 503
    assert c['hote'].post('/api/v1/games', json={'universe_ref': 'codex:universe/demo', 'edition_id': RULES_EDITION}).status_code == 503


def test_rules_404_on_a_mechanics_edition_is_an_outage_not_a_text_sheet(hub):
    app, fake, c = hub
    game, ident = launch(c['hote'], lang='en')
    join(c['alice'], game)
    view = c['alice'].get(f'/api/v1/games/{ident}/seat').json()
    assert fake.scenario_langs == ['en'] and [p['id'] for p in view['pregens']] == ['ysolde']  # langue de la partie
    fake.editions.discard(RULES_EDITION)
    view = c['alice'].get(f'/api/v1/games/{ident}/seat')
    assert view.status_code == 200 and view.json()['sheet_mode'] == 'rules'
    seated = c['alice'].put(f'/api/v1/games/{ident}/seat', json={'pregen': 'ysolde'})
    assert seated.status_code == 503 and not fake.sheets
    # Même règle à la création de la partie : pas de partie « en texte seul » sur une édition à mécanique.
    with pytest.raises(AccountError) as error:
        app.state.dependencies.universe('codex:universe/demo', RULES_EDITION, {'sub': me(c['hote']), 'token_use': 'user'},
                                        str(uuid4()))
    assert error.value.status == 503
