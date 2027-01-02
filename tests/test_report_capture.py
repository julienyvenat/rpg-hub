"""Messages d'erreur guidés v1.1, lot 4 : capteur de bugs du signalement (ME-17 à ME-20, côté hub).

Le signalement porte une capture de l'écran (sauf si la personne l'a décochée), l'état technique de l'écran et un
numéro ; aucune clé n'y figure ; seul l'admin lit la capture, avec sa session navigateur."""
import base64
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from rpg_hub.core.sante import PlayerReport

from test_games import ORIGIN
from test_guided_messages import game_with_players, hub, report, service_token, user_id  # noqa: F401 (fixture)

# Plus petits fichiers que le navigateur pourrait produire : seule leur signature compte pour le hub.
PNG = b'\x89PNG\r\n\x1a\n' + b'\x00' * 32
JPEG = b'\xff\xd8\xff\xe0' + b'\x00' * 32


def data_url(kind, raw):
    return f'data:image/{kind};base64,' + base64.b64encode(raw).decode()


STATE = {'viewport': {'width': 390, 'height': 844, 'ratio': 3.0},
         'browser': 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Safari/604.1',
         'errors': [{'at': '2026-12-21T10:00:00.000Z', 'text': 'turn_failed (503)'}],
         'events': [{'at': '2026-12-21T09:59:58.000Z', 'text': 'roll.result'}]}


def items(host):
    return [item for group in host.get('/api/v1/admin/health/reports').json()['groups'] for item in group['items']]


def test_a_report_carries_its_capture_its_technical_state_and_a_number(hub, monkeypatch):
    app, _ = hub
    monkeypatch.setenv('RPG_VERSION', '2026.12.21-abc1234')
    host, hh, game, players = game_with_players(app)
    client, headers = players['alice']
    sent = report(client, headers, text='Le bouton ne répond plus.', capture=data_url('png', PNG), state=STATE)
    assert sent.status_code == 201 and set(sent.json()) == {'id', 'at', 'number'}
    first = sent.json()['number']
    # Capture décochée : le signalement part sans elle, avec le numéro suivant.
    second = report(client, headers, state=STATE)
    assert second.status_code == 201 and second.json()['number'] == first + 1
    listed = {item['number']: item for item in items(host)}
    item = listed[first]
    assert item['capture'] is True and listed[first + 1]['capture'] is False
    # L'écran donne sa taille, son navigateur, ses erreurs et ses derniers événements ; le hub ajoute sa version.
    assert item['state'] == STATE | {'version': '2026.12.21-abc1234'}
    capture = host.get(f'/api/v1/admin/health/reports/{first}/capture')
    assert capture.status_code == 200 and capture.content == PNG
    assert capture.headers['content-type'] == 'image/png'
    assert capture.headers['x-content-type-options'] == 'nosniff' and capture.headers['cache-control'] == 'no-store'
    assert host.get(f'/api/v1/admin/health/reports/{first + 1}/capture').status_code == 404
    assert host.get('/api/v1/admin/health/reports/9999/capture').status_code == 404


def test_only_the_admin_sees_a_capture_even_one_of_a_gm_screen(hub):
    app, _ = hub
    host, hh, game, players = game_with_players(app)
    client, headers = players['alice']
    number = report(client, headers, screen='gm', capture=data_url('jpeg', JPEG)).json()['number']
    route = f'/api/v1/admin/health/reports/{number}/capture'
    assert client.get(route).status_code == 403  # la personne qui a signalé ne la relit pas
    assert TestClient(app, base_url=ORIGIN).get(route).status_code == 401
    assert host.get(route, headers=service_token(app, 'table', ['hub:read'], game)).status_code == 403
    response = host.get(route)
    assert response.status_code == 200 and response.content == JPEG and response.headers['content-type'] == 'image/jpeg'


def test_no_key_reaches_the_technical_state(hub):
    app, _ = hub
    host, hh, game, players = game_with_players(app)
    client, headers = players['alice']
    leaky = STATE | {'errors': [{'at': '2026-12-21T10:00:00.000Z',
                                 'text': 'fetch failed Authorization: Bearer sk-ant-api03-abcdefghijklmnopqrstu'}],
                     'browser': 'Mozilla/5.0 password=hunter2'}
    number = report(client, headers, state=leaky).json()['number']
    item = next(item for item in items(host) if item['number'] == number)
    dumped = repr(item['state'])
    assert 'sk-ant' not in dumped and 'hunter2' not in dumped and '[redacted]' in dumped
    # L'écran ne peut rien glisser d'autre que les champs prévus (jeton, stockage local…) ni choisir la version.
    assert report(client, headers, state=STATE | {'token': 'abc'}).status_code == 422
    assert report(client, headers, state=STATE | {'viewport': {'width': 1, 'height': 1, 'ratio': 1, 'x': 1}}).status_code == 422
    assert report(client, headers, state=STATE | {'version': 'n’importe quoi'}).status_code == 422
    assert report(client, headers, state=STATE | {'errors': STATE['errors'] * 21}).status_code == 422


def test_no_key_reaches_the_sentence_of_the_player(hub):
    app, _ = hub
    host, hh, game, players = game_with_players(app)
    client, headers = players['alice']
    number = report(client, headers, text='ma clé sk-ant-api03-abcdefghijklmnopqrstu password=hunter2').json()['number']
    item = next(item for item in items(host) if item['number'] == number)
    assert '[redacted]' in item['text'] and 'sk-ant' not in item['text'] and 'hunter2' not in item['text']


def test_a_capture_must_be_a_real_image_of_reasonable_size(hub):
    app, _ = hub
    host, hh, game, players = game_with_players(app)
    client, headers = players['alice']
    html = base64.b64encode(b'<script>alert(1)</script>').decode()
    assert report(client, headers, capture='data:text/html;base64,' + html).status_code == 422
    assert report(client, headers, capture='data:image/png;base64,' + html).status_code == 422  # pas une image PNG
    assert report(client, headers, capture=data_url('png', JPEG)).status_code == 422  # type annoncé ≠ contenu
    assert report(client, headers, capture='data:image/png;base64,%%%').status_code == 422
    assert report(client, headers, capture=data_url('jpeg', JPEG + b'\x00' * 3_000_000)).status_code == 422


def test_the_table_forwards_capture_state_and_version_of_its_screen(hub):
    app, _ = hub
    host, hh, game, players = game_with_players(app)
    table = service_token(app, 'table', ['hub:read', 'hub:membership', 'hub:append'], game)
    body = {'screen': 'player', 'session_id': game['session_id'], 'user_id': user_id(app, 'alice'),
            'capture': data_url('jpeg', JPEG), 'state': STATE | {'version': 'table-2026.12.21'}}
    sent = host.post('/api/v1/reports', json=body, headers=table)
    assert sent.status_code == 201
    item = next(item for item in items(host) if item['number'] == sent.json()['number'])
    assert item['capture'] is True and item['state']['version'] == 'table-2026.12.21'


def test_numbers_keep_growing_after_old_reports_are_purged(hub):
    app, _ = hub
    host, hh, game, players = game_with_players(app)
    client, headers = players['alice']
    first = report(client, headers, capture=data_url('png', PNG)).json()['number']
    with Session(app.state.accounts.engine) as db:  # plus de trente jours : purgé au prochain signalement
        for row in db.exec(select(PlayerReport)).all():
            row.at = row.at - timedelta(days=31)
            db.add(row)
        db.commit()
    following = report(client, headers).json()['number']
    assert following == first + 1
    assert [item['number'] for item in items(host)] == [following]
    assert host.get(f'/api/v1/admin/health/reports/{first}/capture').status_code == 404
