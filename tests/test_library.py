"""Partage d'univers, lot 4 (PU-22 à PU-25) : bibliothèque publique (que du public, que du publié avec déclaration de
droits), avis et campagnes jouées, signalement lisible de l'admin seul, retrait et avertissement."""
import pytest

from rpg_hub.core.campaigns import Campaign
from sqlmodel import Session

from tests.test_universe_creators import PASSWORD, browser, setup as creators_setup  # noqa: F401
from tests.test_universe_sharing import SharingCodex


class LibraryCodex(SharingCodex):
    """Le codex avec `GET /api/v1/library` : ce qui est public, avec sa fiche (contrat proposé sur YVE-479)."""

    def __init__(self):
        super().__init__()
        self.items, self.orphans, self.library_calls, self.withdrawals = [], [], [], []

    def call(self, service, method, path, user_id, request_id, *, body=None, params=None, anonymous=False):
        if path == '/api/v1/library':
            self.library_calls.append((user_id, params))
            return {'items': self.items, 'orphan_scenarios': self.orphans}
        if path.endswith('/withdrawal'):  # retrait : privé, et plus de `public` (le vrai codex le refuse ensuite)
            self.withdrawals.append((user_id, path, body))
            keys = [body['scenario_id']] if body['scenario_id'] else [''] + [k for k, v in self.level.items() if v == 'public']
            self.level.update({key: 'private' for key in keys})
            return {'withdrawn': body['withdrawn'], 'level': 'private'}
        return super().call(service, method, path, user_id, request_id, body=body, params=params, anonymous=anonymous)


def fiche(ident, owner, **more):
    return {'id': ident, 'owner_sub': owner, 'name': {'text': ident.title()}, 'description': {'text': 'Un résumé.'},
            'edition_id': 'srd-5.2.1', 'rules_system': None, 'genre': ['fantasy'], 'cover': 'asset/aube',
            'recommended_level': 3, 'share_level': 'public', 'scenarios': [], **more}


@pytest.fixture
def setup(creators_setup):  # noqa: F811
    app, users, secrets, creators = creators_setup
    codex = LibraryCodex()
    codex.owners = creators.owners
    app.state.platform = app.state.universes.platform = app.state.library.platform = codex
    return app, users, codex


def publish(app, owner='celia', scenario=None, declared=True):
    return browser(app, owner).put('/api/v1/universes/aube/sharing', json={
        'level': 'public', 'scenario_id': scenario, **({'rights_declaration': True} if declared else {})})


def test_no_publication_without_the_rights_declaration(setup):
    app, users, codex = setup
    refused = publish(app, declared=False)
    assert refused.status_code == 422 and 'rights_declaration_required' in refused.text
    assert codex.level == {}  # rien n'a changé dans le codex
    assert browser(app, 'celia').put('/api/v1/universes/aube/sharing', json={'level': 'public', 'rights_declaration': False}).status_code == 422
    assert publish(app, scenario='scenario/brume', declared=False).status_code == 422
    assert browser(app, 'celia').put('/api/v1/universes/aube/sharing', json={'level': 'people'}).status_code == 200  # sans publier
    assert publish(app).status_code == 200 and codex.level[''] == 'public'
    kept = browser(app, 'celia').get('/api/v1/universes/aube/sharing').json()['publications']
    assert [(p['scenario_id'], p['status']) for p in kept] == [(None, 'published')] and kept[0]['declared_at']


def test_library_shows_only_what_is_public_and_published(setup):
    app, users, codex = setup
    codex.owners['universe/brume'] = users['cora'].id
    brume = fiche('universe/brume', users['cora'].id)  # public dans le codex, jamais publié avec déclaration
    aube = fiche('universe/aube', users['celia'].id, scenarios=[
        {'id': 'scenario/brume', 'name': {'text': 'Brume'}, 'summary': {'text': 'Résumé'},
         'sensitive_themes': [{'theme': 'horror', 'treatment': 'veil'}], 'notes_mj': 'secret'},
        {'id': 'scenario/prive', 'name': {'text': 'Privé'}, 'sensitive_themes': []}], notes='secret du MJ')
    people = fiche('universe/lune', users['eve'].id, share_level='people')
    codex.items = [brume, aube, people]
    eve = browser(app, 'eve')
    assert eve.get('/api/v1/library').json()['items'] == []  # rien n'est publié avec une déclaration
    assert publish(app).status_code == 200 and publish(app, scenario='scenario/brume').status_code == 200
    page = eve.get('/api/v1/library').json()
    assert [item['universe_id'] for item in page['items']] == ['universe/aube']
    card = page['items'][0]
    assert card['scenarios'] == [{'universe_id': 'universe/aube', 'scenario_id': 'scenario/brume', 'name': 'Brume',
                                  'summary': 'Résumé', 'sensitive_themes': ['horror']}]  # le scénario non publié n'y est pas
    assert {key: card[key] for key in ('name', 'summary', 'genre', 'cover', 'sensitive_themes', 'recommended_level', 'systems')} == {
        'name': 'Universe/Aube', 'summary': 'Un résumé.', 'genre': ['fantasy'], 'cover': 'asset/aube',
        'sensitive_themes': ['horror'], 'recommended_level': 3, 'systems': ['srd-5.2.1']}
    assert card['creator'] == {'user_id': users['celia'].id, 'username': 'celia'}
    assert 'secret' not in str(page)
    assert codex.library_calls[-1][0] == users['eve'].id  # lu avec le jeton du membre, jamais une vue du hub
    codex.items[1]['share_level'] = 'people'  # repassé hors public dans le codex : la bibliothèque le suit
    assert eve.get('/api/v1/library').json()['items'] == []
    assert eve.get('/api/v1/library', params={'genre': 'Not valid'}).status_code == 422


def test_unpublishing_and_orphan_public_scenarios(setup):
    app, users, codex = setup
    codex.items = [fiche('universe/aube', users['celia'].id)]
    codex.orphans = [{'universe_id': 'universe/aube', 'id': 'scenario/solo', 'name': {'text': 'Solo'}, 'summary': {'text': 'S'},
                      'sensitive_themes': ['violence'], 'secret': 'x'}]
    assert publish(app, scenario='scenario/solo').status_code == 200
    page = browser(app, 'eve').get('/api/v1/library').json()
    assert page['items'] == [] and page['orphan_scenarios'] == [
        {'universe_id': 'universe/aube', 'scenario_id': 'scenario/solo', 'name': 'Solo', 'summary': 'S', 'sensitive_themes': ['violence']}]
    publish(app)
    assert len(browser(app, 'eve').get('/api/v1/library').json()['items']) == 1
    assert browser(app, 'celia').put('/api/v1/universes/aube/sharing', json={'level': 'private'}).status_code == 200
    assert browser(app, 'eve').get('/api/v1/library').json()['items'] == []


def test_reviews_and_campaigns_played(setup):
    app, users, codex = setup
    codex.items = [fiche('universe/aube', users['celia'].id)]
    publish(app)
    cora, eve = browser(app, 'cora'), browser(app, 'eve')
    assert cora.put('/api/v1/library/aube/review', json={'rating': 5, 'comment': 'Superbe'}).status_code == 200
    assert eve.put('/api/v1/library/aube/review', json={'rating': 3}).status_code == 200
    assert cora.put('/api/v1/library/aube/review', json={'rating': 4, 'comment': 'Superbe'}).status_code == 200  # un seul avis par membre
    for bad in ({'rating': 0}, {'rating': 6}, {'rating': 3, 'comment': 'x'*1001}, {}):
        assert cora.put('/api/v1/library/aube/review', json=bad).status_code == 422
    assert browser(app, 'celia').put('/api/v1/library/aube/review', json={'rating': 5}).status_code == 403  # pas sur son univers
    assert cora.put('/api/v1/library/inconnu/review', json={'rating': 5}).status_code == 404
    with Session(app.state.accounts.engine) as session:
        for ref in ('codex:universe/aube', 'codex:universe/aube', 'codex:universe/autre'):
            session.add(Campaign(owner_id=users['cora'].id, names={'fr': 'x'}, universe_ref=ref, edition_id='srd-5.2.1'))
        session.commit()
    card = eve.get('/api/v1/library').json()['items'][0]
    assert (card['rating'], card['reviews'], card['campaigns']) == (3.5, 2, 2)
    listed = eve.get('/api/v1/library/aube/reviews').json()['items']
    assert sorted((r['username'], r['rating']) for r in listed) == [('cora', 4), ('eve', 3)]
    assert eve.delete('/api/v1/library/aube/review').status_code == 200 and eve.delete('/api/v1/library/aube/review').status_code == 404
    assert eve.get('/api/v1/library').json()['items'][0]['reviews'] == 1


def report(client, **more):
    return client.post('/api/v1/library/aube/reports', json={'reason': 'rights', 'comment': 'Monde d\'un éditeur', **more})


def admin_id(app):
    from rpg_hub.core.accounts import User
    from sqlmodel import select
    with Session(app.state.accounts.engine) as session:
        return session.exec(select(User).where(User.username == 'admin')).one().id


def admin_client(app):
    from tests.test_universe_creators import ORIGIN
    from fastapi.testclient import TestClient
    client = TestClient(app, base_url=ORIGIN, headers={'Origin': ORIGIN})
    response = client.post('/api/v1/auth/login', json={'username': 'admin', 'password': PASSWORD})
    client.headers['X-CSRF-Token'] = response.json()['csrf_token']
    return client


def test_reports_are_for_the_admin_alone(setup):
    app, users, codex = setup
    codex.items = [fiche('universe/aube', users['celia'].id)]
    publish(app)
    cora, celia = browser(app, 'cora'), browser(app, 'celia')
    assert report(cora).status_code == 201 and report(cora).status_code == 201  # sans doublon
    assert report(browser(app, 'eve'), reason='content').status_code == 201
    assert cora.post('/api/v1/library/aube/reports', json={'reason': 'spam'}).status_code == 422
    assert cora.post('/api/v1/library/inconnu/reports', json={'reason': 'other'}).status_code == 404
    assert cora.post('/api/v1/library/aube/reports', json={'reason': 'other', 'scenario_id': 'scenario/absent'}).status_code == 404
    for client in (cora, celia, browser(app, 'eve')):  # ni le créateur ni les autres membres ne les voient
        assert client.get('/api/v1/admin/library/reports').status_code == 403
        assert client.post('/api/v1/admin/library/reports/00000000-0000-0000-0000-000000000000/decision', json={'decision': 'dismiss'}).status_code == 403
    assert 'cora' not in celia.get('/api/v1/universes/aube/sharing').text
    admin = admin_client(app)
    items = admin.get('/api/v1/admin/library/reports').json()['items']
    assert sorted((i['reporter'], i['reason'], i['universe_id']) for i in items) == [
        ('cora', 'rights', 'universe/aube'), ('eve', 'content', 'universe/aube')]
    assert app.state.library.reports('all')['items'][0]['publication'] == 'published'


def test_withdrawal_removes_the_universe_and_cannot_be_republished(setup):
    app, users, codex = setup
    codex.items = [fiche('universe/aube', users['celia'].id)]
    publish(app)
    publish(app, scenario='scenario/brume')
    report(browser(app, 'cora'))
    report(browser(app, 'eve'), reason='other')
    admin = admin_client(app)
    first, second = [i['id'] for i in admin.get('/api/v1/admin/library/reports').json()['items']]
    decided = admin.post('/api/v1/admin/library/reports/'+first.removeprefix('report/')+'/decision', json={'decision': 'withdraw'})
    assert decided.status_code == 200 and decided.json() == {'status': 'withdrawn', 'codex_private': True}
    # Retrait dans le codex, avec le jeton de l'admin : privé, et plus jamais `public` tant que le retrait tient.
    assert codex.withdrawals == [(admin_id(app), '/api/v1/universes/aube/withdrawal', {'withdrawn': True, 'scenario_id': None})]
    assert codex.level == {'': 'private', 'scenario/brume': 'private'}
    assert browser(app, 'eve').get('/api/v1/library').json()['items'] == []  # même si le codex le rendait encore public
    assert browser(app, 'eve').get('/api/v1/library/aube/reviews').status_code == 404
    assert browser(app, 'eve').put('/api/v1/library/aube/review', json={'rating': 5}).status_code == 404
    again = publish(app)
    assert again.status_code == 409 and 'withdrawn' in again.text  # pas de nouvelle publication
    assert publish(app, scenario='scenario/brume').status_code == 409
    assert admin.get('/api/v1/admin/library/reports').json()['items'] == []  # l'autre signalement est classé avec lui
    assert admin.post('/api/v1/admin/library/reports/'+second.removeprefix('report/')+'/decision', json={'decision': 'dismiss'}).status_code == 404
    kept = browser(app, 'celia').get('/api/v1/universes/aube/sharing').json()['publications']
    assert {p['status'] for p in kept} == {'withdrawn'}
    assert report(browser(app, 'cora')).status_code == 404  # plus rien à signaler


def test_withdrawing_one_scenario_leaves_the_universe_and_a_warning_reaches_the_creator(setup):
    app, users, codex = setup
    codex.items = [fiche('universe/aube', users['celia'].id)]
    publish(app)
    publish(app, scenario='scenario/brume')
    admin = admin_client(app)
    report(browser(app, 'cora'), scenario_id='scenario/brume')
    ident = admin.get('/api/v1/admin/library/reports').json()['items'][0]['id'].removeprefix('report/')
    assert admin.post(f'/api/v1/admin/library/reports/{ident}/decision', json={'decision': 'withdraw'}).status_code == 200
    assert codex.level == {'': 'public', 'scenario/brume': 'private'}
    assert codex.withdrawals == [(admin_id(app), '/api/v1/universes/aube/withdrawal',
                                  {'withdrawn': True, 'scenario_id': 'scenario/brume'})]
    statuses = {p['scenario_id']: p['status'] for p in browser(app, 'celia').get('/api/v1/universes/aube/sharing').json()['publications']}
    assert statuses == {None: 'published', 'scenario/brume': 'withdrawn'}
    report(browser(app, 'cora'))
    ident = admin.get('/api/v1/admin/library/reports').json()['items'][0]['id'].removeprefix('report/')
    decided = admin.post(f'/api/v1/admin/library/reports/{ident}/decision', json={'decision': 'warn', 'note': 'Retirez la marque.'})
    assert decided.status_code == 200 and decided.json()['status'] == 'warned'
    mine = {p['scenario_id']: p for p in browser(app, 'celia').get('/api/v1/universes/aube/sharing').json()['publications']}
    assert mine[None]['warning'] == 'Retirez la marque.' and mine[None]['status'] == 'published'
    assert len(browser(app, 'eve').get('/api/v1/library').json()['items']) == 1  # l'avertissement ne retire rien
    assert admin.post(f'/api/v1/admin/library/reports/{ident}/decision', json={'decision': 'warn'}).status_code == 404  # déjà décidé
    assert admin.post('/api/v1/admin/library/reports/00000000-0000-0000-0000-000000000000/decision', json={'decision': 'ban'}).status_code == 422


def test_withdrawal_wins_over_a_publication_in_flight_and_over_unpublishing(setup):
    app, users, codex = setup
    codex.items = [fiche('universe/aube', users['celia'].id)]
    admin = admin_client(app)
    publish(app)
    report(browser(app, 'cora'))
    assert browser(app, 'celia').put('/api/v1/universes/aube/sharing', json={'level': 'people'}).status_code == 200  # dépublié avant la décision
    ident = admin.get('/api/v1/admin/library/reports').json()['items'][0]['id'].removeprefix('report/')
    assert admin.post(f'/api/v1/admin/library/reports/{ident}/decision', json={'decision': 'withdraw'}).status_code == 200
    assert publish(app).status_code == 409  # le retrait vaut même après dépublication
    assert [body for _, _, body in codex.withdrawals] == [{'withdrawn': True, 'scenario_id': None}]  # codex aussi
    # retrait survenu entre le contrôle et l'écriture : la publication en cours est annulée
    library = app.state.library
    library.record(users['celia'].id, 'universe/aube', '', 'public')
    codex.level[''] = 'public'
    universes = app.state.universes
    original = library.check_publish
    library.check_publish = lambda *args: None  # simule la course : le contrôle est déjà passé
    try:
        with pytest.raises(Exception) as raised:
            universes.set_sharing(users['celia'], 'universe/aube', 'public', None, 'req', True)
        assert getattr(raised.value, 'code', '') == 'withdrawn'
    finally:
        library.check_publish = original
    assert codex.level[''] == 'private'
    assert browser(app, 'eve').get('/api/v1/library').json()['items'] == []
