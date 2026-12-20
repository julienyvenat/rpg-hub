"""Journal de campagne en PDF (CDC Exports PDF, lot 2). Acceptation : la version joueurs ne contient aucun secret (test
par rôle, avec un secret marqueur) ; la version MJ porte « MJ seul » sur chaque page ; un joueur reçoit 403 sur la version
MJ ; illustrations présentes ; progression visible ; FR + EN ; le PDF n'est pas conservé après le téléchargement."""
import io
import json
import time
from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfReader
from sqlmodel import Session

from rpg_hub.core.accounts import AccountError, now
from rpg_hub.core.memory import MemoryEntry
from rpg_hub.identity.claims import verify_token
from test_sessions import ORIGIN, PASSWORD, setup  # noqa: F401 - fixture

SECRET = 'SECRET-MARQUEUR le gardien est le chef du culte'
RECAP = 'Vous avez débarqué sur le quai brumeux.'


def png(colour):
    out = io.BytesIO()
    Image.new('RGB', (40, 30), colour).save(out, format='PNG')
    return out.getvalue()


ASSETS = {
    'cover': [{'id': 'asset/' + 'c' * 8 + '-0000-4000-8000-' + '0' * 12, 'type': 'cover', 'revealed': True,
               'created_at': '2026-01-01T00:00:00Z', 'url': '/api/v1/assets/cccccccc-0000-4000-8000-000000000000/file'}],
    'scene': [{'id': 'asset/s1', 'type': 'scene', 'revealed': True, 'created_at': '2099-01-01T00:00:00Z',
               'url': '/api/v1/assets/11111111-0000-4000-8000-000000000000/file'},
              {'id': 'asset/s2', 'type': 'scene', 'revealed': False, 'created_at': '2099-01-02T00:00:00Z',
               'url': '/api/v1/assets/22222222-0000-4000-8000-000000000000/file'}],
}


class FakeServices:
    """gm-agents and rpg-media as the hub sees them (Dependencies): calls are recorded."""

    def __init__(self, sessions):
        self.sessions, self.calls, self.down = sessions, [], set()

    def journal_texts(self, campaign_id, body, actor, request_id):
        self.calls.append(('texts', actor['sub'], json.loads(json.dumps(body))))
        if 'gm-agents' in self.down:
            raise AccountError('dependency_unavailable', 503)
        players = body['version'] == 'players'
        return {'version': body['version'], 'lang': body['lang'], 'intro': 'Il était une fois le phare.',
                'chapters': [{'session_ref': c['session_ref'], 'text': RECAP if players and i == 0 else None,
                              'bridge': 'Puis vint ' + c['title'] + '.'} for i, c in enumerate(body['chapters'])],
                'npcs': [{'name': 'Maëlle', 'text': 'Elle tient le bac.'}] if players else [],
                'places': [{'name': 'Le quai', 'text': 'Brumeux.'}] if players else []}

    def media_assets(self, campaign_id, kind, actor, request_id, *, revealed_only):
        self.calls.append(('assets', actor['sub'], kind, revealed_only))
        if 'media' in self.down:
            raise AccountError('dependency_unavailable', 503)
        return [a for a in ASSETS[kind] if a['revealed'] or not revealed_only]

    def media_file(self, url, actor, request_id):
        self.calls.append(('file', url))
        return png('red') if '1111' in url else png('blue')


@pytest.fixture
def world(setup):  # noqa: F811
    app, (gm, alice, outsider), campaign = setup
    store = app.state.sessions
    played = []
    for day, name in ((1, 'La traversée'), (2, 'Le phare')):
        game = store.plan(gm, campaign.id, {'fr': name, 'en': name + ' (en)'}, now() + timedelta(days=day))
        for version, state in ((1, 'open'), (2, 'running'), (3, 'closed')):
            game = store.update(gm, game.id, version, state=state)
        played.append(game)
    store.plan(gm, campaign.id, {'fr': 'À venir'}, now() + timedelta(days=9))  # pas encore jouée : pas de chapitre
    with Session(app.state.accounts.engine) as db:
        for kind, title, text, session in (('summary', 'Séance 1', SECRET, played[0].id),
                                           ('summary', 'Pistes', 'Pistes pour la suite', played[0].id),
                                           ('npc', 'Le gardien', SECRET, played[0].id),
                                           ('place_visited', 'La crypte', 'Sous le phare', played[1].id)):
            db.add(MemoryEntry(campaign_id=campaign.id, session_id=session, kind=kind, title=title, text=text, source='ai',
                               created_by='service/gm-agents', updated_by='service/gm-agents',
                               key='ai/summary/next-session-x' if title == 'Pistes' else None))
        db.commit()
    fake = FakeServices(played)
    app.state.journal_exports.dependencies = fake
    yield app, (gm, alice, outsider), campaign, fake


def ready(app, actor, job, timeout=30):
    store = app.state.journal_exports
    seen = []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        view = store.get(actor, job['id'])
        seen.append(view['progress'])
        if view['status'] in ('ready', 'failed'):
            return view, seen
        time.sleep(0.02)
    raise AssertionError('export too slow')


def export(app, actor, campaign, **options):
    job = app.state.journal_exports.start(actor, campaign.id, **{'version': 'players', 'ink': 'normal', 'lang': 'fr',
                                                                 'request_id': 'req-test', **options})
    view, _ = ready(app, actor, job)
    assert view['status'] == 'ready', view
    pdf, filename = app.state.journal_exports.take(actor, job['id'])
    return PdfReader(io.BytesIO(pdf)), filename


def pages(reader):
    return [page.extract_text() for page in reader.pages]


def images(reader):
    return sum(len(page.images) for page in reader.pages)


def test_players_version_has_no_secret_even_for_the_gm(world):
    app, (gm, alice, _), campaign, fake = world
    for actor in (alice, gm):
        fake.calls.clear()
        reader, filename = export(app, actor, campaign)
        text = '\n'.join(pages(reader))
        assert 'SECRET-MARQUEUR' not in text and 'Pistes pour la suite' not in text
        assert 'Version joueurs' in text and 'MJ seul' not in text.replace('\n', ' ')
        assert RECAP in text and 'Puis vint La traversée.' in text and 'Il était une fois le phare.' in text
        assert 'Maëlle' in text and 'Le quai' in text
        assert 'Chapitre 2' not in text  # « Le phare » n'a pas de résumé joueurs : pas de chapitre vide
        assert filename.startswith('journal-players-')
        # Rien du MJ n'est envoyé à gm-agents pour cette version ; seules les images révélées sont demandées.
        texts = next(call for call in fake.calls if call[0] == 'texts')[2]
        assert set(texts) == {'version', 'lang', 'chapters'} and SECRET not in json.dumps(texts)
        assert [c['title'] for c in texts['chapters']] == ['La traversée', 'Le phare']  # séances jouées seulement
        assert {call[3] for call in fake.calls if call[0] == 'assets'} == {True}
        assert images(reader) == 2  # couverture + une scène révélée, jamais la scène cachée
        assert not any('2222' in call[1] for call in fake.calls if call[0] == 'file')


def test_gm_version_is_stamped_on_every_page_and_forbidden_to_players(world):
    app, (gm, alice, outsider), campaign, fake = world
    store = app.state.journal_exports
    with pytest.raises(AccountError) as error:
        store.start(alice, campaign.id, version='gm', ink='normal', lang='fr', request_id='r')
    assert error.value.status == 403
    with pytest.raises(AccountError) as error:
        store.start(outsider, campaign.id, version='players', ink='normal', lang='fr', request_id='r')
    assert error.value.status == 404
    assert not fake.calls  # refusé avant toute lecture
    reader, _ = export(app, gm, campaign, version='gm')
    texts = pages(reader)
    assert len(texts) >= 4 and all('MJ SEUL' in page for page in texts)
    joined = '\n'.join(texts)
    assert 'SECRET-MARQUEUR' in joined and 'Le gardien' in joined and 'La crypte' in joined
    assert 'Pistes pour la suite' not in joined  # suggestions de la séance suivante : pas un chapitre
    assert images(reader) == 3  # le MJ voit aussi la scène non révélée
    body = next(call for call in fake.calls if call[0] == 'texts')[2]
    assert body['chapters'][0]['summary'] == SECRET and body['npcs'][0]['name'] == 'Le gardien'
    reader, _ = export(app, gm, campaign, version='gm', lang='en', ink='light')
    texts = pages(reader)
    assert all('GM ONLY' in page for page in texts) and 'CHAPTER 1' in '\n'.join(texts)
    assert 'La traversée (en)' in '\n'.join(texts) and 'Full version' in '\n'.join(texts)


def test_progress_single_download_and_nothing_kept(world, tmp_path):
    app, (gm, alice, _), campaign, _ = world
    with TestClient(app, base_url=ORIGIN) as client:
        login = client.post('/api/v1/auth/login', headers={'Origin': ORIGIN}, json={'username': 'alice', 'password': PASSWORD})
        csrf = {'Origin': ORIGIN, 'X-CSRF-Token': login.json()['csrf_token']}
        url = '/api/v1/campaigns/' + campaign.id.split('/')[1] + '/journal-exports'
        assert client.post(url, json={'version': 'players'}).status_code == 403  # sans jeton CSRF
        assert client.post(url, headers=csrf, json={'version': 'gm'}).status_code == 403
        started = client.post(url, headers=csrf, json={'version': 'players', 'lang': 'en'})
        assert started.status_code == 202, started.text
        job = started.json()
        assert job['status'] in ('queued', 'running', 'ready') and job['lang'] == 'en'
        ident = job['id'].split('/')[1]
        progress = []
        for _ in range(1500):
            view = client.get('/api/v1/journal-exports/' + ident)
            assert view.status_code == 200 and view.headers['cache-control'] == 'no-store'
            progress.append(view.json()['progress'])
            if view.json()['status'] == 'ready':
                break
            time.sleep(0.02)
        assert progress[-1] == 100 and progress == sorted(progress)
        pdf = client.get('/api/v1/journal-exports/' + ident + '/file')
        assert pdf.status_code == 200 and pdf.headers['content-type'] == 'application/pdf'
        assert pdf.headers['cache-control'] == 'no-store' and 'attachment' in pdf.headers['content-disposition']
        assert 'Players version' in '\n'.join(pages(PdfReader(io.BytesIO(pdf.content))))
        # Téléchargé une fois : plus rien sur le serveur.
        assert client.get('/api/v1/journal-exports/' + ident + '/file').status_code == 404
        assert client.get('/api/v1/journal-exports/' + ident).status_code == 404
    assert not list(tmp_path.rglob('*.pdf'))
    assert ident not in json.dumps(list(app.state.journal_exports.jobs))


def test_one_export_at_a_time_owner_only_and_humans_only(world):
    app, (gm, alice, _), campaign, _ = world
    store = app.state.journal_exports
    with store.renders, store.renders:  # rendus occupés : l'export reste en file
        job = store.start(alice, campaign.id, version='players', ink='normal', lang='fr', request_id='r')
        with pytest.raises(AccountError) as error:
            store.start(alice, campaign.id, version='players', ink='light', lang='fr', request_id='r')
        assert error.value.status == 409
        with pytest.raises(AccountError) as error:
            store.get(gm, job['id'])  # l'export d'un autre n'existe pas pour lui
        assert error.value.status == 404
        with pytest.raises(AccountError) as error:
            store.take(alice, job['id'])
        assert error.value.status == 409
    assert ready(app, alice, job)[0]['status'] == 'ready'
    again = store.start(alice, campaign.id, version='players', ink='light', lang='fr', request_id='r')
    assert job['id'] not in store.jobs and again['id'] in store.jobs  # l'export jamais téléchargé est remplacé
    assert ready(app, alice, again)[0]['status'] == 'ready'
    machine = {'sub': 'service/table', 'token_use': 'service', 'scope': ['hub:read'], 'campaigns': {}}
    with pytest.raises(AccountError) as error:
        store.start(machine, campaign.id, version='players', ink='normal', lang='fr', request_id='r')
    assert error.value.status == 403


def test_services_down(world):
    app, (gm, alice, _), campaign, fake = world
    store = app.state.journal_exports
    fake.down = {'gm-agents', 'media'}
    job = store.start(alice, campaign.id, version='players', ink='normal', lang='fr', request_id='r')
    view, _ = ready(app, alice, job)
    assert view['status'] == 'failed' and view['error'] == 'dependency_unavailable'
    # Version MJ : le hub a les textes ; le livre sort sans liaisons ni illustrations.
    reader, _ = export(app, gm, campaign, version='gm')
    text = '\n'.join(pages(reader))
    assert 'SECRET-MARQUEUR' in text and 'Puis vint' not in text and images(reader) == 0


def test_outbound_calls_use_fresh_member_tokens_and_fixed_urls(world):
    from rpg_hub.core.dependencies import Dependencies
    app, (gm, alice, _), campaign, _ = world
    seen = []

    def upstream(request):
        seen.append((request.method, request.url, request.headers['Authorization']))
        if request.url.path.endswith('/journal-texts'):
            return httpx.Response(200, json={'chapters': []})
        if request.url.path == '/api/v1/assets':
            return httpx.Response(200, json={'items': [{'revealed': True}, {'revealed': False}], 'total': 2})
        return httpx.Response(200, content=b'img')
    app.state.issuer.rotate()
    deps = Dependencies(app.state.issuer, app.state.settings, transport=httpx.MockTransport(upstream))
    deps.journal_texts(campaign.id, {'version': 'players'}, alice, 'r')
    assert len(deps.media_assets(campaign.id, 'scene', gm, 'r', revealed_only=True)) == 1
    assert deps.media_file('/api/v1/assets/11111111-0000-4000-8000-000000000000/file', gm, 'r') == b'img'
    with pytest.raises(AccountError):
        deps.media_file('https://evil.test/x', gm, 'r')
    texts, assets, file = seen
    assert str(texts[1]).startswith('https://gm-agents.jdr.yvenat.eu/api/v1/campaigns/')
    assert assets[1].params['revealed'] == 'true' and assets[1].params['campaign_ref'] == campaign.id
    for (_, _, header), audience, scope in ((texts, 'rpg-gm-agents', 'gm-agents:journal'),
                                              (assets, 'rpg-media', 'media:read'), (file, 'rpg-media', 'media:read')):
        claims = verify_token(header.removeprefix('Bearer '), app.state.issuer.jwks(), issuer=ORIGIN, audience=audience)
        assert claims['scope'] == [scope] and claims['token_use'] == 'user'
