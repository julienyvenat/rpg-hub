"""Fournisseurs d'IA en production, lot 5 (CDC FIP-21 à FIP-23, §13) et partie hub du lot 4 : tous les joueurs voient
quel fournisseur et quel modèle font tourner le MJ IA, avec la clé ou l'abonnement de qui, et à qui les échanges sont
envoyés ; personne d'autre que le membre qui paie ne voit un montant. gm-agents lit le nom du membre de chaque maillon
de la chaîne pour annoncer la relève (lot 4)."""
import json

from test_ai_costs import accept, services
from test_ai_providers import Recorder, hub, launch, master, seat  # noqa: F401

AMOUNTS = ('usd', 'cost', 'spent', 'limit', 'price', 'eur')


def no_amount(payload):
    text = json.dumps(payload).lower()
    return not any(word in text for word in AMOUNTS)


def test_players_see_provider_model_and_whose_key_without_any_amount(hub):
    app, secrets = hub
    record = Recorder(app)
    host, alice, bob = (record.client(n) for n in ('hote', 'alice', 'bob'))
    game = launch(host, mode='claude_api', model='claude-sonnet-5-5')
    ident = game['session_id'].removeprefix('session/')
    seat(app, alice, game)
    seat(app, bob, game)
    host.put(f'/api/v1/games/{ident}/ai', json={'mode': 'claude_api', 'model': 'claude-sonnet-5-5',
                                                'provider_id': alice.user['id'],
                                                'fallback': [{'user_id': bob.user['id'], 'mode': 'openrouter',
                                                              'model': 'anthropic/claude-haiku-5.5'}]})
    expected = {'mode': 'claude_api', 'model': 'claude-sonnet-5-5', 'model_name': 'Claude Sonnet 5.5',
                'member': 'alice', 'user_id': alice.user['id'], 'recipient': 'anthropic', 'accepted': False}
    # FIP-21 : à la place du joueur (salon du hub), avant même l'accord du membre désigné.
    for client in (alice, bob, host):
        view = client.get(f'/api/v1/games/{ident}/seat') if client is not host else None
        if view is not None:
            assert view.status_code == 200, view.text
            assert view.json()['ai_provider'] == expected
            assert no_amount(view.json()['ai_provider'])
    accept(alice)
    # Contexte de séance (lu par la table pour son salon et ses écrans) : même projection, accord compris.
    for client in (alice, bob, host):
        context = client.get(f'/api/v1/sessions/{ident}/context')
        assert context.status_code == 200, context.text
        assert context.json()['ai_provider'] == expected | {'accepted': True}
        assert no_amount(context.json()['ai_provider'])


def test_recipient_follows_the_way_the_ai_gm_runs(hub):
    app, _ = hub
    record = Recorder(app)
    host = record.client('hote')
    lent = launch(host, mode='claude_subscription', model=None)
    ident = lent['session_id'].removeprefix('session/')
    provider = host.get(f'/api/v1/sessions/{ident}/context').json()['ai_provider']
    assert provider == {'mode': 'claude_subscription', 'model': None, 'model_name': None, 'member': 'hote',
                        'user_id': host.user['id'], 'recipient': 'anthropic', 'accepted': False}
    routed = launch(host, mode='openrouter', model='anthropic/claude-haiku-5.5')
    ident = routed['session_id'].removeprefix('session/')
    provider = host.get(f'/api/v1/sessions/{ident}/context').json()['ai_provider']
    assert provider['recipient'] == 'openrouter' and provider['model_name'] == 'Claude Haiku 5.5 (OpenRouter)'


def test_human_gm_and_legacy_games_show_no_provider(hub):
    app, _ = hub
    record = Recorder(app)
    host = record.client('hote')
    from test_games import UNIVERSE
    base = {'universe_ref': UNIVERSE, 'edition_id': 'dnd5e-srd-5.2.1', 'expected_players': 2}
    for body in ({**base, 'gm_type': 'human'}, {**base, 'gm_type': 'ai'}):
        game = host.post('/api/v1/games', json=body).json()
        ident = game['session_id'].removeprefix('session/')
        assert host.get(f'/api/v1/sessions/{ident}/context').json()['ai_provider'] is None


def test_selection_names_each_member_of_the_chain_for_the_relief_announcement(hub):
    app, secrets = hub
    record = Recorder(app)
    host, alice = record.client('hote'), record.client('alice')
    gm = services(app, secrets)
    game = launch(host)
    ident = game['session_id'].removeprefix('session/')
    seat(app, alice, game)
    host.put(f'/api/v1/games/{ident}/ai', json={'mode': 'claude_api', 'model': 'claude-haiku-5-5',
                                                'provider_id': host.user['id'],
                                                'fallback': [{'user_id': alice.user['id'], 'mode': 'openrouter',
                                                              'model': 'anthropic/claude-haiku-5.5'}]})
    chain = gm('selection', session_id=game['session_id']).json()['chain']
    assert [(i['user_id'], i['username'], i['mode'], i['model_name']) for i in chain] == [
        (host.user['id'], 'hote', 'claude_api', 'Claude Haiku 5.5'),
        (alice.user['id'], 'alice', 'openrouter', 'Claude Haiku 5.5 (OpenRouter)')]
    assert no_amount(chain)


def test_a_player_who_refuses_can_leave_the_game(hub):
    """FIP-22 : prévenu de l'envoi des échanges au fournisseur, le joueur peut quitter la partie (bouton du salon)."""
    app, _ = hub
    record = Recorder(app)
    host, alice = record.client('hote'), record.client('alice')
    game = launch(host)
    ident = game['session_id'].removeprefix('session/')
    seat(app, alice, game)
    campaign = alice.get(f'/api/v1/games/{ident}/seat').json()['campaign_id']
    left = alice.delete(f"/api/v1/campaigns/{campaign.removeprefix('campaign/')}/members/"
                        f"{alice.user['id'].removeprefix('user/')}")
    assert left.status_code == 200, left.text
    assert alice.get(f'/api/v1/games/{ident}/seat').status_code in (403, 404)
