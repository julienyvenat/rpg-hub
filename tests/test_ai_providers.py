"""Fournisseurs d'IA en production, lots 0 et 1 (CDC FIP, §13) : clés enregistrées une fois, chiffrées, jamais
réaffichées ni journalisées ; « Tester » distingue valide, refusée et crédit épuisé ; une clé ne sert jamais sans accord
accepté ; rôles membre, hôte et joueur ; reprise des clés OpenRouter de rpg-media."""
import json
import logging
import os

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
import httpx
import pytest
from sqlmodel import Session

from rpg_hub.api.app import create_app
from rpg_hub.config import Settings
from rpg_hub.core.providers import ProviderCredential
from rpg_hub.core.sessions import GameSession

from test_games import Dependencies, FakePlatform, ORIGIN, PASSWORD, UNIVERSE, login

CLAUDE_KEY = 'sk-ant-api03-SECRET-claude-key-XyZ9'
OPENROUTER_KEY = 'sk-or-v1-SECRET-openrouter-key-Ab12'
NO_CREDIT_KEY = 'sk-ant-api03-SECRET-empty-credit-Q777'
REFUSED_KEY = 'sk-or-v1-SECRET-revoked-key-R000'
EMPTY_ACCOUNT_KEY = 'sk-or-v1-SECRET-empty-account-E555'
SECRETS = (CLAUDE_KEY, OPENROUTER_KEY, NO_CREDIT_KEY, REFUSED_KEY, EMPTY_ACCOUNT_KEY)


def provider_api(request):
    """Claude API et OpenRouter simulés : la clé décide du résultat."""
    key = request.headers.get('x-api-key') or request.headers.get('authorization', '').removeprefix('Bearer ')
    if request.url.host == 'api.anthropic.com':
        assert json.loads(request.content)['max_tokens'] == 1  # appel minimal
        if key == NO_CREDIT_KEY:
            return httpx.Response(400, json={'type': 'error', 'error': {
                'type': 'invalid_request_error', 'message': 'Your credit balance is too low to access the Anthropic API.'}})
        return httpx.Response(200, json={'content': []}) if key == CLAUDE_KEY else httpx.Response(401, json={})
    if request.url.path == '/api/v1/credits':
        used = 5 if key == EMPTY_ACCOUNT_KEY else 1
        return httpx.Response(200, json={'data': {'total_credits': 5, 'total_usage': used}})
    if key == OPENROUTER_KEY:
        return httpx.Response(200, json={'data': {'limit': 10, 'limit_remaining': 7.5}})
    if key == EMPTY_ACCOUNT_KEY:  # clé sans limite propre, compte à zéro
        return httpx.Response(200, json={'data': {'limit': None, 'limit_remaining': None}})
    return httpx.Response(401, json={'error': {'message': 'User not found.'}})


@pytest.fixture
def master(tmp_path):
    folder = tmp_path / 'keys'
    folder.mkdir(mode=0o700)
    path = folder / 'master.key'
    path.write_bytes(Fernet.generate_key())
    os.chmod(path, 0o600)
    return path


@pytest.fixture
def hub(tmp_path, master):
    app = create_app(Settings(tmp_path, 'sqlite:///' + str(tmp_path / 'hub.sqlite'), origin=ORIGIN,
                              provider_key_file=str(master)),
                     dependencies=Dependencies(), platform=FakePlatform(),
                     provider_transport=httpx.MockTransport(provider_api))
    accounts = app.state.accounts
    host = accounts.bootstrap('hote', PASSWORD)
    for name in ('alice', 'bob', 'intrus'):
        accounts.register(name, PASSWORD, accounts.invite(host.id))
    app.state.issuer.rotate()
    _, cookie = accounts.login('hote', PASSWORD, 'local')
    secrets = {service: app.state.issuer.register_service(host.id, cookie, service, {'rpg-hub': ['hub:membership']}, {})
               for service in ('gm-agents', 'media', 'table')}
    yield app, secrets
    accounts.close()


class Recorder:
    """Toutes les réponses du hub passent par ici : aucune ne doit contenir une clé en clair (§13)."""

    def __init__(self, app):
        self.app, self.bodies = app, []

    def client(self, name):
        client = TestClient(self.app, base_url=ORIGIN)
        headers = login(client, name)
        recorder = self

        class Wrapped:
            user = client.get('/api/v1/auth/me').json()['user']
            app = recorder.app

            def __getattr__(self, method):
                def call(path, **kwargs):
                    if method != 'get':
                        kwargs['headers'] = {**headers, **kwargs.get('headers', {})}
                    response = getattr(client, method)(path, **kwargs)
                    recorder.bodies.append(response.text + json.dumps(dict(response.headers)))
                    return response
                return call
        return Wrapped()

    def assert_no_secret(self, caplog):
        for secret in SECRETS:
            assert not any(secret in body or secret[-12:] in body for body in self.bodies), secret
            assert secret not in caplog.text


def service(app, secrets, name):
    token = app.state.issuer.service_token(name, secrets[name], 'rpg-hub', ['hub:membership'])['access_token']
    client = TestClient(app, base_url=ORIGIN)

    def fetch(**body):
        if body.get('purpose') == 'game':
            body.setdefault('estimate_usd', 0.01)  # lot 2 : chaque appel d'une partie réserve son estimation
        return client.post('/api/v1/ai-providers/credential', json=body, headers={'Authorization': 'Bearer ' + token})
    return fetch


def test_member_saves_tests_and_deletes_a_key_never_shown_again(hub, caplog):
    app, _ = hub
    caplog.set_level(logging.DEBUG)
    record = Recorder(app)
    alice, bob = record.client('alice'), record.client('bob')
    assert alice.get('/api/v1/me/ai-providers').json()['items'] == []
    saved = alice.put('/api/v1/me/ai-providers/claude_api', json={'api_key': CLAUDE_KEY})
    assert saved.status_code == 200, saved.text
    assert saved.json() == {'kind': 'claude_api', 'last4': 'XyZ9', 'media': False, 'updated_at': saved.json()['updated_at'],
                            'tested_at': None, 'test_result': None}
    # Chiffrée au repos avec la clé maître hors base.
    with Session(app.state.accounts.engine) as db:
        row = db.get(ProviderCredential, (alice.user['id'], 'claude_api'))
        assert CLAUDE_KEY not in row.ciphertext and app.state.providers.cipher.decrypt(row.ciphertext.encode()).decode() == CLAUDE_KEY
    assert alice.post('/api/v1/me/ai-providers/claude_api/test').json()['test_result'] == 'valid'
    alice.put('/api/v1/me/ai-providers/claude_api', json={'api_key': NO_CREDIT_KEY})
    tested = alice.post('/api/v1/me/ai-providers/claude_api/test').json()
    assert tested['test_result'] == 'no_credit' and tested['last4'] == 'Q777' and tested['tested_at']
    alice.put('/api/v1/me/ai-providers/openrouter', json={'api_key': REFUSED_KEY, 'media': True})
    assert alice.post('/api/v1/me/ai-providers/openrouter/test').json()['test_result'] == 'refused'
    alice.put('/api/v1/me/ai-providers/openrouter', json={'api_key': EMPTY_ACCOUNT_KEY})
    assert alice.post('/api/v1/me/ai-providers/openrouter/test').json()['test_result'] == 'no_credit'
    alice.put('/api/v1/me/ai-providers/openrouter', json={'api_key': OPENROUTER_KEY})
    assert alice.post('/api/v1/me/ai-providers/openrouter/test').json()['test_result'] == 'valid'
    # Le membre ne voit que ses propres clés.
    assert bob.get('/api/v1/me/ai-providers').json()['items'] == []
    assert bob.post('/api/v1/me/ai-providers/openrouter/test').status_code == 404
    assert [i['kind'] for i in alice.get('/api/v1/me/ai-providers').json()['items']] == ['claude_api', 'openrouter']
    # Une clé invalide n'est jamais renvoyée dans l'erreur de validation.
    bad = alice.put('/api/v1/me/ai-providers/claude_api', json={'api_key': CLAUDE_KEY + ' x'})
    assert bad.status_code == 422
    assert alice.put('/api/v1/me/ai-providers/claude_subscription', json={'api_key': CLAUDE_KEY}).status_code == 422
    assert alice.put('/api/v1/me/ai-providers/claude_api', json={'media': True}).status_code == 422  # médias : OpenRouter
    # « Supprimer » : effacement immédiat et définitif.
    assert alice.delete('/api/v1/me/ai-providers/openrouter').status_code == 200
    with Session(app.state.accounts.engine) as db:
        assert db.get(ProviderCredential, (alice.user['id'], 'openrouter')) is None
    assert alice.delete('/api/v1/me/ai-providers/openrouter').status_code == 404
    # Prêt de l'abonnement Claude (FIP-10) : une déclaration, sans clé.
    lent = alice.put('/api/v1/me/ai-providers/claude_subscription', json={})
    assert lent.status_code == 200 and lent.json()['last4'] is None
    record.assert_no_secret(caplog)


def test_keys_only_through_the_browser_session(hub):
    app, _ = hub
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.get('/api/v1/me/ai-providers').status_code == 401
        h = login(client, 'alice')
        assert client.put('/api/v1/me/ai-providers/claude_api', json={'api_key': CLAUDE_KEY}).status_code == 403  # CSRF
        token = app.state.issuer.sign
        alice = client.get('/api/v1/auth/me').json()['user']['id']
        with Session(app.state.accounts.engine) as db:
            bearer = token(db, subject=alice, use='user', audience='rpg-hub', scopes=['hub:read', 'hub:write'],
                           roles=['user'], campaigns={})['access_token']
        other = TestClient(app, base_url=ORIGIN)
        assert other.get('/api/v1/me/ai-providers', headers={'Authorization': 'Bearer ' + bearer}).status_code == 403
        assert client.put('/api/v1/me/ai-providers/claude_api', json={'api_key': CLAUDE_KEY},
                          headers={**h, 'Authorization': 'Bearer ' + bearer}).status_code == 403


def test_without_master_key_nothing_is_stored(tmp_path):
    app = create_app(Settings(tmp_path, 'sqlite:///' + str(tmp_path / 'hub.sqlite'), origin=ORIGIN),
                     dependencies=Dependencies(), platform=FakePlatform())
    app.state.accounts.bootstrap('hote', PASSWORD)
    try:
        with TestClient(app, base_url=ORIGIN) as client:
            h = login(client, 'hote')
            assert client.get('/api/v1/me/ai-providers').json()['keys_enabled'] is False
            refused = client.put('/api/v1/me/ai-providers/openrouter', json={'api_key': OPENROUTER_KEY}, headers=h)
            assert refused.status_code == 503
            assert client.put('/api/v1/me/ai-providers/claude_subscription', json={}, headers=h).status_code == 200
    finally:
        app.state.accounts.close()


def test_media_gets_the_openrouter_ciphertext_only_when_chosen_for_media(hub):
    app, secrets = hub
    record = Recorder(app)
    alice = record.client('alice')
    alice.put('/api/v1/me/ai-providers/openrouter', json={'api_key': OPENROUTER_KEY})
    alice.put('/api/v1/me/ai-providers/claude_api', json={'api_key': CLAUDE_KEY})
    media, table = service(app, secrets, 'media'), service(app, secrets, 'table')
    ask = {'user_id': alice.user['id'], 'kind': 'openrouter', 'purpose': 'media'}
    assert media(**ask).status_code == 403  # FIP-24 : pas choisie pour les médias
    alice.put('/api/v1/me/ai-providers/openrouter', json={'media': True})
    answer = media(**ask)
    assert answer.status_code == 200 and OPENROUTER_KEY not in answer.text
    assert app.state.providers.cipher.decrypt(answer.json()['ciphertext'].encode()).decode() == OPENROUTER_KEY
    assert media(**{**ask, 'kind': 'claude_api'}).status_code == 403
    assert table(**ask).status_code == 403  # seul rpg-media
    assert media(**{**ask, 'purpose': 'game'}).status_code == 403
    with TestClient(app, base_url=ORIGIN) as anonymous:
        assert anonymous.post('/api/v1/ai-providers/credential', json=ask).status_code == 401


def launch(client, **ai):
    body = {'universe_ref': UNIVERSE, 'edition_id': 'dnd5e-srd-5.2.1', 'gm_type': 'ai', 'expected_players': 2,
            'ai': ai or {'mode': 'claude_api', 'model': 'claude-haiku-5-5'}}
    response = client.post('/api/v1/games', json=body)
    assert response.status_code == 201, response.text
    return response.json()


def seat(app, client, game):
    token = game['join_url'].rsplit('/', 1)[1]
    assert client.post('/api/v1/join', json={'token': token}).status_code == 200
    ident = game['session_id'].removeprefix('session/')
    seated = client.put(f'/api/v1/games/{ident}/seat', json={'pregen': 'guerriere-naine'})
    assert seated.status_code == 200, seated.text


def test_host_designates_members_who_must_accept_before_an_ai_start(hub, caplog):
    app, secrets = hub
    caplog.set_level(logging.DEBUG)
    record = Recorder(app)
    host, alice, bob, intrus = (record.client(n) for n in ('hote', 'alice', 'bob', 'intrus'))
    gm = service(app, secrets, 'gm-agents')
    assert host.get('/api/v1/games/ai-models').json()['items']['claude_api'][0]['session_usd']
    bad = host.post('/api/v1/games', json={'universe_ref': UNIVERSE, 'edition_id': 'dnd5e-srd-5.2.1', 'gm_type': 'ai',
                                           'ai': {'mode': 'claude_api', 'model': 'gpt-unknown'}})
    assert bad.status_code == 422
    game = launch(host)
    ident, session = game['session_id'].removeprefix('session/'), game['session_id']
    # FIP-11 : par défaut l'hôte fournit ; son accord est demandé comme pour tout membre.
    assert game['ai']['provider']['username'] == 'hote' and game['ai']['provider']['consent'] == 'requested'
    assert game['ai']['pending'] == ['hote'] and game['ai']['ready'] is False
    seat(app, alice, game)
    lobby = host.get('/api/v1/games/' + ident).json()
    assert lobby['players'][0]['status'] == 'ready' and lobby['can_start'] is False
    assert host.post(f'/api/v1/games/{ident}/start').status_code == 409  # pas d'accord du fournisseur principal
    # Accepter sans clé enregistrée est refusé ; une clé n'est jamais utilisée sans accord accepté.
    request = host.get('/api/v1/me/ai-requests').json()
    assert request['pending'] == 1 and request['items'][0]['missing'] == ['claude_api']
    consent = request['items'][0]['id'].removeprefix('provider-consent/')
    assert host.post('/api/v1/me/ai-requests/' + consent, json={'decision': 'accept'}).status_code == 409
    host.put('/api/v1/me/ai-providers/claude_api', json={'api_key': CLAUDE_KEY})
    host_id = host.user['id']
    assert gm(user_id=host_id, kind='claude_api', purpose='game', session_id=session).status_code == 403
    assert host.post('/api/v1/me/ai-requests/' + consent, json={'decision': 'accept'}).json()['items'][0]['status'] == 'accepted'
    assert gm(user_id=host_id, kind='claude_api', purpose='game', session_id=session).status_code == 200
    # Entre deux séances (FIP-2), l'hôte désigne une joueuse avec OpenRouter, et lui-même en relève.
    alice_id = alice.user['id']
    assert host.put(f'/api/v1/games/{ident}/ai', json={'mode': 'openrouter', 'model': 'anthropic/claude-sonnet-5.5',
                                                       'provider_id': intrus.user['id']}).status_code == 422  # non membre
    changed = host.put(f'/api/v1/games/{ident}/ai', json={
        'mode': 'openrouter', 'model': 'anthropic/claude-sonnet-5.5', 'provider_id': alice_id,
        'fallback': [{'user_id': host_id, 'mode': 'claude_api', 'model': 'claude-haiku-5-5'}]})
    assert changed.status_code == 200, changed.text
    ai = changed.json()['ai']
    assert (ai['provider']['username'], ai['provider']['consent']) == ('alice', 'requested')
    assert ai['fallback'][0]['consent'] == 'accepted' and ai['pending'] == ['alice'] and changed.json()['can_start'] is False
    # Rôles : un joueur ne configure rien et ne répond pas à la demande d'un autre.
    assert alice.put(f'/api/v1/games/{ident}/ai', json={'mode': 'claude_subscription'}).status_code in (403, 404)
    mine = alice.get('/api/v1/me/ai-requests').json()['items'][0]
    assert mine['host'] == 'hote' and mine['modes'] == ['openrouter'] and 'cost' not in json.dumps(mine)
    alice_consent = mine['id'].removeprefix('provider-consent/')
    assert bob.post('/api/v1/me/ai-requests/' + alice_consent, json={'decision': 'accept'}).status_code == 404
    assert alice.post('/api/v1/me/ai-requests/' + alice_consent, json={'decision': 'refuse'}).json()['items'][0]['status'] == 'refused'
    assert gm(user_id=alice_id, kind='openrouter', purpose='game', session_id=session).status_code == 404  # aucune clé
    alice.put('/api/v1/me/ai-providers/openrouter', json={'api_key': OPENROUTER_KEY})
    assert gm(user_id=alice_id, kind='openrouter', purpose='game', session_id=session).status_code == 403  # refusé
    # Elle change d'avis et accepte pour toute la campagne (FIP-13).
    accepted = alice.post('/api/v1/me/ai-requests/' + alice_consent, json={'decision': 'accept', 'scope': 'campaign'})
    assert accepted.json()['items'][0]['scope'] == 'campaign'
    lobby = host.get('/api/v1/games/' + ident).json()
    assert lobby['ai']['ready'] is True and lobby['ai']['pending'] == [] and lobby['can_start'] is True
    assert gm(user_id=alice_id, kind='openrouter', purpose='game', session_id=session).status_code == 200
    assert gm(user_id=alice_id, kind='claude_api', purpose='game', session_id=session).status_code == 404
    assert service(app, secrets, 'media')(user_id=alice_id, kind='openrouter', purpose='game',
                                           session_id=session).status_code == 403
    started = host.post(f'/api/v1/games/{ident}/start')
    assert started.status_code == 200 and started.json()['state'] == 'running'
    # En partie, seule la relève change le fournisseur (FIP-2).
    assert host.put(f'/api/v1/games/{ident}/ai', json={'mode': 'claude_subscription'}).status_code == 409
    # Retrait à tout moment (FIP-14) : la clé ne sert plus.
    assert alice.post('/api/v1/me/ai-requests/' + alice_consent, json={'decision': 'withdraw'}).json()['items'][0]['status'] == 'withdrawn'
    assert gm(user_id=alice_id, kind='openrouter', purpose='game', session_id=session).status_code == 403
    # Partie close : plus aucune clé, même acceptée.
    with Session(app.state.accounts.engine) as db:
        row = db.get(GameSession, session); row.state = 'closed'; db.add(row); db.commit()
    assert gm(user_id=host_id, kind='claude_api', purpose='game', session_id=session).status_code == 403
    record.assert_no_secret(caplog)


def test_subscription_mode_and_games_without_ai_choice(hub):
    app, _ = hub
    record = Recorder(app)
    host, alice = record.client('hote'), record.client('alice')
    game = launch(host, mode='claude_subscription')
    assert game['ai']['mode'] == 'claude_subscription' and game['ai']['model'] is None
    consent = host.get('/api/v1/me/ai-requests').json()['items'][0]['id'].removeprefix('provider-consent/')
    assert host.post('/api/v1/me/ai-requests/' + consent, json={'decision': 'accept'}).status_code == 409
    host.put('/api/v1/me/ai-providers/claude_subscription', json={})
    assert host.post('/api/v1/me/ai-requests/' + consent, json={'decision': 'accept'}).status_code == 200
    seat(app, alice, game)
    assert host.get('/api/v1/games/' + game['session_id'].removeprefix('session/')).json()['can_start'] is True
    # Sans choix de fournisseur (préprod, parties existantes) : comportement d'avant, aucun accord à attendre.
    plain = host.post('/api/v1/games', json={'universe_ref': UNIVERSE, 'edition_id': 'dnd5e-srd-5.2.1', 'gm_type': 'ai'})
    assert plain.status_code == 201 and plain.json()['ai'] is None
    human = host.post('/api/v1/games', json={'universe_ref': UNIVERSE, 'edition_id': 'dnd5e-srd-5.2.1',
                                             'gm_type': 'human', 'ai': {'mode': 'claude_subscription'}})
    assert human.json()['ai'] is None


def test_openrouter_keys_imported_from_media(hub, master):
    app, _ = hub
    cipher = Fernet(master.read_bytes())
    record = Recorder(app)
    alice, bob = record.client('alice'), record.client('bob')
    bob.put('/api/v1/me/ai-providers/openrouter', json={'api_key': OPENROUTER_KEY})
    items = [{'user_id': alice.user['id'], 'ciphertext': cipher.encrypt(REFUSED_KEY.encode()).decode(), 'media': True},
             {'user_id': bob.user['id'], 'ciphertext': cipher.encrypt(REFUSED_KEY.encode()).decode(), 'media': True},
             {'user_id': 'user/00000000-0000-4000-8000-000000000000', 'ciphertext': cipher.encrypt(b'x' * 20).decode()}]
    assert app.state.providers.import_keys(items) == {'imported': 1, 'kept': 1, 'unknown_user': 1}
    mine = alice.get('/api/v1/me/ai-providers').json()['items']
    assert mine == [{'kind': 'openrouter', 'last4': 'R000', 'media': True, 'updated_at': mine[0]['updated_at'],
                     'tested_at': None, 'test_result': None}]
    kept = bob.get('/api/v1/me/ai-providers').json()['items'][0]
    # La clé saisie dans le hub l'emporte, sans être cochée pour les médias à la place de l'ancienne (FIP-24).
    assert kept['last4'] == 'Ab12' and kept['media'] is False
    with pytest.raises(Exception):
        app.state.providers.import_keys([{'user_id': alice.user['id'],
                                          'ciphertext': Fernet(Fernet.generate_key()).encrypt(b'other').decode()}])


def test_import_command_reads_the_media_export(tmp_path, master, monkeypatch, capsys):
    """Format écrit par « rpg-media export-provider-keys » : {"items": [{user_id, ciphertext, media}]}."""
    import sys
    from rpg_hub.cli import main
    data = tmp_path / 'data'
    monkeypatch.setenv('HUB_DATA_DIR', str(data))
    monkeypatch.setenv('HUB_ORIGIN', 'http://localhost:8000')
    monkeypatch.setenv('HUB_DEVELOPMENT', 'true')
    monkeypatch.setenv('HUB_PROVIDER_KEY_FILE', str(master))
    app = create_app()
    alice = app.state.accounts.bootstrap('alice', PASSWORD)
    app.state.accounts.close()
    export = tmp_path / 'export.json'
    export.write_text(json.dumps({'items': [{'user_id': alice.id, 'media': True,
                                             'ciphertext': Fernet(master.read_bytes()).encrypt(OPENROUTER_KEY.encode()).decode()}]}))
    monkeypatch.setattr(sys, 'argv', ['rpg-hub', 'import-provider-keys', str(export)])
    main()
    output = capsys.readouterr().out
    assert 'Imported: 1' in output and OPENROUTER_KEY not in output
    app = create_app()
    try:
        with Session(app.state.accounts.engine) as db:
            row = db.get(ProviderCredential, (alice.id, 'openrouter'))
            assert row.last4 == 'Ab12' and row.media is True
    finally:
        app.state.accounts.close()


def accept_all(client, scope='game'):
    for item in client.get('/api/v1/me/ai-requests').json()['items']:
        if item['status'] == 'requested' and not item['closed']:
            ident = item['id'].removeprefix('provider-consent/')
            assert client.post('/api/v1/me/ai-requests/' + ident, json={'decision': 'accept', 'scope': scope}).status_code == 200


def patch_state(client, session, state):
    ident = session.removeprefix('session/')
    with Session(client.app.state.accounts.engine) as db:
        version = db.get(GameSession, session).version
    return client.patch('/api/v1/sessions/' + ident, json={'expected_version': version, 'state': state})


def test_no_ai_start_without_consent_by_any_route(hub):
    """Revue B1 : « Démarrer la session » (PATCH) ne contourne pas l'accord du fournisseur principal."""
    app, _ = hub
    record = Recorder(app)
    host, alice = record.client('hote'), record.client('alice')
    game = launch(host)
    seat(app, alice, game)
    refused = patch_state(host, game['session_id'], 'running')
    assert refused.status_code == 409 and refused.json()['error']['details'] == [{'code': 'ai_provider_pending'}]
    assert host.post('/api/v1/games/' + game['session_id'].removeprefix('session/') + '/start').status_code == 409
    host.put('/api/v1/me/ai-providers/claude_api', json={'api_key': CLAUDE_KEY})
    accept_all(host)
    assert patch_state(host, game['session_id'], 'running').status_code == 200


def test_config_is_per_campaign_and_changes_between_sessions(hub):
    """Revue B2 : la configuration vaut pour la campagne ; l'accord « toute la campagne » couvre la séance suivante,
    l'accord « cette séance » est redemandé ; l'hôte change le fournisseur entre deux séances."""
    app, secrets = hub
    record = Recorder(app)
    host, alice, bob = record.client('hote'), record.client('alice'), record.client('bob')
    gm = service(app, secrets, 'gm-agents')
    host.put('/api/v1/me/ai-providers/claude_api', json={'api_key': CLAUDE_KEY})
    game = launch(host)
    ident, first = game['session_id'].removeprefix('session/'), game['session_id']
    seat(app, alice, game)
    seat(app, bob, game)
    accept_all(host, 'campaign')
    assert host.post(f'/api/v1/games/{ident}/start').status_code == 200
    assert patch_state(host, first, 'closed').status_code == 200
    planned = host.post('/api/v1/campaigns/' + game['campaign_id'].removeprefix('campaign/') + '/sessions',
                        json={'names': {'fr': 'Séance 2'}, 'scheduled_at': '2027-01-10T20:00:00+00:00'})
    assert planned.status_code == 201, planned.text
    second = planned.json()['id']
    host_id = host.user['id']
    assert gm(user_id=host_id, kind='claude_api', purpose='game', session_id=second).status_code == 403  # planifiée
    assert patch_state(host, second, 'open').status_code == 200
    assert gm(user_id=host_id, kind='claude_api', purpose='game', session_id=second).status_code == 200
    # Entre deux séances, l'hôte confie le MJ IA à alice : son accord vaut pour cette séance seulement.
    changed = host.put(f'/api/v1/games/{ident}/ai', json={'mode': 'openrouter', 'model': 'anthropic/claude-sonnet-5.5',
                                                         'provider_id': alice.user['id']})
    assert changed.status_code == 200, changed.text
    assert changed.json()['ai']['session_id'] == second and changed.json()['ai']['pending'] == ['alice']
    alice.put('/api/v1/me/ai-providers/openrouter', json={'api_key': OPENROUTER_KEY})
    accept_all(alice)
    assert gm(user_id=alice.user['id'], kind='openrouter', purpose='game', session_id=second).status_code == 200
    assert patch_state(host, second, 'running').status_code == 200
    assert host.put(f'/api/v1/games/{ident}/ai', json={'mode': 'claude_subscription'}).status_code == 409  # en cours
    assert patch_state(host, second, 'closed').status_code == 200
    third = host.post('/api/v1/campaigns/' + game['campaign_id'].removeprefix('campaign/') + '/sessions',
                      json={'names': {'fr': 'Séance 3'}, 'scheduled_at': '2027-01-17T20:00:00+00:00'}).json()['id']
    # Nouvelle séance : l'accord limité à la séance précédente ne suffit pas, il est redemandé tout de suite.
    assert gm(user_id=alice.user['id'], kind='openrouter', purpose='game', session_id=third).status_code == 403
    assert alice.get('/api/v1/me/ai-requests').json()['pending'] == 1
    assert patch_state(host, third, 'open').status_code == 200
    assert patch_state(host, third, 'running').status_code == 409


def test_consent_covers_the_accepted_mode_and_model_only(hub):
    """Revue B3 : changer la façon ou le modèle d'un membre désigné redemande son accord."""
    app, secrets = hub
    record = Recorder(app)
    host, alice = record.client('hote'), record.client('alice')
    gm = service(app, secrets, 'gm-agents')
    game = launch(host, mode='claude_subscription')
    ident, session = game['session_id'].removeprefix('session/'), game['session_id']
    seat(app, alice, game)
    host.put('/api/v1/me/ai-providers/claude_subscription', json={})
    host.put('/api/v1/me/ai-providers/claude_api', json={'api_key': CLAUDE_KEY})
    accept_all(host, 'campaign')
    assert host.get('/api/v1/games/' + ident).json()['ai']['ready'] is True
    switched = host.put(f'/api/v1/games/{ident}/ai', json={'mode': 'claude_api', 'model': 'claude-haiku-5-5'}).json()['ai']
    assert switched['provider']['consent'] == 'requested' and switched['ready'] is False
    assert gm(user_id=host.user['id'], kind='claude_api', purpose='game', session_id=session).status_code == 403
    accept_all(host)
    assert gm(user_id=host.user['id'], kind='claude_api', purpose='game', session_id=session).status_code == 200
    pricier = host.put(f'/api/v1/games/{ident}/ai', json={'mode': 'claude_api', 'model': 'claude-sonnet-5-5'}).json()['ai']
    assert pricier['provider']['consent'] == 'requested'
    assert gm(user_id=host.user['id'], kind='claude_api', purpose='game', session_id=session).status_code == 403
    request = host.get('/api/v1/me/ai-requests').json()['items'][0]
    assert request['terms'] == [{'mode': 'claude_api', 'model': 'claude-sonnet-5-5'}]


def test_member_who_left_no_longer_provides_and_stale_requests_stay_closed(hub):
    """Revue mineurs 2 et 5 : membre parti, demande d'une séance close."""
    from rpg_hub.core.campaigns import Membership
    app, secrets = hub
    record = Recorder(app)
    host, alice = record.client('hote'), record.client('alice')
    gm = service(app, secrets, 'gm-agents')
    game = launch(host)
    ident, session = game['session_id'].removeprefix('session/'), game['session_id']
    seat(app, alice, game)
    alice.put('/api/v1/me/ai-providers/openrouter', json={'api_key': OPENROUTER_KEY})
    assert host.put(f'/api/v1/games/{ident}/ai', json={'mode': 'openrouter', 'model': 'anthropic/claude-sonnet-5.5',
                                                       'provider_id': alice.user['id']}).status_code == 200
    accept_all(alice, 'campaign')
    assert gm(user_id=alice.user['id'], kind='openrouter', purpose='game', session_id=session).status_code == 200
    with Session(app.state.accounts.engine) as db:
        member = db.get(Membership, (game['campaign_id'], alice.user['id'])); member.active = False
        db.add(member); db.commit()
    assert gm(user_id=alice.user['id'], kind='openrouter', purpose='game', session_id=session).status_code == 403
    assert host.get('/api/v1/games/' + ident).json()['ai']['ready'] is False
    stale = launch(host)
    with Session(app.state.accounts.engine) as db:
        row = db.get(GameSession, stale['session_id']); row.state = 'closed'; db.add(row); db.commit()
    host.put('/api/v1/me/ai-providers/claude_api', json={'api_key': CLAUDE_KEY})
    item = next(i for i in host.get('/api/v1/me/ai-requests').json()['items'] if i['session_id'] == stale['session_id'])
    assert item['closed'] is True
    assert host.post('/api/v1/me/ai-requests/' + item['id'].removeprefix('provider-consent/'),
                     json={'decision': 'accept', 'scope': 'campaign'}).status_code == 409


def test_new_terms_reach_every_planned_session_and_stale_requests_are_not_pending(hub):
    """Revue 2, mineurs 1, 2 et 5 : changer les termes redemande l'accord pour toutes les séances à venir ; les demandes
    périmées ne comptent plus ; aucune clé pour une séance seulement planifiée."""
    app, secrets = hub
    record = Recorder(app)
    host, alice = record.client('hote'), record.client('alice')
    gm = service(app, secrets, 'gm-agents')
    game = launch(host)
    ident, first = game['session_id'].removeprefix('session/'), game['session_id']
    seat(app, alice, game)
    alice.put('/api/v1/me/ai-providers/openrouter', json={'api_key': OPENROUTER_KEY})
    assert host.put(f'/api/v1/games/{ident}/ai', json={'mode': 'openrouter', 'model': 'anthropic/claude-haiku-5.5',
                                                       'provider_id': alice.user['id']}).status_code == 200
    second = host.post('/api/v1/campaigns/' + game['campaign_id'].removeprefix('campaign/') + '/sessions',
                       json={'names': {'fr': 'Séance 2'}, 'scheduled_at': '2027-01-10T20:00:00+00:00'}).json()['id']
    assert host.put(f'/api/v1/games/{ident}/ai', json={'mode': 'openrouter', 'model': 'anthropic/claude-sonnet-5.5',
                                                       'provider_id': alice.user['id']}).status_code == 200
    with Session(app.state.accounts.engine) as db:
        row = db.get(GameSession, first); row.state = 'closed'; db.add(row); db.commit()
    requests = alice.get('/api/v1/me/ai-requests').json()
    live = [i for i in requests['items'] if i['session_id'] == second]
    assert [i['terms'] for i in live] == [[{'mode': 'openrouter', 'model': 'anthropic/claude-sonnet-5.5'}]]
    assert requests['pending'] == 1
    accept_all(alice)
    lobby = host.get('/api/v1/games/' + ident).json()['ai']
    assert lobby['session_id'] == second and lobby['provider']['consent'] == 'accepted'
    assert gm(user_id=alice.user['id'], kind='openrouter', purpose='game', session_id=second).status_code == 403  # planifiée
    assert patch_state(host, second, 'open').status_code == 200
    assert gm(user_id=alice.user['id'], kind='openrouter', purpose='game', session_id=second).status_code == 200
