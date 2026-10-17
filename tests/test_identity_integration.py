"""Workspace integration: real hub issuer, SSO clients and consumer policies."""
import asyncio
from contextlib import ExitStack
from dataclasses import replace
import hashlib
from html.parser import HTMLParser
from pathlib import Path
import sys
from time import time
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

ROOT = Path(__file__).resolve().parents[2]
for project in ('rpg-characters', 'rpg-codex', 'rpg-media'):
    sys.path.insert(0, str(ROOT/project))
pytest.importorskip('rpg_characters')
pytest.importorskip('rpg_codex')
pytest.importorskip('rpg_media')
pytest.importorskip('mcp')
from rpg_characters.api.app import create_app as character_app
from rpg_characters.config import Settings as CharacterSettings
from rpg_characters.core.sso import SSOSettings as CharacterSSO
from rpg_codex.api.app import create_app as codex_app
from rpg_codex.config import Settings as CodexSettings
from rpg_codex.core.sso import SSOSettings as CodexSSO
from rpg_media.core.auth import IdentityVerifier as MediaIdentity
from rpg_media.config import Settings as MediaSettings
from rpg_media.core.membership import HubMembership
from rpg_media.core.jobs import JobError
from rpg_hub.api.app import create_app
from rpg_hub.config import Settings
from rpg_hub.core.accounts import AccountError
from rpg_hub.identity.issuer import SigningKey

ORIGIN = 'https://hub.test'
PASSWORD = 'A-private-long-password'
pytestmark = pytest.mark.integration


class Inputs(HTMLParser):
    def __init__(self, html):
        super().__init__(); self.values = {}; self.feed(html)
    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == 'input' and 'name' in values:
            self.values[values['name']] = values.get('value', '')


@pytest.fixture
def connected(tmp_path, monkeypatch):
    hub = create_app(Settings(tmp_path/'hub', 'sqlite:///'+str(tmp_path/'hub.sqlite'), origin=ORIGIN))
    admin = hub.state.accounts.bootstrap('admin', PASSWORD)
    alice = hub.state.accounts.register('alice', PASSWORD, hub.state.accounts.invite(admin.id))
    actors = [{'sub': u.id, 'token_use': 'user', 'scope': ['hub:read', 'hub:write'], 'campaigns': {}} for u in (admin, alice)]
    campaign = hub.state.campaigns.create(actors[0], {'en': 'Integration'}, 'codex:universe/demo', 'dnd5e-srd-5.2.1', 'human')
    hub.state.campaigns.accept(actors[1], hub.state.campaigns.invite(actors[0], campaign.id))
    hub.state.issuer.rotate()
    with ExitStack() as stack:
        hub_client = stack.enter_context(TestClient(hub, base_url=ORIGIN))
        login = hub_client.post('/api/v1/auth/login', headers={'Origin': ORIGIN}, json={'username': 'alice', 'password': PASSWORD})
        assert login.status_code == 200
        _, admin_cookie = hub.state.accounts.login('admin', PASSWORD, 'integration')
        calls = []
        def upstream(request):
            assert request.url.host == 'hub.test'
            assert request.url.path in ('/.well-known/jwks.json', '/oauth/token')
            calls.append(request)
            result = hub_client.request(request.method, str(request.url), content=request.content,
                                        headers=dict(request.headers), follow_redirects=False)
            return httpx.Response(result.status_code, content=result.content, headers=result.headers)
        transport = httpx.MockTransport(upstream)
        original = httpx.Client
        def client(**kwargs):
            if kwargs.get('transport') is None:
                kwargs['transport'] = transport
            return original(**kwargs)
        monkeypatch.setattr(httpx, 'Client', client)
        applications = {}
        for service, factory, config, sso in (
            ('characters', character_app, CharacterSettings, CharacterSSO), ('codex', codex_app, CodexSettings, CodexSSO)):
            local = config(data_dir=tmp_path/service, issuer=ORIGIN, jwks_url=ORIGIN+'/.well-known/jwks.json')
            ui = sso(service, tmp_path/service, ui_origin='https://'+service+'.test', hub_origin=ORIGIN)
            app = factory(local, identity_transport=transport, sso_settings=ui, sso_transport=transport)
            applications[service] = stack.enter_context(TestClient(app, base_url=ui.ui_origin))
            hub.state.issuer.register_ui(admin.id, admin_cookie, service, ui.callback)
        yield hub, hub_client, applications, actors, campaign, admin_cookie, calls


def login_service(hub, client):
    home = client.get('/')
    csrf = Inputs(home.text).values['csrf_token']
    started = client.post('/auth/start', data={'csrf_token': csrf}, headers={'Origin': str(client.base_url).rstrip('/')}, follow_redirects=False)
    assert started.status_code == 303
    authorize = hub.get(started.headers['Location'])
    assert authorize.status_code == 200
    values = Inputs(authorize.text).values
    confirm = hub.post('/oauth/authorize/confirm', data=values, headers={'Origin': ORIGIN}, follow_redirects=False)
    assert confirm.status_code == 303
    callback = client.get(confirm.headers['Location'], follow_redirects=False)
    assert callback.status_code == 303
    return started, confirm, callback


@pytest.mark.parametrize('service', ['characters', 'codex'])
def test_real_sso_client_cookie_state_pkce_replay_and_logout(connected, service):
    hub, browser, apps, actors, campaign, admin_cookie, calls = connected
    client = apps[service]
    home = client.get('/')
    csrf = Inputs(home.text).values['csrf_token']
    assert client.post('/auth/start', data={'csrf_token': csrf}).status_code == 403
    assert client.post('/auth/start', data={'csrf_token': 'wrong'}, headers={'Origin': str(client.base_url).rstrip('/')}).status_code == 403
    started, confirm, callback = login_service(browser, client)
    header = callback.headers['Set-Cookie']
    assert '__Host-rpg-session=' in header and 'HttpOnly' in header and 'Secure' in header and 'SameSite=lax' in header
    assert 'Domain=' not in header
    assert len(client.cookies.get('__Host-rpg-session')) == 43
    assert client.get(confirm.headers['Location']).status_code == 403
    me = client.get('/auth/me').json()
    assert me['subject'] == actors[1]['sub'] and me['campaigns'] == {campaign.id: 'player'}
    assert 'access_token' not in me and 'eyJ' not in client.get('/').text
    exchanges = [r for r in calls if r.url.path == '/oauth/token']
    assert len(exchanges) == 1 and 'Origin' not in exchanges[0].headers
    assert client.post('/auth/logout', headers={'Origin': str(client.base_url).rstrip('/')}, data={'csrf_token': 'wrong'}).status_code == 403
    old = client.cookies.get('__Host-rpg-session')
    assert client.post('/auth/logout', headers={'Origin': str(client.base_url).rstrip('/')}, data={'csrf_token': me['csrf_token']}, follow_redirects=False).status_code == 303
    assert client.get('/auth/me', headers={'Cookie': '__Host-rpg-session='+old}).status_code == 401


@pytest.mark.parametrize('service', ['characters', 'codex'])
def test_callback_wrong_state_browser_expiry_and_uri(connected, service):
    hub, browser, apps, actors, campaign, admin_cookie, calls = connected
    client = apps[service]
    ui_origin = str(client.base_url).rstrip('/')
    home = client.get('/')
    started = client.post('/auth/start', data=Inputs(home.text).values, headers={'Origin': ui_origin}, follow_redirects=False)
    consent = browser.get(started.headers['Location'])
    confirm = browser.post('/oauth/authorize/confirm', data=Inputs(consent.text).values, headers={'Origin': ORIGIN}, follow_redirects=False)
    parsed = urlsplit(confirm.headers['Location']); query = parse_qs(parsed.query)
    assert client.get('/auth/callback', params={'state': 'x'*43, 'code': query['code'][0]}).status_code == 403
    foreign = TestClient(client.app, base_url=ui_origin)
    try:
        assert foreign.get(confirm.headers['Location']).status_code == 403
    finally:
        foreign.close()
    # URI re-registration invalidates the pending grant at the actual hub exchange.
    hub.state.issuer.register_ui(actors[0]['sub'], admin_cookie, service, ui_origin+'/different-callback')
    assert client.get(confirm.headers['Location']).status_code == 403
    assert client.get(confirm.headers['Location']).status_code == 403
    assert client.get('/auth/me').status_code == 401


@pytest.mark.parametrize('service', ['characters', 'codex'])
def test_local_session_expires_and_callback_does_not_reuse_revoked_hub_session(connected, service):
    hub, browser, apps, _, _, _, _ = connected
    client = apps[service]
    login_service(browser, client)
    with client.app.state.sso.db() as db:
        db.execute('UPDATE sessions SET expires = ?', (time()-1,))
    assert client.get('/auth/me').status_code == 401
    ui_origin = str(client.base_url).rstrip('/')
    started = client.post('/auth/start', data=Inputs(client.get('/').text).values, headers={'Origin': ui_origin}, follow_redirects=False)
    consent = browser.get(started.headers['Location'])
    confirm = browser.post('/oauth/authorize/confirm', data=Inputs(consent.text).values, headers={'Origin': ORIGIN}, follow_redirects=False)
    hub.state.accounts.logout(browser.cookies.get(hub.state.settings.cookie_name))
    assert client.get(confirm.headers['Location']).status_code == 403


def force_jwks_refresh(verifier):
    """Let a consumer fetch the rotated JWKS now instead of waiting 30 s.

    rpg-kit consumers (media, and characters once migrated) expose their
    rpg_kit.jwks cache: invalidate() is its public API. A consumer still on its
    local copy keeps the legacy refresh timestamp.
    """
    cache = getattr(verifier, 'cache', None)
    if cache is not None:
        cache.invalidate()
    else:
        verifier.last_fetch -= 31


def test_actual_media_characters_consumers_rotation_claims_and_production_dev_refusal(connected, tmp_path):
    hub, browser, apps, actors, campaign, admin_cookie, calls = connected
    cookie = browser.cookies.get(hub.state.settings.cookie_name)
    media = MediaIdentity(MediaSettings(tmp_path/'media', 'sqlite:///'+str(tmp_path/'media.sqlite'), issuer=ORIGIN, jwks_url=ORIGIN+'/.well-known/jwks.json'))
    consumers = {'media': media, 'characters': apps['characters'].app.state.identity}
    tokens = {}
    for name, verifier in consumers.items():
        tokens[name] = hub.state.issuer.user_token(cookie, 'rpg-'+name)['access_token']
        claims = verifier.verify(tokens[name])
        assert claims['sub'] == actors[1]['sub'] and claims['campaigns'] == {campaign.id: 'player'}
        assert claims['token_use'] == 'user' and all(s.startswith(name+':') for s in claims['scope'])
    hub.state.issuer.rotate()
    for name, verifier in consumers.items():
        force_jwks_refresh(verifier)
        new = hub.state.issuer.user_token(cookie, 'rpg-'+name)['access_token']
        assert jwt.get_unverified_header(new)['kid'] != jwt.get_unverified_header(tokens[name])['kid']
        assert verifier.verify(new)['sub'] == actors[1]['sub']
        assert verifier.verify(tokens[name])['sub'] == actors[1]['sub']
        # Same real hub key, dev issuer: production consumer must reject it.
        with Session(hub.state.accounts.engine) as db:
            key = db.exec(select(SigningKey).where(SigningKey.active == True)).one()
        from rpg_hub.identity.issuer import private_bytes
        claims = jwt.decode(new, options={'verify_signature': False}) | {'iss': 'urn:rpg:dev:local'}
        dev = jwt.encode(claims, private_bytes(hub.state.issuer.key_dir/(key.kid+'.pem')), algorithm='RS256', headers={'typ': 'at+jwt', 'kid': key.kid})
        with pytest.raises(ValueError): verifier.verify(dev)
        with pytest.raises(ValueError): verifier.verify(tokens['characters' if name == 'media' else 'media'])
    assert all(r.url.host == 'hub.test' for r in calls)
    secret = hub.state.issuer.register_service(actors[0]['sub'], admin_cookie, 'gm-agents',
             {'rpg-media': ['media:read'], 'rpg-characters': ['characters:read']}, {campaign.id: 'gm'})
    for name, verifier in consumers.items():
        machine = hub.state.issuer.service_token('gm-agents', secret, 'rpg-'+name, [name+':read'])['access_token']
        principal = verifier.verify(machine)
        assert principal['sub'] == 'service/gm-agents' and principal['roles'] == ['service']
        assert principal['campaigns'] == {campaign.id: 'gm'}
    # Exercise the deployed consumers' real REST dependencies as well as their verifier objects.
    from rpg_media.api.app import create_app as media_app
    media_settings = MediaSettings(tmp_path/'media', 'sqlite:///'+str(tmp_path/'media.sqlite'),
                                   issuer=ORIGIN, jwks_url=ORIGIN+'/.well-known/jwks.json')
    # The current media facade revalidates every actor with the real hub, even
    # before returning a missing asset. Configure its explicit machine grant.
    media_secret=hub.state.issuer.register_service(actors[0]['sub'],admin_cookie,'media',
        {'rpg-hub':['hub:membership']},{campaign.id:'gm'},True)
    membership_token=hub.state.issuer.service_token('media',media_secret,'rpg-hub',['hub:membership'])['access_token']
    membership_file=tmp_path/'media-membership.token'
    membership_file.write_text(membership_token);membership_file.chmod(0o600)
    media_membership=HubMembership(ORIGIN,membership_file,transport=httpx.ASGITransport(app=hub))
    media_service = media_app(media_settings, providers={}, membership=media_membership, run_worker=False)
    media_service.state.identity = media
    with TestClient(media_service, base_url='https://media.test') as client:
        path = '/api/v1/assets/'+str(uuid4())
        assert client.get(path).status_code == 401
        assert client.get(path, headers={'Authorization': 'Bearer '+tokens['media']}).status_code == 404
        assert client.get(path, headers={'Authorization': 'Bearer '+tokens['characters']}).status_code == 401
    class RulesFixture:
        def fetch(self, edition, lang, kind, typ, slug, request_id):
            return {'data': [{'edition_id': edition, 'key': 'spell'}], 'lang': lang,
                    'license': 'CC BY 4.0', 'attribution': 'SRD 5.2.1'}
    apps['characters'].app.state.rules.transport = RulesFixture()
    path = '/api/v1/reference/editions/dnd5e-srd-5.2.1/entity-types'
    assert apps['characters'].get(path).status_code == 401
    assert apps['characters'].get(path, headers={'Authorization': 'Bearer '+tokens['characters']}).status_code == 200
    assert apps['characters'].get(path, headers={'Authorization': 'Bearer '+tokens['media']}).status_code == 401


def test_real_media_membership_rechecks_exclusion_service_revocation_and_allocation(connected, tmp_path):
    hub, browser, _, actors, campaign, cookie, _ = connected
    issuer = hub.state.issuer
    secret = issuer.register_service(actors[0]['sub'], cookie, 'media', {'rpg-hub': ['hub:membership']}, {campaign.id: 'gm'})
    token = issuer.service_token('media', secret, 'rpg-hub', ['hub:membership'])['access_token']
    token_file = tmp_path/'media.token'; token_file.write_text(token); token_file.chmod(0o600)
    transport = httpx.ASGITransport(app=hub)
    member = HubMembership(ORIGIN, token_file, transport=transport)
    assert asyncio.run(member(actors[1], campaign.id)) == 'player'
    hub.state.campaigns.remove(actors[0], campaign.id, actors[1]['sub'])
    assert asyncio.run(member(actors[1], campaign.id)) is None
    from rpg_hub.identity.issuer import ServiceClient
    with Session(hub.state.accounts.engine) as db:
        client = db.get(ServiceClient, 'media'); client.campaigns = {}; db.add(client); db.commit()
    with pytest.raises(JobError): asyncio.run(member(actors[0], campaign.id))
    issuer.revoke_service(actors[0]['sub'], cookie, 'media')
    with pytest.raises(JobError): asyncio.run(member(actors[0], campaign.id))


@pytest.mark.parametrize('service', ['characters', 'codex'])
def test_client_pkce_tampering_is_rejected_by_real_hub_and_callback_consumed(connected, service):
    hub, browser, apps, _, _, _, _ = connected
    client = apps[service]
    ui_origin = str(client.base_url).rstrip('/')
    started = client.post('/auth/start', data=Inputs(client.get('/').text).values,
                          headers={'Origin': ui_origin}, follow_redirects=False)
    consent = browser.get(started.headers['Location'])
    confirm = browser.post('/oauth/authorize/confirm', data=Inputs(consent.text).values,
                           headers={'Origin': ORIGIN}, follow_redirects=False)
    with client.app.state.sso.db() as db:
        db.execute('UPDATE pending SET verifier = ?', ('x'*43,))
    assert client.get(confirm.headers['Location']).status_code == 403
    assert client.get(confirm.headers['Location']).status_code == 403
    assert client.get('/auth/me').status_code == 401
