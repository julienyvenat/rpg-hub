"""Créer un univers par chat, lot 1 (UC-2 à UC-4) : co-créateurs invités, vérification du rôle courant par le codex,
jetons du codex par univers pour le profil « créateur d'univers » de la passerelle (CDC §13 « par rôle »)."""
from fastapi.testclient import TestClient
import jwt
import pytest

from rpg_hub.api.app import create_app
from rpg_hub.config import Settings

ORIGIN = 'https://hub.test'
PASSWORD = 'A-private-long-password'


class FakeCodex:
    """Le codex vu par le hub : seul le créateur (owner_sub) obtient `owner: true` sur studio-context."""

    def __init__(self):
        self.owners = {}
        self.readers = set()
        self.recipients = set()
        self.calls = []

    def call(self, service, method, path, user_id, request_id, *, body=None, params=None, anonymous=False):
        from rpg_hub.core.accounts import AccountError
        assert service == 'codex'
        self.calls.append((method, path, user_id))
        if path == '/api/v1/universes':
            return {'items': [{'id': ident, 'name': {'text': ident.title()}, 'owner_sub': owner}
                              for ident, owner in self.owners.items()]}
        slug = path.removeprefix('/api/v1/universes/').removesuffix('/studio-context')
        ident = 'universe/'+slug
        if ident not in self.owners:
            raise AccountError('dependency_refused', 409)
        if not path.endswith('/studio-context'):  # GET de l'univers : ceux qui le lisent (créateur, invités, destinataires)
            if user_id != self.owners[ident] and (ident, user_id) not in self.readers | self.recipients:
                raise AccountError('dependency_refused', 404)
            if (ident, user_id) in self.recipients:  # vue joueur d'un univers reçu : sans son créateur
                return {'id': ident}
            return {'id': ident, 'owner_sub': self.owners[ident]}
        return {'owner': self.owners[ident] == user_id, 'can_edit': self.owners[ident] == user_id}


@pytest.fixture
def setup(tmp_path):
    codex = FakeCodex()
    app = create_app(Settings(tmp_path, 'sqlite:///'+str(tmp_path/'hub.sqlite'), origin=ORIGIN), platform=codex)
    accounts = app.state.accounts
    admin = accounts.bootstrap('admin', PASSWORD)
    users = {name: accounts.register(name, PASSWORD, accounts.invite(admin.id)) for name in ('celia', 'cora', 'eve')}
    app.state.issuer.rotate()
    _, cookie = accounts.login('admin', PASSWORD, 'local')
    secrets = {
        'gm-agents': app.state.issuer.register_service(admin.id, cookie, 'gm-agents', {'rpg-hub': ['hub:membership']}, {}),
        'codex': app.state.issuer.register_service(admin.id, cookie, 'codex', {'rpg-hub': ['hub:membership']}, {},
                                                   global_membership=True),
        'media': app.state.issuer.register_service(admin.id, cookie, 'media', {'rpg-hub': ['hub:membership']}, {}),
    }
    codex.owners['universe/aube'] = users['celia'].id
    yield app, users, secrets, codex
    accounts.close()


def browser(app, name):
    client = TestClient(app, base_url=ORIGIN, headers={'Origin': ORIGIN})
    response = client.post('/api/v1/auth/login', json={'username': name, 'password': PASSWORD})
    assert response.status_code == 200
    client.headers['X-CSRF-Token'] = response.json()['csrf_token']
    return client


def service(app, secrets, name):
    token = app.state.issuer.service_token(name, secrets[name], 'rpg-hub', ['hub:membership'])['access_token']
    return TestClient(app, base_url=ORIGIN, headers={'Authorization': 'Bearer '+token})


def claims(token):
    return jwt.decode(token, options={'verify_signature': False})


def codex_user_token(client):
    response = client.post('/api/v1/auth/token', json={'audience': 'rpg-codex'})
    assert response.status_code == 200
    return claims(response.json()['access_token'])


def invite_and_accept(app, owner='celia', guest='cora', universe='aube'):
    created = browser(app, owner).post(f'/api/v1/universes/{universe}/invitations')
    assert created.status_code == 201, created.text
    accepted = browser(app, guest).post('/api/v1/universe-invitations/accept', json={'token': created.json()['token']})
    assert accepted.status_code == 200 and accepted.json() == {'universe_id': 'universe/'+universe, 'role': 'co_creator'}
    return created.json()['token']


def test_only_the_creator_invites_and_an_invited_co_creator_is_listed_and_checked(setup):
    app, users, secrets, codex = setup
    # Un membre qui n'a pas créé l'univers ne peut ni inviter ni lister ; un univers inconnu répond pareil.
    for name, slug in (('eve', 'aube'), ('celia', 'inconnu')):
        assert browser(app, name).post(f'/api/v1/universes/{slug}/invitations').status_code == 404
        assert browser(app, name).get(f'/api/v1/universes/{slug}/co-creators').status_code == 404
    token = invite_and_accept(app)
    listed = browser(app, 'celia').get('/api/v1/universes/aube/co-creators').json()
    assert [(i['user_id'], i['username']) for i in listed['items']] == [(users['cora'].id, 'cora')]
    assert browser(app, 'cora').get('/api/v1/me/universes').json()['co_created'][0]['universe_id'] == 'universe/aube'
    assert browser(app, 'celia').get('/api/v1/me/universes').json()['owned'] == [
        {'universe_id': 'universe/aube', 'name': 'Universe/Aube'}]
    # Usage unique.
    assert browser(app, 'eve').post('/api/v1/universe-invitations/accept', json={'token': token}).status_code == 403

    # Les jetons du codex portent l'univers co-créé ; ceux des autres services non.
    assert codex_user_token(browser(app, 'cora'))['universes'] == {'universe/aube': 'co_creator'}
    assert 'universes' not in codex_user_token(browser(app, 'eve'))
    rules = browser(app, 'cora').post('/api/v1/auth/token', json={'audience': 'rpg-rules'}).json()['access_token']
    assert 'universes' not in claims(rules)

    # Le codex vérifie le rôle COURANT.
    codex_client = service(app, secrets, 'codex')
    check = codex_client.get('/api/v1/identity/universe-check', params={'subject': users['cora'].id,
                                                                         'universe_id': 'universe/aube'})
    assert check.json() == {'subject': users['cora'].id, 'universe_id': 'universe/aube', 'active': True,
                            'role': 'co_creator'}
    stranger = codex_client.get('/api/v1/identity/universe-check', params={'subject': users['eve'].id,
                                                                            'universe_id': 'universe/aube'})
    assert stranger.json()['active'] is False and stranger.json()['role'] is None
    # Sans appartenance globale (gm-agents, media) : refusé.
    assert service(app, secrets, 'media').get('/api/v1/identity/universe-check', params={
        'subject': users['cora'].id, 'universe_id': 'universe/aube'}).status_code == 403

    # Le créateur retire le co-créateur : le rôle courant tombe aussitôt, le claim disparaît des nouveaux jetons.
    assert browser(app, 'celia').delete(f"/api/v1/universes/aube/co-creators/{users['cora'].id.removeprefix('user/')}").status_code == 200
    assert codex_client.get('/api/v1/identity/universe-check', params={
        'subject': users['cora'].id, 'universe_id': 'universe/aube'}).json()['active'] is False
    assert 'universes' not in codex_user_token(browser(app, 'cora'))


def test_a_co_creator_may_leave_but_not_remove_others_and_a_stale_invitation_is_refused(setup):
    app, users, secrets, codex = setup
    invite_and_accept(app)
    invite_and_accept(app, guest='eve')
    eve = users['eve'].id.removeprefix('user/')
    cora = users['cora'].id.removeprefix('user/')
    assert browser(app, 'cora').delete(f'/api/v1/universes/aube/co-creators/{eve}').status_code == 404
    assert browser(app, 'cora').delete(f'/api/v1/universes/aube/co-creators/{cora}').status_code == 200
    assert [i['username'] for i in browser(app, 'celia').get('/api/v1/universes/aube/co-creators').json()['items']] == ['eve']
    # Le créateur qui ouvre son propre lien ne devient pas co-créateur.
    own = browser(app, 'celia').post('/api/v1/universes/aube/invitations').json()['token']
    assert browser(app, 'celia').post('/api/v1/universe-invitations/accept', json={'token': own}).status_code == 200
    assert 'universes' not in codex_user_token(browser(app, 'celia'))
    # L'invitation ne vaut que si son auteur est toujours le créateur de l'univers.
    stale = browser(app, 'celia').post('/api/v1/universes/aube/invitations').json()['token']
    codex.owners['universe/aube'] = users['eve'].id
    assert browser(app, 'cora').post('/api/v1/universe-invitations/accept', json={'token': stale}).status_code == 403


def personal_token(app, user):
    app.state.claude.set_preference(user, True)
    return app.state.claude.personal_token(user, 'Claude Code', 7)['token']


def test_gateway_gets_a_short_codex_token_limited_to_one_universe_and_never_after_revocation(setup):
    app, users, secrets, codex = setup
    invite_and_accept(app)
    value = personal_token(app, users['cora'])
    gateway = service(app, secrets, 'gm-agents')
    introspection = gateway.post('/api/v1/claude/introspect', json={'token': value}).json()
    assert introspection['active'] is True and introspection['creator'] is True

    response = gateway.post('/api/v1/claude/codex-token', json={'token': value, 'universe_id': 'universe/aube'})
    assert response.status_code == 200
    token = claims(response.json()['access_token'])
    assert token['aud'] == 'rpg-codex' and token['sub'] == users['cora'].id and token['token_use'] == 'user'
    assert token['universe'] == 'universe/aube' and token['universes'] == {'universe/aube': 'co_creator'}
    assert token['campaigns'] == {} and token['roles'] == ['user']  # aucune autorité de campagne
    assert token['scope'] == ['codex:read', 'codex:write'] and token['exp'] - token['iat'] <= 300

    listing = claims(gateway.post('/api/v1/claude/codex-token', json={'token': value}).json()['access_token'])
    assert listing['scope'] == ['codex:read'] and 'universe' not in listing

    # Réservé à la passerelle ; jamais pour un jeton de rafraîchissement ou inconnu.
    assert service(app, secrets, 'media').post('/api/v1/claude/codex-token', json={'token': value}).status_code == 403
    assert gateway.post('/api/v1/claude/codex-token', json={'token': 'rpgcr_'+'x'*43}).status_code == 403
    assert gateway.post('/api/v1/claude/codex-token', json={'token': value, 'universe_id': 'campaign/x'}).status_code == 422

    # Connexion révoquée : plus aucun jeton du codex.
    grant = app.state.claude.grants(users['cora'])[0]['id']
    app.state.claude.revoke(users['cora'], grant)
    assert gateway.post('/api/v1/claude/codex-token', json={'token': value, 'universe_id': 'universe/aube'}).status_code == 403
    assert gateway.post('/api/v1/claude/introspect', json={'token': value}).json() == {'active': False}


def test_connections_authorised_before_the_creator_profile_never_gain_it_silently(setup):
    from sqlmodel import Session
    from rpg_hub.identity.claude import ClaudeGrant
    app, users, secrets, codex = setup
    value = personal_token(app, users['celia'])
    with Session(app.state.accounts.engine) as session:  # connexion d'avant la migration 0009
        grant = session.get(ClaudeGrant, app.state.claude.grants(users['celia'])[0]['id'])
        grant.creator = False
        session.add(grant)
        session.commit()
    gateway = service(app, secrets, 'gm-agents')
    assert gateway.post('/api/v1/claude/introspect', json={'token': value}).json()['creator'] is False
    assert gateway.post('/api/v1/claude/codex-token', json={'token': value, 'universe_id': 'universe/aube'}).status_code == 403
    # Option coupée : plus aucun jeton du codex, même pour une connexion récente.
    fresh = personal_token(app, users['cora'])
    app.state.claude.set_preference(users['cora'], False)
    assert gateway.post('/api/v1/claude/codex-token', json={'token': fresh}).status_code == 403


def test_open_invitations_are_capped_and_dropped_when_a_co_creator_is_removed(setup):
    from datetime import timedelta
    from sqlmodel import Session
    from rpg_hub.core.accounts import digest, now
    from rpg_hub.core.universes import MAX_OPEN_INVITATIONS, UniverseInvitation
    app, users, secrets, codex = setup
    celia = browser(app, 'celia')
    invite_and_accept(app)
    spare = celia.post('/api/v1/universes/aube/invitations').json()['token']  # gardé par la co-créatrice
    expired = celia.post('/api/v1/universes/aube/invitations').json()['token']
    with Session(app.state.accounts.engine) as session:
        row = session.get(UniverseInvitation, digest(expired))
        row.expires_at = now() - timedelta(minutes=1)
        session.add(row)
        session.commit()
    assert browser(app, 'eve').post('/api/v1/universe-invitations/accept', json={'token': expired}).status_code == 403
    cora = users['cora'].id.removeprefix('user/')
    assert celia.delete(f'/api/v1/universes/aube/co-creators/{cora}').status_code == 200
    assert browser(app, 'cora').post('/api/v1/universe-invitations/accept', json={'token': spare}).status_code == 403
    for _ in range(MAX_OPEN_INVITATIONS):
        assert celia.post('/api/v1/universes/aube/invitations').status_code == 201
    assert celia.post('/api/v1/universes/aube/invitations').status_code == 409


def test_a_contributor_is_invited_with_its_role_checked_by_the_codex_and_everyone_is_credited(setup):
    """Partage d'univers, lot 2 (PU-17, PU-20) : rôle contributeur, claim et rôle courant ; crédits pour qui lit l'univers."""
    app, users, secrets, codex = setup
    invite_and_accept(app)
    created = browser(app, 'celia').post('/api/v1/universes/aube/invitations', json={'role': 'contributor'})
    assert created.status_code == 201 and created.json()['role'] == 'contributor'
    accepted = browser(app, 'eve').post('/api/v1/universe-invitations/accept', json={'token': created.json()['token']})
    assert accepted.json() == {'universe_id': 'universe/aube', 'role': 'contributor'}
    assert browser(app, 'celia').post('/api/v1/universes/aube/invitations', json={'role': 'owner'}).status_code == 422
    listed = browser(app, 'celia').get('/api/v1/universes/aube/co-creators').json()['items']
    assert [(i['username'], i['role']) for i in listed] == [('cora', 'co_creator'), ('eve', 'contributor')]
    assert browser(app, 'eve').get('/api/v1/me/universes').json()['co_created'][0]['role'] == 'contributor'
    token = codex_user_token(browser(app, 'eve'))
    assert token['universes'] == {'universe/aube': 'contributor'} and token['name'] == 'eve'
    assert codex_user_token(browser(app, 'celia'))['name'] == 'celia'  # nom affiché, sans univers co-créé
    assert 'name' not in claims(browser(app, 'eve').post('/api/v1/auth/token', json={'audience': 'rpg-rules'})
                                .json()['access_token'])
    check = service(app, secrets, 'codex').get('/api/v1/identity/universe-check', params={
        'subject': users['eve'].id, 'universe_id': 'universe/aube'}).json()
    assert check['active'] is True and check['role'] == 'contributor'
    # Crédits : quiconque lit l'univers dans le codex ; un étranger reçoit 404, comme pour un univers inconnu.
    expected = {'universe_id': 'universe/aube', 'creator': 'celia', 'co_creators': ['cora'], 'contributors': ['eve']}
    codex.readers |= {('universe/aube', users['cora'].id), ('universe/aube', users['eve'].id)}
    for name in ('celia', 'cora', 'eve'):
        assert browser(app, name).get('/api/v1/universes/aube/credits').json() == expected
    codex.readers.discard(('universe/aube', users['eve'].id))
    codex.recipients.add(('universe/aube', users['eve'].id))  # a reçu l'univers partagé : le créateur reste crédité
    assert browser(app, 'eve').get('/api/v1/universes/aube/credits').json() == expected
    codex.recipients.clear()
    assert browser(app, 'eve').get('/api/v1/universes/aube/credits').status_code == 404
    assert browser(app, 'celia').get('/api/v1/universes/inconnu/credits').status_code == 404
