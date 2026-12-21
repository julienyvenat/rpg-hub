"""Rôle observateur, lot 0 (OB-3 à OB-7, OB-12) : invitation par l'hôte, opposition anonyme, retrait, liste, plafond.

Contrat : docs/observers.md. La table (lot 1) lit `GET /api/v1/sessions/{id}/observer` à chaque autorisation.
"""
import json

from fastapi.testclient import TestClient
import jwt
import pytest
from sqlmodel import Session

from rpg_hub.core.accounts import AccountError
from rpg_hub.core.observers import Observer, normalize
from rpg_hub.core.sessions import GameSession
from rpg_hub.identity.issuer import ServiceClient
from test_games import ORIGIN, PASSWORD, hub, launch, login, ready_game  # noqa: F401  (fixture hub)

TABLE = {'sub': 'service/table', 'token_use': 'service', 'scope': ['hub:read'], 'campaigns': {}}


def me(client):
    return client.get('/api/v1/auth/me').json()['user']['id']


def invite(client, headers, ident):
    response = client.post(f'/api/v1/games/{ident}/observers', headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def allow_table(app, campaign_id):
    with Session(app.state.accounts.engine) as db:
        db.add(ServiceClient(service='table', secret_hash='x', grants={'rpg-hub': ['hub:read']},
                             campaigns={campaign_id: 'gm'}))
        db.commit()


def clients(app, *names):
    result = []
    for name in names:
        client = TestClient(app, base_url=ORIGIN)
        result.append((client, login(client, name)))
    return result


def test_host_alone_invites_by_link_or_code_and_a_sixth_observer_is_refused(hub):
    app, _ = hub
    with TestClient(app, base_url=ORIGIN) as host:
        hh = login(host, 'hote')
        (player, ph), (watcher, wh) = clients(app, 'alice', 'bob')
        game, ident = ready_game(host, hh, player, ph)
        # OB-3 : l'hôte seul ; un joueur est refusé, un compte étranger ne voit pas la partie.
        assert player.post(f'/api/v1/games/{ident}/observers', headers=ph).status_code == 403
        assert watcher.post(f'/api/v1/games/{ident}/observers', headers=wh).status_code == 404
        first = invite(host, hh, ident)
        assert first['status'] == 'invited' and first['accepted'] is False and first['username'] is None
        code = first['code']
        assert len(code) == 14 and first['invite_url'] == ORIGIN + '/observe/' + code.replace('-', '')
        assert first['invite_url'] != game['join_url'] and code.replace('-', '') not in game['join_url']
        # Le code se tape en minuscules, avec espaces ; le lien porte le même code.
        accepted = watcher.post('/api/v1/observe', json={'code': code.lower().replace('-', ' ')}, headers=wh)
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()['status'] == 'invited' and accepted.json()['session_id'] == game['session_id']
        # Un observateur n'invite pas non plus.
        assert watcher.post(f'/api/v1/games/{ident}/observers', headers=wh).status_code == 403
        # Usage unique : un autre compte ne reprend pas ce code ; le même compte, si (idempotent).
        (late, lh), = clients(app, 'intrus')
        assert late.post('/api/v1/observe', json={'code': code}, headers=lh).status_code == 403
        assert watcher.post('/api/v1/observe', json={'code': code}, headers=wh).status_code == 200
        # OB-12 : 5 au plus, invitations en attente comprises.
        for _ in range(4):
            invite(host, hh, ident)
        refused = host.post(f'/api/v1/games/{ident}/observers', headers=hh)
        assert refused.status_code == 409 and refused.json()['error']['details'][0]['code'] == 'observer_limit'
        listing = host.get(f'/api/v1/games/{ident}/observers').json()
        assert listing['limit'] == 5 and len(listing['items']) == 5
        assert [i['username'] for i in listing['items']].count('bob') == 1
        assert sum(i['code'] is None for i in listing['items']) == 1  # code effacé une fois accepté
        # Retirer une invitation en attente libère une place ; son code ne vaut plus rien.
        pending = listing['items'][-1]
        assert host.delete(f"/api/v1/games/{ident}/observers/{pending['id'].split('/')[1]}", headers=hh).status_code == 200
        assert late.post('/api/v1/observe', json={'code': pending['code']}, headers=lh).status_code == 403
        invite(host, hh, ident)
        # Validation : code mal formé.
        assert late.post('/api/v1/observe', json={'code': 'x' * 12}, headers=lh).status_code == 403
        assert normalize('abcd-efgh-jkmo') == 'ABCDEFGHJKM0' and normalize('ABCDEFGHJKMU') is None


def test_a_member_cannot_observe_and_an_observer_taking_a_seat_leaves_the_observers(hub):
    app, _ = hub
    with TestClient(app, base_url=ORIGIN) as host:
        hh = login(host, 'hote')
        (player, ph), (watcher, wh) = clients(app, 'alice', 'bob')
        game, ident = ready_game(host, hh, player, ph)
        refused = player.post('/api/v1/observe', json={'code': invite(host, hh, ident)['code']}, headers=ph)
        assert refused.status_code == 409 and refused.json()['error']['details'][0]['code'] == 'already_member'
        assert watcher.post('/api/v1/observe', json={'code': invite(host, hh, ident)['code']}, headers=wh).status_code == 200
        again = watcher.post('/api/v1/observe', json={'code': invite(host, hh, ident)['code']}, headers=wh)
        assert again.status_code == 409 and again.json()['error']['details'][0]['code'] == 'already_observer'
        assert watcher.post('/api/v1/join', json={'token': game['join_url'].rsplit('/', 1)[1]}, headers=wh).status_code == 200
        assert [i['status'] for i in watcher.get('/api/v1/observing').json()['items']] == []
        assert 'bob' not in [i['username'] for i in host.get(f'/api/v1/games/{ident}/observers').json()['items']]
        # Même chose par une invitation de campagne.
        (other, oh), = clients(app, 'intrus')
        assert other.post('/api/v1/observe', json={'code': invite(host, hh, ident)['code']}, headers=oh).status_code == 200
        token = host.post('/api/v1/campaigns/' + game['campaign_id'].split('/')[1] + '/invitations', headers=hh).json()['token']
        assert other.post('/api/v1/campaign-invitations/accept', json={'token': token}, headers=oh).status_code == 200
        assert other.get('/api/v1/observing').json()['items'] == []
        assert 'intrus' not in [i['username'] for i in host.get(f'/api/v1/games/{ident}/observers').json()['items']]


def test_opposition_refuses_the_observer_without_ever_naming_who_opposed(hub, monkeypatch):
    """OB-4, OB-5 : les joueurs voient l'observateur dans leur salon ; l'un s'oppose ; aucune réponse (REST du salon, de
    l'observateur, de la table, MCP) ne contient l'opposant."""
    app, platform = hub
    with TestClient(app, base_url=ORIGIN) as host:
        hh = login(host, 'hote')
        (alice, ah), (bob, bh), (watcher, wh) = clients(app, 'alice', 'bob', 'intrus')
        game, ident = ready_game(host, hh, alice, ah)
        assert bob.post('/api/v1/join', json={'token': game['join_url'].rsplit('/', 1)[1]}, headers=bh).status_code == 200
        opponent = me(bob)
        observer = invite(host, hh, ident)
        # Les joueurs ne voient pas une invitation pas encore acceptée (ni son code).
        assert alice.get(f'/api/v1/games/{ident}/observers').json()['items'] == []
        assert watcher.post('/api/v1/observe', json={'code': observer['code']}, headers=wh).status_code == 200
        oid = observer['id'].split('/')[1]
        seen = alice.get(f'/api/v1/games/{ident}/observers').json()
        assert seen['items'] == [{'id': observer['id'], 'username': 'intrus', 'status': 'invited', 'can_oppose': True}]
        # Seul un joueur s'oppose : ni l'hôte, ni l'observateur, ni un étranger.
        assert host.post(f'/api/v1/games/{ident}/observers/{oid}/opposition', headers=hh).status_code == 403
        assert watcher.post(f'/api/v1/games/{ident}/observers/{oid}/opposition', headers=wh).status_code == 404
        # Les journaux de cette requête ne disent pas sur quelle partie le compte a agi.
        import rpg_hub.core.sessions as sessions_module
        bound = []
        monkeypatch.setattr(sessions_module, 'bind', lambda **fields: bound.append(fields))
        opposed = bob.post(f'/api/v1/games/{ident}/observers/{oid}/opposition', headers=bh)
        assert bound == []
        monkeypatch.undo()
        assert opposed.status_code == 200 and opposed.json()['items'][0]['status'] == 'refused'
        bodies_after = [opposed.text]
        # Une seconde opposition ne change rien et ne dit rien de plus.
        assert alice.post(f'/api/v1/games/{ident}/observers/{oid}/opposition', headers=ah).status_code == 200
        platform.running = True
        assert host.post(f'/api/v1/games/{ident}/start', headers=hh).status_code == 200
        allow_table(app, game['campaign_id'])
        bodies = [host.get(f'/api/v1/games/{ident}/observers').text, host.get('/api/v1/games/' + ident).text,
                  alice.get(f'/api/v1/games/{ident}/observers').text, alice.get(f'/api/v1/games/{ident}/seat').text,
                  bob.get(f'/api/v1/games/{ident}/observers').text, watcher.get('/api/v1/observing').text] + bodies_after
        assert json.loads(bodies[0])['items'][0]['status'] == 'refused'
        assert json.loads(bodies[-1])['items'][0]['status'] == 'refused'
        with pytest.raises(AccountError) as refused:
            app.state.observers.check(TABLE, game['session_id'], me(watcher))
        assert refused.value.status == 404
        from test_mcp import call, token
        app.state.issuer.rotate()
        mcp = call(host, 'get_session_context', {'ident': ident}, token(app, 'hote'))
        bodies.append(json.dumps(mcp))
        # Ni le nom ni l'identifiant de l'opposant dans les listes d'observateurs, pour qui que ce soit, ni nulle part
        # en base : rien n'est enregistré sur lui.
        for body in (bodies[0], bodies[2], bodies[4], bodies[5], bodies[6]):
            assert opponent not in body and 'bob' not in body
        for body in bodies:
            assert 'opposed_by' not in body and 'opponent' not in body
        with Session(app.state.accounts.engine) as db:
            row = db.get(Observer, observer['id'])
            assert opponent not in json.dumps(row.model_dump(), default=str) and row.closed_at is None  # ni l'heure
        # OB-5 : le refus vaut pour la campagne ; ni le retirer ni réinviter ne le contourne.
        kept = host.delete(f'/api/v1/games/{ident}/observers/{oid}', headers=hh)
        assert kept.status_code == 409 and kept.json()['error']['details'][0]['code'] == 'observer_refused'
        again = watcher.post('/api/v1/observe', json={'code': invite(host, hh, ident)['code']}, headers=wh)
        assert again.status_code == 403


def test_admission_at_start_removal_is_immediate_and_late_acceptance_waits_for_next_session(hub):
    app, platform = hub
    with TestClient(app, base_url=ORIGIN) as host:
        hh = login(host, 'hote')
        (player, ph), (watcher, wh), (late, lh) = clients(app, 'alice', 'bob', 'intrus')
        game, ident = ready_game(host, hh, player, ph)
        allow_table(app, game['campaign_id'])
        observer = invite(host, hh, ident)
        assert watcher.post('/api/v1/observe', json={'code': observer['code']}, headers=wh).status_code == 200
        bob = me(watcher)
        with pytest.raises(AccountError) as waiting:
            app.state.observers.check(TABLE, game['session_id'], bob)
        assert waiting.value.status == 404  # pas avant la séance
        platform.running = True
        assert host.post(f'/api/v1/games/{ident}/start', headers=hh).status_code == 200
        checked = app.state.observers.check(TABLE, game['session_id'], bob)
        # Recharger la page du lien après l'admission redonne le statut (même compte).
        assert watcher.post('/api/v1/observe', json={'code': observer['code']}, headers=wh).json()['status'] == 'admitted'
        [mine] = watcher.get('/api/v1/observing').json()['items']
        assert mine['status'] == 'admitted' and mine['table_url'] == 'https://table.test/sessions/' + ident
        assert checked['role'] == 'observer' and checked['subject'] == bob and checked['state'] == 'running'
        assert checked['admitted_at'] and checked['summary_access'] is False and 'character_ref' not in checked
        oid = observer['id'].split('/')[1]
        closed = player.post(f'/api/v1/games/{ident}/observers/{oid}/opposition', headers=ph)
        assert closed.status_code == 409 and closed.json()['error']['details'][0]['code'] == 'opposition_closed'
        # Accepté pendant la séance en cours : admis à la séance suivante seulement.
        later = invite(host, hh, ident)
        accepted = late.post('/api/v1/observe', json={'code': later['code']}, headers=lh)
        assert accepted.status_code == 200 and accepted.json()['status'] == 'invited' and accepted.json()['table_url'] is None
        with pytest.raises(AccountError):
            app.state.observers.check(TABLE, game['session_id'], me(late))
        # Seule la table, allouée à la campagne, lit ce contrôle.
        for actor in ({**TABLE, 'sub': 'service/gm-agents'}, {'sub': bob, 'token_use': 'user', 'scope': ['hub:read']}):
            with pytest.raises(AccountError) as forbidden:
                app.state.observers.check(actor, game['session_id'], bob)
            assert forbidden.value.status == 403
        assert player.get(f'/api/v1/sessions/{ident}/observer', params={'subject': bob}).status_code == 403
        # OB-6 : retrait → la table le refuse dès la lecture suivante ; un joueur ne retire pas.
        assert player.delete(f'/api/v1/games/{ident}/observers/{oid}', headers=ph).status_code == 403
        assert host.delete(f'/api/v1/games/{ident}/observers/{oid}', headers=hh).status_code == 200
        with pytest.raises(AccountError) as removed:
            app.state.observers.check(TABLE, game['session_id'], bob)
        assert removed.value.status == 404
        assert host.delete(f'/api/v1/games/{ident}/observers/{oid}', headers=hh).status_code == 404
        # Séance suivante de la campagne : l'observateur accepté en cours de séance est admis.
        with Session(app.state.accounts.engine) as db:
            row = db.get(GameSession, game['session_id']); row.state = 'closed'; db.add(row); db.commit()
        hub_gm = {'sub': me(host), 'token_use': 'user', 'scope': ['hub:read', 'hub:state', 'hub:write'], 'campaigns': {}}
        from datetime import timedelta
        from rpg_hub.core.accounts import now
        nxt = app.state.sessions.plan(hub_gm, game['campaign_id'], {'fr': 'Suite'}, now() + timedelta(days=1))
        nxt = app.state.sessions.update(hub_gm, nxt.id, nxt.version, state='open')
        app.state.sessions.update(hub_gm, nxt.id, nxt.version, state='running')
        assert app.state.observers.check(TABLE, nxt.id, me(late))['role'] == 'observer'


def test_an_observer_is_never_a_player_and_reads_no_member_data(hub):
    """Ni siège, ni présence, ni contexte, ni journal, ni mémoire, ni membres, ni limites ; aucun rôle dans les jetons
    (les fiches de rpg-characters se lisent par le rôle du jeton)."""
    app, platform = hub
    with TestClient(app, base_url=ORIGIN) as host:
        hh = login(host, 'hote')
        (player, ph), (watcher, wh) = clients(app, 'alice', 'bob')
        game, ident = ready_game(host, hh, player, ph)
        assert watcher.post('/api/v1/observe', json={'code': invite(host, hh, ident)['code']}, headers=wh).status_code == 200
        platform.running = True
        assert host.post(f'/api/v1/games/{ident}/start', headers=hh).status_code == 200
        campaign = game['campaign_id'].split('/')[1]
        lobby = host.get('/api/v1/games/' + ident).json()
        assert [p['username'] for p in lobby['players']] == ['alice']
        assert lobby['progress']['accounts']['done'] == 1
        for path in (f'/api/v1/games/{ident}', f'/api/v1/games/{ident}/seat', f'/api/v1/sessions/{ident}/context',
                     f'/api/v1/sessions/{ident}/journal', f'/api/v1/campaigns/{campaign}',
                     f'/api/v1/campaigns/{campaign}/members', f'/api/v1/campaigns/{campaign}/memory',
                     f'/api/v1/campaigns/{campaign}/memory/overview', f'/api/v1/campaigns/{campaign}/limits/table'):
            assert watcher.get(path).status_code in (403, 404), path
        assert watcher.put(f'/api/v1/sessions/{ident}/presence', json={}, headers=wh).status_code == 404
        assert watcher.put(f'/api/v1/games/{ident}/seat', json={'pregen': 'guerriere-naine'}, headers=wh).status_code == 404
        assert watcher.get('/api/v1/games/current').json()['items'] == []
        app.state.issuer.rotate()
        _, cookie = app.state.accounts.login('bob', PASSWORD, 'observer-test')
        for audience in ('rpg-hub', 'rpg-table', 'rpg-characters', 'rpg-codex'):
            claims = jwt.decode(app.state.issuer.user_token(cookie, audience)['access_token'],
                                options={'verify_signature': False})
            assert claims['campaigns'] == {} and 'observer' not in json.dumps(claims), audience
        assert app.state.sessions.attendance({'sub': me(host), 'token_use': 'user', 'scope': ['hub:read']},
                                             game['session_id'])['character_refs'] == [lobby['players'][0]['character_ref']]


def test_the_table_reads_the_check_over_http_with_its_machine_token(hub):
    app, platform = hub
    with TestClient(app, base_url=ORIGIN) as host:
        hh = login(host, 'hote')
        (player, ph), (watcher, wh) = clients(app, 'alice', 'bob')
        game, ident = ready_game(host, hh, player, ph)
        assert watcher.post('/api/v1/observe', json={'code': invite(host, hh, ident)['code']}, headers=wh).status_code == 200
        platform.running = True
        assert host.post(f'/api/v1/games/{ident}/start', headers=hh).status_code == 200
        app.state.issuer.rotate()
        _, cookie = app.state.accounts.login('hote', PASSWORD, 'table-test')
        secret = app.state.issuer.register_service(me(host), cookie, 'table', {'rpg-hub': ['hub:read']},
                                                   {game['campaign_id']: 'gm'})
        table = {'Authorization': 'Bearer ' + app.state.issuer.service_token('table', secret, 'rpg-hub', ['hub:read'])['access_token']}
        bob = me(watcher)
        checked = player.get(f'/api/v1/sessions/{ident}/observer', params={'subject': bob}, headers=table)
        assert checked.status_code == 200 and checked.json()['role'] == 'observer' and checked.json()['subject'] == bob
        assert player.get(f'/api/v1/sessions/{ident}/observer', params={'subject': 'bob'}, headers=table).status_code == 422
        assert player.get(f'/api/v1/sessions/{ident}/observer', params={'subject': me(player)}, headers=table).status_code == 404
        assert watcher.get(f'/api/v1/sessions/{ident}/observer', params={'subject': bob}).status_code == 403
