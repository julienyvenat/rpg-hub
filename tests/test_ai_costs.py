"""Fournisseurs d'IA en production, lot 2 (CDC FIP-15, FIP-16, FIP-23, §13) et partie hub du lot 3 : plafonds personnels
par séance et par mois vérifiés avant chaque appel du MJ IA, consommation rapprochée après l'appel, alerte à 80 % pour le
seul membre qui paie ; l'hôte et les joueurs ne voient aucun montant ; gm-agents lit la sélection de la partie."""
import json
import logging

from sqlmodel import Session, select

from rpg_hub.core.providers import ProviderUse, month_start

from test_ai_providers import (CLAUDE_KEY, OPENROUTER_KEY, Recorder, hub, launch, master, seat,  # noqa: F401
                               service)


def accept(client):
    """Le membre enregistre sa clé si besoin puis accepte sa demande pour toute la campagne."""
    for item in client.get('/api/v1/me/ai-requests').json()['items']:
        if item['status'] == 'requested' and not item['closed']:
            for mode in item['missing']:
                client.put('/api/v1/me/ai-providers/' + mode, json={'api_key': CLAUDE_KEY if mode == 'claude_api'
                                                                    else OPENROUTER_KEY})
            answer = client.post('/api/v1/me/ai-requests/' + item['id'].removeprefix('provider-consent/'),
                                 json={'decision': 'accept', 'scope': 'campaign'})
            assert answer.status_code == 200, answer.text


def services(app, secrets, name='gm-agents'):
    from fastapi.testclient import TestClient
    from test_games import ORIGIN
    token = app.state.issuer.service_token(name, secrets[name], 'rpg-hub', ['hub:membership'])['access_token']
    client = TestClient(app, base_url=ORIGIN)

    def post(path, **body):
        return client.post('/api/v1/ai-providers/' + path, json=body, headers={'Authorization': 'Bearer ' + token})
    return post


def usage(cost, **tokens):
    return {'input_tokens': 1000, 'output_tokens': 200, 'cache_read_tokens': 0, 'cache_write_tokens': 0,
            'cost_usd': cost, **tokens}


def test_defaults_and_member_limits_are_private(hub):
    app, _ = hub
    record = Recorder(app)
    host, alice = record.client('hote'), record.client('alice')
    mine = host.get('/api/v1/me/ai-usage').json()
    # FIP-15 : 5 $ par séance, 20 $ par mois par défaut.
    assert mine['limits'] == {'session_usd': 5.0, 'month_usd': 20.0, 'default': True} and mine['currency'] == 'USD'
    assert mine['games'] == [] and mine['alerts'] == [] and mine['month']['spent_usd'] == 0
    changed = host.put('/api/v1/me/ai-limits', json={'session_usd': 2.5, 'month_usd': 12})
    assert changed.status_code == 200, changed.text
    assert changed.json()['limits'] == {'session_usd': 2.5, 'month_usd': 12.0, 'default': False}
    assert alice.get('/api/v1/me/ai-usage').json()['limits']['default'] is True  # chacun ses plafonds
    for bad in ({'session_usd': 0, 'month_usd': 10}, {'session_usd': -1, 'month_usd': 10},
                {'session_usd': 1, 'month_usd': 100001}, {'session_usd': 1}):
        assert host.put('/api/v1/me/ai-limits', json=bad).status_code == 422, bad
    # Navigateur connecté seulement : ni jeton bearer ni service ne lit les coûts d'un membre.
    assert host.get('/api/v1/me/ai-usage', headers={'Authorization': 'Bearer x'}).status_code == 403
    assert services(*hub)('usage', reservation='provider-use/00000000-0000-0000-0000-000000000000',
                          **usage(0.1)).status_code == 404


def test_caps_checked_before_each_call_and_alert_for_the_payer_only(hub, caplog):
    app, secrets = hub
    caplog.set_level(logging.DEBUG)
    record = Recorder(app)
    host, alice, bob = (record.client(n) for n in ('hote', 'alice', 'bob'))
    gm, media = services(app, secrets), services(app, secrets, 'media')
    game = launch(host)
    ident, session = game['session_id'].removeprefix('session/'), game['session_id']
    seat(app, alice, game)
    seat(app, bob, game)
    # Alice fournit sa clé OpenRouter (désignée par l'hôte), l'hôte joue.
    host.put(f'/api/v1/games/{ident}/ai', json={'mode': 'openrouter', 'model': 'anthropic/claude-haiku-5.5',
                                                'provider_id': alice.user['id']})
    alice_id = alice.user['id']
    selection = gm('selection', session_id=session).json()
    assert selection['configured'] is True and selection['mode'] == 'openrouter'
    assert selection['chain'] == [{'user_id': alice_id, 'mode': 'openrouter', 'model': 'anthropic/claude-haiku-5.5',
                                   'username': 'alice', 'model_name': 'Claude Haiku 5.5 (OpenRouter)', 'usable': False}]
    assert media('selection', session_id=session).status_code == 403  # gm-agents seulement
    accept(alice)
    assert gm('selection', session_id=session).json()['chain'][0]['usable'] is True
    alice.put('/api/v1/me/ai-limits', json={'session_usd': 1.0, 'month_usd': 10})

    def reserve(estimate, **extra):
        return gm('credential', user_id=alice_id, kind='openrouter', purpose='game', session_id=session,
                  model='anthropic/claude-haiku-5.5', estimate_usd=estimate, **extra)
    # Estimation obligatoire pour une partie : pas d'appel sans vérification des plafonds.
    assert gm('credential', user_id=alice_id, kind='openrouter', purpose='game', session_id=session).status_code == 422
    first = reserve(0.5)
    assert first.status_code == 200, first.text
    assert first.json()['reservation'].startswith('provider-use/') and first.json()['ciphertext']
    # Plafond de séance : 0,5 réservé + 0,6 > 1,0 ; refusé avant l'appel, rien n'est réservé.
    refused = reserve(0.6)
    assert refused.status_code == 409 and refused.json()['error']['details'][0]['code'] == 'provider_session_cap'
    # Bloquée par son plafond, Alice le sait aussitôt (« plafond atteint », 100), même sans avoir franchi les 80 %.
    assert [(a['scope'], a['threshold'], a['spent_usd']) for a in alice.get('/api/v1/me/ai-usage').json()['alerts']] == [
        ('session', 100, 0.5)]
    # Rapprochement : le coût réel remplace l'estimation.
    settled = gm('usage', reservation=first.json()['reservation'], **usage(0.3))
    assert settled.status_code == 200, settled.text
    assert gm('usage', reservation=first.json()['reservation'], **usage(0.3)).status_code == 409  # une seule fois
    assert media('usage', reservation=first.json()['reservation'], **usage(0.3)).status_code == 403
    second = reserve(0.6)
    assert second.status_code == 200
    gm('usage', reservation=second.json()['reservation'], **usage(0.55, output_tokens=900))
    # 0,85 $ sur 1 $ : l'alerte de la séance (une seule par plafond et par séance) est pour Alice seule (FIP-16).
    mine = alice.get('/api/v1/me/ai-usage').json()
    assert [(a['scope'], a['threshold'], a['seen']) for a in mine['alerts']] == [('session', 80, False),
                                                                                  ('session', 100, False)]
    assert mine['unseen'] == 2 and alice.get('/api/v1/me/ai-requests').json()['alerts'] == 2
    (played,) = mine['games']
    assert played['campaign_id'] == game['campaign_id'] and round(played['spent_usd'], 4) == 0.85
    (sitting,) = played['sessions']
    assert (sitting['session_id'], sitting['calls'], sitting['input_tokens'], sitting['output_tokens']) == (
        session, 2, 2000, 1100)
    assert round(sitting['percent']) == 85 and mine['month']['spent_usd'] == played['spent_usd']
    assert reserve(0.2).json()['error']['details'][0]['code'] == 'provider_session_cap'
    seen = alice.post('/api/v1/me/ai-alerts/seen')
    assert seen.status_code == 200 and seen.json()['unseen'] == 0
    assert alice.get('/api/v1/me/ai-requests').json()['alerts'] == 0
    # L'hôte et les joueurs ne voient aucun montant (FIP-23), ni dans leurs pages ni dans le salon.
    for other in (host, bob):
        theirs = other.get('/api/v1/me/ai-usage').json()
        assert theirs['games'] == [] and theirs['alerts'] == [] and other.get('/api/v1/me/ai-requests').json()['alerts'] == 0
        lobby = other.get('/api/v1/games/' + ident).text
        assert '0.85' not in lobby and 'spent' not in lobby and 'cost' not in lobby
    # Retrait : plus aucune réservation, la clé ne sert plus.
    consent = alice.get('/api/v1/me/ai-requests').json()['items'][0]['id'].removeprefix('provider-consent/')
    alice.post('/api/v1/me/ai-requests/' + consent, json={'decision': 'withdraw'})
    assert reserve(0.01).status_code == 403
    assert gm('selection', session_id=session).json()['chain'][0]['usable'] is False
    with Session(app.state.accounts.engine) as db:
        assert len(db.exec(select(ProviderUse)).all()) == 2
    record.assert_no_secret(caplog)
    assert 'SECRET' not in json.dumps(selection)


def test_month_cap_applies_to_every_game_using_the_key(hub):
    app, secrets = hub
    record = Recorder(app)
    host = record.client('hote')
    gm = services(app, secrets)
    games = [launch(host), launch(host)]
    accept(host)
    host.put('/api/v1/me/ai-limits', json={'session_usd': 5, 'month_usd': 1})

    def reserve(game, estimate):
        return gm('credential', user_id=host.user['id'], kind='claude_api', purpose='game',
                  session_id=game['session_id'], model='claude-haiku-5-5', estimate_usd=estimate)
    first = reserve(games[0], 0.7)
    assert first.status_code == 200
    gm('usage', reservation=first.json()['reservation'], **usage(0.82))
    # Un appel non rapproché reste compté à son estimation (prudent) ; le plafond du mois vaut pour toutes les parties.
    assert reserve(games[1], 0.1).status_code == 200
    refused = reserve(games[1], 0.1)
    assert refused.status_code == 409 and refused.json()['error']['details'][0]['code'] == 'provider_month_cap'
    alerts = host.get('/api/v1/me/ai-usage').json()['alerts']
    assert [(a['scope'], a['threshold']) for a in alerts] == [('month', 100), ('month', 80)]
    assert len(host.get('/api/v1/me/ai-usage').json()['games']) == 2


def test_selection_of_a_game_without_ai_choice_and_subscription(hub):
    app, secrets = hub
    record = Recorder(app)
    host = record.client('hote')
    gm = services(app, secrets)
    body = {'universe_ref': 'codex:universe/brume', 'edition_id': 'dnd5e-srd-5.2.1', 'gm_type': 'ai',
            'expected_players': 2}
    from test_games import UNIVERSE
    legacy = host.post('/api/v1/games', json={**body, 'universe_ref': UNIVERSE}).json()
    assert gm('selection', session_id=legacy['session_id']).json() == {
        'session_id': legacy['session_id'], 'campaign_id': legacy['campaign_id'], 'configured': False}
    lent = launch(host, mode='claude_subscription', model=None)
    host.put('/api/v1/me/ai-providers/claude_subscription', json={})
    accept(host)
    selection = gm('selection', session_id=lent['session_id']).json()
    assert selection['mode'] == 'claude_subscription' and selection['chain'][0]['usable'] is True
    assert gm('selection', session_id='session/00000000-0000-0000-0000-000000000000').status_code == 404


def test_concurrent_reservations_never_overrun_a_cap_and_months_are_counted_apart(hub):
    from concurrent.futures import ThreadPoolExecutor
    from datetime import timedelta
    from rpg_hub.core.accounts import now
    app, secrets = hub
    record = Recorder(app)
    host = record.client('hote')
    gm = services(app, secrets)
    game = launch(host)
    accept(host)
    host.put('/api/v1/me/ai-limits', json={'session_usd': 1.0, 'month_usd': 2.0})

    def reserve(_):
        return gm('credential', user_id=host.user['id'], kind='claude_api', purpose='game',
                  session_id=game['session_id'], model='claude-haiku-5-5', estimate_usd=0.3).status_code
    with ThreadPoolExecutor(8) as pool:
        codes = sorted(pool.map(reserve, range(8)))
    assert codes == [200] * 3 + [409] * 5  # 3 × 0,3 sous 1 $, jamais un de plus, même en même temps
    # Dépense du mois précédent : hors du plafond du mois en cours.
    with Session(app.state.accounts.engine) as db:
        for use in db.exec(select(ProviderUse)).all():
            use.created_at = month_start(now()) - timedelta(days=3)
            db.add(use)
        db.commit()
    host.put('/api/v1/me/ai-limits', json={'session_usd': 10, 'month_usd': 1.0})
    usage_now = host.get('/api/v1/me/ai-usage').json()
    assert usage_now['month']['spent_usd'] == 0
    assert reserve(0) == 200 and reserve(0) == 200 and reserve(0) == 200 and reserve(0) == 409


def test_transcription_fallback_reserves_under_the_speaking_players_caps(hub, caplog):
    """Saisie vocale, lot 3 (SV-5, FIP-24) : la transcription de secours d'un joueur part avec sa propre clé OpenRouter,
    s'il l'a choisie pour ses médias, sous ses plafonds par séance et par mois ; rpg-media seul la réserve et la rapproche."""
    app, secrets = hub
    caplog.set_level(logging.DEBUG)
    record = Recorder(app)
    host, alice, intrus = (record.client(n) for n in ('hote', 'alice', 'intrus'))
    gm, media = services(app, secrets), services(app, secrets, 'media')
    game = launch(host)
    seat(app, alice, game)
    alice_id, campaign = alice.user['id'], game['campaign_id']

    def reserve(user_id=alice_id, estimate=0.01, **extra):
        return media('credential', **{'user_id': user_id, 'kind': 'openrouter', 'purpose': 'transcription',
                                      'campaign_id': campaign, 'model': 'openai/whisper-large-v3-turbo',
                                      'estimate_usd': estimate, **extra})

    def code(response):
        return response.json()['error']['details'][0]['code']

    assert reserve().status_code == 404  # pas de clé : repli navigateur
    alice.put('/api/v1/me/ai-providers/openrouter', json={'api_key': OPENROUTER_KEY})
    assert reserve().status_code == 403  # clé pas choisie pour ses médias (FIP-24)
    alice.put('/api/v1/me/ai-providers/openrouter', json={'media': True})
    # Estimation et campagne obligatoires ; gm-agents ne réserve pas de transcription.
    assert media('credential', user_id=alice_id, kind='openrouter', purpose='transcription',
                 campaign_id=campaign).status_code == 422
    assert media('credential', user_id=alice_id, kind='openrouter', purpose='transcription',
                 estimate_usd=0.01).status_code == 422
    assert gm('credential', user_id=alice_id, kind='openrouter', purpose='transcription', campaign_id=campaign,
              estimate_usd=0.01).status_code == 403
    # gm-agents n'apprend pas qui a une clé : 403 avant le 404, pour les médias comme pour la transcription.
    for purpose in ('media', 'transcription'):
        assert gm('credential', user_id=host.user['id'], kind='openrouter', purpose=purpose, campaign_id=campaign,
                  estimate_usd=0.01).status_code == 403
    assert reserve(kind='claude_api').status_code in (403, 404)
    intrus.put('/api/v1/me/ai-providers/openrouter', json={'api_key': OPENROUTER_KEY, 'media': True})
    assert reserve(intrus.user['id']).status_code == 403  # pas membre de la campagne
    alice.put('/api/v1/me/ai-limits', json={'session_usd': 0.05, 'month_usd': 10})
    first = reserve(estimate=0.03)
    assert first.status_code == 200, first.text
    assert first.json()['reservation'].startswith('provider-use/') and first.json()['ciphertext']
    refused = reserve(estimate=0.03)
    assert refused.status_code == 409 and code(refused) == 'provider_session_cap'
    # Rapprochement par rpg-media seul, au coût renvoyé par OpenRouter ; gm-agents ne touche pas à cet appel.
    assert gm('usage', reservation=first.json()['reservation'], **usage(0.001)).status_code == 403
    settled = media('usage', reservation=first.json()['reservation'], **usage(0.001, input_tokens=0, output_tokens=0))
    assert settled.status_code == 200, settled.text
    assert reserve(estimate=0.03).status_code == 200
    mine = alice.get('/api/v1/me/ai-usage').json()
    (played,) = mine['games']
    (sitting,) = played['sessions']
    assert (sitting['session_id'], sitting['calls']) == (game['session_id'], 2)
    assert round(sitting['spent_usd'], 4) == 0.031
    # Séance en cours : c'est elle qui porte la consommation, même si une autre est ouverte.
    with Session(app.state.accounts.engine) as db:
        from rpg_hub.core.sessions import GameSession
        uses = db.exec(select(ProviderUse).where(ProviderUse.kind == 'transcription')).all()
        assert {use.session_id for use in uses} == {game['session_id']}
    # Alice quitte la campagne : plus de secours payant sur sa clé.
    from rpg_hub.core.campaigns import Membership
    with Session(app.state.accounts.engine) as db:
        member = db.get(Membership, (campaign, alice_id))
        member.active = False
        db.add(member)
        db.commit()
    assert reserve().status_code == 403
    with Session(app.state.accounts.engine) as db:
        member = db.get(Membership, (campaign, alice_id))
        member.active = True
        db.add(member)
        db.commit()
    # La séance close, plus de secours payant.
    with Session(app.state.accounts.engine) as db:
        from rpg_hub.core.sessions import GameSession
        row = db.get(GameSession, game['session_id'])
        row.state = 'closed'
        db.add(row)
        db.commit()
    assert reserve().status_code == 403
    record.assert_no_secret(caplog)
