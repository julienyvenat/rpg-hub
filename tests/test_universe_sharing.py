"""Partage d'univers, lot 0 (PU-1, PU-3) : réglages du créateur relayés au codex, liens de partage à usage unique d'un
univers ou d'un scénario, ajout de la personne dans le codex avec le jeton du créateur."""
import pytest

from tests.test_universe_creators import FakeCodex, browser, setup as creators_setup  # noqa: F401


class SharingCodex(FakeCodex):
    """Le codex vu par le hub, avec les routes de partage (créateur seul, comme le vrai codex)."""

    def __init__(self):
        super().__init__()
        self.level, self.recipients = {}, set()

    def call(self, service, method, path, user_id, request_id, *, body=None, params=None, anonymous=False):
        from rpg_hub.core.accounts import AccountError
        if '/sharing' not in path:
            return super().call(service, method, path, user_id, request_id, body=body, params=params, anonymous=anonymous)
        self.calls.append((method, path, user_id, body, params))
        ident = 'universe/'+path.removeprefix('/api/v1/universes/').split('/')[0]
        if self.owners.get(ident) != user_id:
            raise AccountError('dependency_refused', 409)
        if method == 'GET':
            return {'level': self.level.get('', 'private'), 'recipients': sorted(sub for scenario, sub in self.recipients if not scenario),
                    'scenarios': [{'scenario_id': key, 'level': value, 'recipients': sorted(
                        sub for scenario, sub in self.recipients if scenario == key)} for key, value in self.level.items() if key]}
        if method == 'PUT':
            self.level[body['scenario_id'] or ''] = body['level']
            return {'level': body['level']}
        if method == 'POST':
            self.recipients.add((body['scenario_id'] or '', body['user_sub']))
            return body
        sub = 'user/'+path.rsplit('/', 1)[1]
        key = ((params or {}).get('scenario_id') or '', sub)
        if key not in self.recipients:
            raise AccountError('dependency_refused', 409)
        self.recipients.discard(key)
        return {}


@pytest.fixture
def setup(creators_setup):  # noqa: F811
    app, users, secrets, codex = creators_setup
    sharing = SharingCodex()
    sharing.owners = codex.owners
    app.state.platform = app.state.universes.platform = sharing
    return app, users, sharing


def link(app, owner='celia', scenario=None):
    client = browser(app, owner)
    client.put('/api/v1/universes/aube/sharing', json={'level': 'people', 'scenario_id': scenario})
    response = client.post('/api/v1/universes/aube/share-links', json={'scenario_id': scenario})
    assert response.status_code == 201, response.text
    return response.json()['token']


def test_creator_sets_levels_others_cannot(setup):
    app, users, codex = setup
    celia, cora = browser(app, 'celia'), browser(app, 'cora')
    assert celia.put('/api/v1/universes/aube/sharing', json={'level': 'everyone'}).status_code == 422
    assert celia.put('/api/v1/universes/aube/sharing', json={'level': 'public', 'rights_declaration': True}).status_code == 200
    assert celia.put('/api/v1/universes/aube/sharing', json={'level': 'people', 'scenario_id': 'scenario/brume'}).status_code == 200
    assert codex.level == {'': 'public', 'scenario/brume': 'people'}
    assert codex.calls[-1][2] == users['celia'].id  # relayé avec le jeton du créateur
    for response in (cora.get('/api/v1/universes/aube/sharing'), cora.put('/api/v1/universes/aube/sharing', json={'level': 'private'}),
                     cora.post('/api/v1/universes/aube/share-links', json={}), cora.get('/api/v1/universes/inconnu/sharing')):
        assert response.status_code == 404
    assert codex.level == {'': 'public', 'scenario/brume': 'people'}


def test_share_link_adds_the_member_once_with_the_creator_token(setup):
    app, users, codex = setup
    token = link(app)
    accepted = browser(app, 'cora').post('/api/v1/share-links/accept', json={'token': token})
    assert accepted.status_code == 200 and accepted.json() == {'universe_id': 'universe/aube', 'scenario_id': None}
    assert codex.recipients == {('', users['cora'].id)}
    assert codex.calls[-1][:3] == ('POST', '/api/v1/universes/aube/sharing/recipients', users['celia'].id)
    assert browser(app, 'eve').post('/api/v1/share-links/accept', json={'token': token}).status_code == 403  # usage unique

    scenario = link(app, scenario='scenario/brume')
    assert browser(app, 'eve').post('/api/v1/share-links/accept', json={'token': scenario}).status_code == 200
    assert ('scenario/brume', users['eve'].id) in codex.recipients
    shared = browser(app, 'celia').get('/api/v1/universes/aube/sharing').json()
    assert shared['recipients'] == [{'user_id': users['cora'].id, 'username': 'cora'}]

    own = link(app)  # le créateur qui ouvre son propre lien ne s'ajoute pas
    assert browser(app, 'celia').post('/api/v1/share-links/accept', json={'token': own}).status_code == 200
    assert ('', users['celia'].id) not in codex.recipients


def test_link_of_a_former_creator_and_removal_cancel_open_links(setup):
    app, users, codex = setup
    stale = link(app)
    codex.owners['universe/aube'] = users['eve'].id  # l'auteur du lien n'est plus le créateur
    assert browser(app, 'cora').post('/api/v1/share-links/accept', json={'token': stale}).status_code == 403
    assert codex.recipients == set()
    codex.owners['universe/aube'] = users['celia'].id
    assert browser(app, 'cora').post('/api/v1/share-links/accept', json={'token': link(app)}).status_code == 200
    pending = link(app)
    ident = users['cora'].id.removeprefix('user/')
    assert browser(app, 'cora').delete(f'/api/v1/universes/aube/sharing/recipients/{ident}').status_code == 404
    assert browser(app, 'celia').delete(f'/api/v1/universes/aube/sharing/recipients/{ident}').status_code == 200
    assert codex.recipients == set()
    assert browser(app, 'cora').post('/api/v1/share-links/accept', json={'token': pending}).status_code == 403
    assert browser(app, 'celia').post('/api/v1/universes/aube/share-links', json={'scenario_id': 'npc/x'}).status_code == 422


def test_no_link_while_the_target_is_private(setup):
    app, users, codex = setup
    celia = browser(app, 'celia')
    refused = celia.post('/api/v1/universes/aube/share-links', json={})
    assert refused.status_code == 409 and 'sharing_private' in refused.text
    assert celia.post('/api/v1/universes/aube/share-links', json={'scenario_id': 'scenario/absent'}).status_code == 409
    assert celia.put('/api/v1/universes/aube/sharing', json={'level': 'public', 'rights_declaration': True}).status_code == 200
    assert celia.post('/api/v1/universes/aube/share-links', json={}).status_code == 201


def test_link_of_a_target_set_back_to_private_gives_nothing(setup):
    app, users, codex = setup
    token = link(app)
    assert browser(app, 'celia').put('/api/v1/universes/aube/sharing', json={'level': 'private'}).status_code == 200
    assert browser(app, 'cora').post('/api/v1/share-links/accept', json={'token': token}).status_code == 403
    assert codex.recipients == set()
