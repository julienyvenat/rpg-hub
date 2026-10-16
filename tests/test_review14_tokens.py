"""Independent regression: ordinary service renewal must survive a game session."""
from datetime import timedelta
from fastapi.testclient import TestClient
from test_identity import setup, ORIGIN


def test_valid_multi_audience_renewals_do_not_consume_secret_failure_budget(setup, monkeypatch):
    app, user, cookie = setup
    audiences = {'rpg-hub': ['hub:read'], 'rpg-characters': ['characters:read'],
                 'rpg-codex': ['codex:read'], 'rpg-media': ['media:read'],
                 'rpg-gm-agents': ['gm-agents:run']}
    secret = app.state.issuer.register_service(user.id, cookie, 'table', audiences, {})
    from rpg_hub.core.accounts import now
    initial = now()
    statuses = []
    with TestClient(app, base_url=ORIGIN) as client:
        for batch in range(3):
            moment = initial + timedelta(minutes=batch * 4)
            monkeypatch.setattr('rpg_hub.core.accounts.now', lambda: moment)
            for audience, scopes in audiences.items():
                response = client.post('/api/v1/auth/service-token', json={
                    'service': 'table', 'secret': secret, 'audience': audience, 'scopes': scopes})
                statuses.append(response.status_code)
                if response.status_code == 200:
                    assert response.json()['expires_in'] <= 300
    assert statuses == [200] * 15
