"""Page santé, lot 1 : /healthz enrichi, métriques sous jeton, journaux relevables (SA-5, SA-8 à SA-11)."""
import io
import json
import logging
import re
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import pytest

from rpg_hub.api.app import create_app
from rpg_hub.config import Settings
from rpg_hub.core import observability
from rpg_hub.core.observability import JsonFormatter

ORIGIN = 'https://hub.test'
TOKEN = 'jeton-sante-de-test-0123456789'
SENTINEL = 'SENTINEL-SANTE-0123456789'


@pytest.fixture
def make(tmp_path, monkeypatch):
    apps = []

    def build(token=TOKEN, version='3f2c1ab'):
        for name, value in (('RPG_SANTE_TOKEN', token), ('RPG_VERSION', version)):
            if value is None:
                monkeypatch.delenv(name, raising=False)
            else:
                monkeypatch.setenv(name, value)
        app = create_app(Settings(tmp_path, 'sqlite:///' + str(tmp_path / 'hub.sqlite'), origin=ORIGIN))
        apps.append(app)
        return TestClient(app, base_url=ORIGIN)
    yield build
    for app in apps:
        app.state.accounts.close()


@pytest.fixture
def captured(monkeypatch):
    # Comme en production : un gestionnaire JSON sur la racine (configure_logging) alimente l'anneau.
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    level = root.level
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    # Le client de test partage le processus : ses propres lignes httpx2 ne viennent pas du service.
    client_log = logging.getLogger('httpx2')
    monkeypatch.setattr(client_log, 'disabled', True)
    yield stream
    root.removeHandler(handler)
    root.setLevel(level)


def journaux(client, **params):
    response = client.get('/healthz/journaux', params=params, headers={'X-Sante-Token': TOKEN})
    assert response.status_code == 200, response.text
    assert response.headers['content-type'] == 'application/json'
    body = json.loads(response.text)
    assert all(isinstance(line['seq'], int) for line in body['lines'])
    return body


def test_health_body_shape_version_and_started_at(make):
    body = make().get('/healthz').json()
    assert set(body) == {'status', 'service', 'version', 'started_at', 'dependencies'}
    assert body['status'] == 'ok' and body['service'] == 'rpg-hub' and body['version'] == '3f2c1ab'
    assert re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z', body['started_at'])
    database = body['dependencies']['database']
    assert set(body['dependencies']) == {'database'} and database['status'] == 'ok'
    assert isinstance(database['latency_ms'], int) and database['latency_ms'] >= 0


@pytest.mark.parametrize('version', [None, ''])
def test_version_is_null_without_env(make, version):
    assert make(version=version).get('/healthz').json()['version'] is None


def test_database_down_degrades_without_error_text_and_is_cached(make, monkeypatch):
    client = make()
    engine = client.app.state.accounts.engine
    calls = []

    def broken():
        calls.append(1)
        raise RuntimeError('connexion refusée ' + SENTINEL)
    monkeypatch.setattr(engine, 'connect', broken)
    first = client.get('/healthz')
    second = client.get('/healthz')
    assert first.status_code == second.status_code == 200 and len(calls) == 1
    body = first.json()
    assert body['status'] == 'degraded' and body['dependencies']['database']['status'] == 'down'
    assert set(body['dependencies']['database']) == {'status', 'latency_ms'}
    assert SENTINEL not in first.text and 'RuntimeError' not in first.text and second.json() == body


def test_health_check_is_kept_ten_seconds(make, monkeypatch):
    client = make()
    clock = [1000.0]
    import rpg_hub.api.app as module
    monkeypatch.setattr(module.time, 'monotonic', lambda: clock[0])
    engine = client.app.state.accounts.engine
    connect, calls = engine.connect, []
    monkeypatch.setattr(engine, 'connect', lambda: calls.append(1) or connect())
    client.get('/healthz')
    clock[0] += 9.5
    client.get('/healthz')
    assert len(calls) == 1
    clock[0] += 1
    client.get('/healthz')
    assert len(calls) == 2


@pytest.mark.parametrize('server, sent', [(TOKEN, None), (TOKEN, 'mauvais-jeton'), ('', ''), ('', 'x'), (None, '')])
def test_no_metrics_nor_logs_without_the_right_token(make, server, sent):
    client = make(token=server)
    headers = {} if sent is None else {'X-Sante-Token': sent}
    assert 'metrics' not in client.get('/healthz', headers=headers).json()
    refused = client.get('/healthz/journaux', headers=headers)
    unknown = client.get('/healthz/inconnu', headers=headers)
    assert refused.status_code == 404 and refused.json()['error'] == unknown.json()['error']
    assert '/healthz/journaux' not in client.get('/api/openapi.json').json()['paths']


def test_metrics_with_the_token_list_only_running_sessions(make):
    """Lot 4 : parties en cours (identifiant et nom), citées dans les alertes urgentes ; ni clé, ni montant."""
    from datetime import datetime, timezone
    from sqlmodel import Session
    from rpg_hub.core.sessions import GameSession
    client = make()
    assert client.get('/healthz', headers={'X-Sante-Token': TOKEN}).json()['metrics'] == {'sessions': []}
    with client.app.state.accounts.engine.connect() as connection, Session(bind=connection) as db:
        connection.exec_driver_sql('PRAGMA foreign_keys=OFF')  # parties seules, sans campagne ni compte
        for state, names in (('running', {'fr': 'Le Phare des Brumes', 'en': 'The Misty Lighthouse'}),
                             ('running', {'fr': None, 'en': 'x' * 200}), ('open', {'fr': 'Pas encore'}),
                             ('closed', {'fr': 'Finie'})):
            db.add(GameSession(id=f'session/{state}-{len(names)}-{names.get("fr")}', campaign_id='campaign/1',
                               names=names, state=state, scheduled_at=datetime(2026, 12, 6, 20, tzinfo=timezone.utc)))
        # Dernière présence d'une partie (musique générée, MG-3) : la plus récente de ses participants.
        from rpg_hub.core.sessions import SessionParticipant
        for user, minute in (('user/a', 5), ('user/b', 42)):
            db.add(SessionParticipant(session_id='session/running-2-Le Phare des Brumes', user_id=user,
                                      last_seen=datetime(2026, 12, 6, 21, minute, tzinfo=timezone.utc)))
        db.commit()
        connection.commit()
    body = client.get('/healthz', headers={'X-Sante-Token': TOKEN}).json()
    assert sorted(body['metrics']['sessions'], key=lambda s: s['name']) == [
        {'session_id': 'session/running-2-Le Phare des Brumes', 'name': 'Le Phare des Brumes',
         'last_seen': '2026-12-06T21:42:00Z'},
        {'session_id': 'session/running-2-None', 'name': 'x' * 100, 'last_seen': None}]
    assert not re.search(r'cost|eur|price|key|text', json.dumps(body['metrics']))
    assert 'metrics' not in client.get('/healthz').json()


def test_logs_return_the_request_line_after_and_exclude_healthz(make, captured):
    client = make()
    start = journaux(client, limit=5000)  # tout l’anneau (5000 lignes), même rempli par les tests précédents
    instance = start['instance']
    assert UUID(instance) and start['lost'] >= 0
    rid = str(uuid4())
    client.get('/healthz', headers={'X-Request-ID': str(uuid4())})
    assert client.get('/api/v1/auth/me', headers={'X-Request-ID': rid}).status_code == 401
    page = journaux(client, after=start['next'])
    assert page['instance'] == instance and page['lost'] == 0
    request = [line for line in page['lines'] if line.get('request_id') == rid]
    assert len(request) == 1 and request[0]['event'] == 'http_request' and request[0]['status'] == 401
    seqs = [line['seq'] for line in page['lines']]
    assert seqs == sorted(seqs) and seqs[0] > start['next'] and page['next'] == seqs[-1]
    # Aucune ligne des accès à /healthz ni au relevé lui-même.
    assert all(line.get('request_id') != rid or line['status'] == 401 for line in page['lines'])
    assert len([line for line in page['lines'] if line['event'] == 'http_request']) == 1
    empty = journaux(client, after=page['next'])
    assert empty['lines'] == [] and empty['next'] == page['next']
    assert len(journaux(client, after=start['next'], limit=1)['lines']) == 1


def test_logs_are_filtered_before_the_ring(make, captured):
    client = make()
    start = journaux(client, limit=5000)['next']
    client.get('/api/v1/auth/me', headers={'Authorization': 'Bearer ' + SENTINEL, 'X-Request-ID': str(uuid4())})
    logging.getLogger('rpg.hub').info('x', extra={'event': 'http_request', 'via': 'Bearer ' + SENTINEL})
    page = journaux(client, after=start)
    assert page['lines'] and SENTINEL not in json.dumps(page)
    # La sortie standard des journaux reste inchangée : pas de numéro de ligne ajouté.
    assert all('seq' not in json.loads(row) for row in captured.getvalue().splitlines())


@pytest.mark.parametrize('params', [{'limit': 0}, {'limit': 5001}, {'limit': 'x'}, {'after': 'x'}, {'after': -1}])
def test_logs_invalid_parameters_are_422(make, params):
    response = make().get('/healthz/journaux', params=params, headers={'X-Sante-Token': TOKEN})
    assert response.status_code == 422 and response.json()['error']['code'] == 'validation_error'


def test_ring_counts_lost_lines_and_stays_bounded():
    ring = observability.LogRing(3)
    for index in range(5):
        ring.append('{"n": %d}' % index)
    page = json.loads(ring.read(0, 1000))
    assert [line['seq'] for line in page['lines']] == [3, 4, 5] and page['lost'] == 2 and page['next'] == 5
    assert json.loads(ring.read(1, 2)) == {'instance': ring.instance, 'next': 4, 'lost': 1, 'lines': [{'n': 2, 'seq': 3}, {'n': 3, 'seq': 4}]}
    assert json.loads(ring.read(5, 10)) == {'instance': ring.instance, 'next': 5, 'lost': 0, 'lines': []}
