"""Journal souvenir de fin de campagne (CDC Exports PDF, lot 3 : PDF-9, PDF-10). Acceptation : campagne terminée →
souvenir généré une fois (pas de doublon si la fin est redemandée), notification à chaque joueur, version joueurs
téléchargée par un joueur, version MJ par le MJ seul (403 sinon), langue de chaque joueur respectée."""
import io
import time

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from rpg_hub.core.accounts import AccountError
from test_journal_exports import RECAP, SECRET, pages, world  # noqa: F401 - fixture
from test_sessions import ORIGIN, PASSWORD, setup  # noqa: F401 - fixture

COMBOS = {('players', 'fr'), ('players', 'en'), ('gm', 'fr'), ('gm', 'en')}


def settled(app, actor, campaign, timeout=60):
    store = app.state.souvenirs
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        view = store.list(actor, campaign.id)
        if view['items'] and all(item['status'] in ('ready', 'failed') for item in view['items']):
            return view
        time.sleep(0.05)
    raise AssertionError('souvenir too slow')


def text_of(pdf):
    return '\n'.join(pages(PdfReader(io.BytesIO(pdf))))


def test_ending_generates_each_version_once(world):
    app, (gm, alice, outsider), campaign, fake = world
    store = app.state.souvenirs
    for actor, status in ((alice, 404), (outsider, 404)):
        with pytest.raises(AccountError) as error:
            store.end(actor, campaign.id, request_id='r')
        assert error.value.status == status
    assert not fake.calls
    first = store.end(gm, campaign.id, request_id='r')
    assert first['ended_at'] is not None
    view = settled(app, gm, campaign)
    assert {(i['version'], i['lang']) for i in view['items']} == COMBOS
    assert {i['status'] for i in view['items']} == {'ready'}
    generated = [call for call in fake.calls if call[0] == 'texts']
    assert sorted((c[2]['version'], c[2]['lang']) for c in generated) == sorted(COMBOS)
    assert {c[1] for c in generated} == {gm['sub']}  # au nom du MJ, la version joueurs reste celle des joueurs
    # La fin redemandée (double clic, deux onglets) ne refait rien.
    again = store.end(gm, campaign.id, request_id='r')
    assert again['ended_at'] == first['ended_at']
    assert settled(app, gm, campaign) == view
    assert len([call for call in fake.calls if call[0] == 'texts']) == 4
    assert app.state.campaigns.get(gm, campaign.id).ended_at is not None


def test_players_get_the_players_version_in_their_language_and_the_gm_version_is_gm_only(world):
    app, (gm, alice, outsider), campaign, _ = world
    store = app.state.souvenirs
    store.end(gm, campaign.id, request_id='r')
    settled(app, gm, campaign)
    assert {(i['version'], i['lang']) for i in settled(app, alice, campaign)['items']} == {('players', 'fr'),
                                                                                           ('players', 'en')}
    french, name = store.download(alice, campaign.id, 'players', 'fr')
    text = text_of(french)
    assert 'Version joueurs' in text and RECAP in text and 'SECRET-MARQUEUR' not in text and 'MJ seul' not in text
    assert name.startswith('souvenir-players-fr-')
    english, _ = store.download(alice, campaign.id, 'players', 'en')
    assert 'Players version' in text_of(english) and 'SECRET-MARQUEUR' not in text_of(english)
    with pytest.raises(AccountError) as error:
        store.download(alice, campaign.id, 'gm', 'fr')
    assert error.value.status == 403
    with pytest.raises(AccountError) as error:
        store.download(outsider, campaign.id, 'players', 'fr')
    assert error.value.status == 404
    full, _ = store.download(gm, campaign.id, 'gm', 'en')
    assert 'SECRET-MARQUEUR' in text_of(full) and all('GM ONLY' in page for page in pages(PdfReader(io.BytesIO(full))))
    # Le souvenir est le seul PDF conservé : il se télécharge autant de fois qu'on veut.
    assert store.download(alice, campaign.id, 'players', 'fr')[0] == french


def test_each_member_is_notified_once_until_they_download(world):
    app, (gm, alice, outsider), campaign, _ = world
    store = app.state.souvenirs
    assert store.notices(alice) == {'items': [], 'unseen': 0}
    store.end(gm, campaign.id, request_id='r')
    settled(app, gm, campaign)
    store.end(gm, campaign.id, request_id='r')
    for actor in (gm, alice):
        notices = store.notices(actor)
        assert notices['unseen'] == 1 and [n['campaign_ref'] for n in notices['items']] == [campaign.id]
        assert notices['items'][0]['name'] == 'Adventure'
    assert store.notices(outsider)['unseen'] == 0
    store.download(alice, campaign.id, 'players', 'en')
    assert store.notices(alice)['unseen'] == 0 and store.notices(gm)['unseen'] == 1


def test_a_failed_version_is_generated_again_when_the_end_is_asked_again(world):
    app, (gm, alice, _), campaign, fake = world
    store = app.state.souvenirs
    fake.down = {'gm-agents'}
    store.end(gm, campaign.id, request_id='r')
    view = settled(app, gm, campaign)
    status = {(i['version'], i['lang']): i['status'] for i in view['items']}
    assert status[('players', 'fr')] == 'failed' and status[('gm', 'fr')] == 'ready'  # le hub a les textes du MJ
    assert store.notices(alice)['unseen'] == 0  # rien à télécharger pour les joueurs : pas encore de notification
    with pytest.raises(AccountError) as error:
        store.download(alice, campaign.id, 'players', 'fr')
    assert error.value.status == 409
    fake.down = set()
    fake.calls.clear()
    store.end(gm, campaign.id, request_id='r')
    assert {i['status'] for i in settled(app, gm, campaign)['items']} == {'ready'}
    assert sorted(c[2]['version'] for c in fake.calls if c[0] == 'texts') == ['players', 'players']
    assert store.notices(alice)['unseen'] == 1


def test_rest_end_list_and_download(world):
    app, (gm, alice, _), campaign, _ = world
    base = '/api/v1/campaigns/' + campaign.id.split('/')[1]
    with TestClient(app, base_url=ORIGIN) as client:
        def login(name):
            client.cookies.clear()
            answer = client.post('/api/v1/auth/login', headers={'Origin': ORIGIN}, json={'username': name, 'password': PASSWORD})
            return {'Origin': ORIGIN, 'X-CSRF-Token': answer.json()['csrf_token']}
        csrf = login('alice')
        assert client.post(base + '/end', headers=csrf).status_code == 404
        assert client.get(base + '/souvenirs').json() == {'ended_at': None, 'items': []}
        csrf = login('admin')
        assert client.post(base + '/end').status_code == 403  # sans jeton CSRF
        ended = client.post(base + '/end', headers=csrf)
        assert ended.status_code == 200 and ended.json()['ended_at']
        assert client.get(base).json()['ended_at'] == ended.json()['ended_at']
        settled(app, gm, campaign)
        login('alice')
        assert client.get('/api/v1/me/souvenirs').json()['unseen'] == 1
        pdf = client.get(base + '/souvenirs/players/en')
        assert pdf.status_code == 200 and pdf.headers['content-type'] == 'application/pdf'
        assert 'attachment' in pdf.headers['content-disposition'] and 'no-store' in pdf.headers['cache-control']
        assert 'Players version' in text_of(pdf.content)
        assert client.get(base + '/souvenirs/gm/en').status_code == 403
        assert client.get(base + '/souvenirs/gm/de').status_code == 422
        assert client.get('/api/v1/me/souvenirs').json()['unseen'] == 0
