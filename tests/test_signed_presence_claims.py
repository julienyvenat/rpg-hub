"""Hub-signed tokens with invalid presence claims are refused by HubIdentity.bearer (401)."""
from fastapi.testclient import TestClient
import pytest
from sqlmodel import Session

from rpg_hub.core.accounts import AccountError
from test_mcp import ORIGIN, PASSWORD, assert_error, call
from test_sessions import setup  # noqa: F401

BAD_USER = [
    {'purpose': 'other'},
    {'purpose': 'table_presence'},  # incomplete: no session_ref/browser_ref
    {'purpose': 'table_presence', 'session_ref': 'session/invalid', 'browser_ref': 'f'*64},
    {'purpose': 'table_presence', 'session_ref': 'session/00000000-0000-4000-8000-000000000000', 'browser_ref': 'bad'},
    {'browser_ref': 'f'*64},
]


@pytest.fixture
def forge(setup, monkeypatch):
    app, (gm, alice, outsider), campaign = setup
    app.state.issuer.rotate()
    # The issuer refuses to mint these claims; bypass its own validation to get a *signed* token.
    monkeypatch.setattr('rpg_hub.identity.issuer.validate_claims', lambda claims: None)

    def sign(subject, use, scopes, presence, campaigns=None):
        with Session(app.state.accounts.engine) as db:
            return app.state.issuer.sign(db, subject=subject, use=use, audience='rpg-hub', scopes=scopes,
                roles=['service'] if use == 'service' else ['user'], campaigns=campaigns or {},
                presence=presence)['access_token']
    return app, gm, alice, campaign, sign


@pytest.mark.parametrize('presence', BAD_USER)
def test_signed_user_token_with_invalid_presence_claims_is_401_everywhere(forge, presence):
    app, gm, alice, campaign, sign = forge
    token = sign(alice['sub'], 'user', ['hub:read'], presence)
    headers = {'Authorization': 'Bearer '+token}
    with pytest.raises(AccountError) as error:
        app.state.hub_identity.bearer(token)
    assert error.value.status == 401
    cid = campaign.id.split('/')[1]
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.get('/api/v1/campaigns/'+cid, headers=headers).status_code == 401
        assert client.put('/api/v1/sessions/00000000-0000-4000-8000-000000000000/presence', headers=headers,
                          json={'character_ref': None}).status_code == 401
        assert_error(call(client, 'get_campaign', {'ident': cid}, headers), 'unauthorized')
        # Sanity: the same signed token without the bad claims is accepted.
        good = {'Authorization': 'Bearer '+sign(alice['sub'], 'user', ['hub:read'], None)}
        assert client.get('/api/v1/campaigns/'+cid, headers=good).status_code == 200


def test_signed_service_token_with_presence_claims_is_401_on_identity_check(forge):
    app, gm, alice, campaign, sign = forge
    _, cookie = app.state.accounts.login('admin', PASSWORD, 'forge-test')
    app.state.issuer.register_service(gm['sub'], cookie, 'gm-agents', {'rpg-hub': ['hub:membership']}, {campaign.id: 'gm'})
    params = {'subject': alice['sub'], 'campaign_ref': campaign.id}
    campaigns = {campaign.id: 'gm'}
    with TestClient(app, base_url=ORIGIN) as client:
        good = {'Authorization': 'Bearer '+sign('service/gm-agents', 'service', ['hub:membership'], None, campaigns)}
        assert client.get('/api/v1/identity/check', params=params, headers=good).status_code == 200
        bad = {'Authorization': 'Bearer '+sign('service/gm-agents', 'service', ['hub:membership'],
               {'purpose': 'table_presence', 'session_ref': 'session/00000000-0000-4000-8000-000000000000', 'browser_ref': 'f'*64}, campaigns)}
        assert client.get('/api/v1/identity/check', params=params, headers=bad).status_code == 401
    with pytest.raises(AccountError) as error:
        app.state.hub_identity.bearer(bad['Authorization'].removeprefix('Bearer '))
    assert error.value.status == 401
