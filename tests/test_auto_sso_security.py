"""Independent real issuer/PKCE checks for automatic first-party sign-in."""
import asyncio
import base64
import hashlib
from pathlib import Path
from time import time
from urllib.parse import parse_qs,urlsplit
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session,select

from rpg_hub.core.accounts import now
from rpg_hub.core.campaigns import Membership
from rpg_hub.core.sessions import GameSession,SessionParticipant
from rpg_hub.identity.issuer import SSOCode,UIClient
from test_identity import setup,ORIGIN,PASSWORD


def request_params(client_id,redirect,*,session_ref=None):
    verifier='v'*64
    challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
    params={'client_id':client_id,'redirect_uri':redirect,'code_challenge':challenge,
        'code_challenge_method':'S256','state':'s'*43}
    if session_ref:params['session_ref']=session_ref
    return verifier,params


def signed_client(app,cookie):
    client=TestClient(app,base_url=ORIGIN)
    client.cookies.set(app.state.settings.cookie_name,cookie)
    return client


def count_codes(app):
    with Session(app.state.accounts.engine) as db:return len(db.exec(select(SSOCode)).all())


@pytest.mark.parametrize('redirect',[
    'https://characters.test/auth/callback/extra',
    'https://characters.test.attacker.test/auth/callback',
    'https://characters.test@attacker.test/auth/callback',
    'https://characters.test/auth/callback?next=https://attacker.test',
])
def test_auto_authorize_never_uses_unregistered_callback(setup,redirect):
    app,user,cookie=setup
    app.state.issuer.register_ui(user.id,cookie,'characters','https://characters.test/auth/callback')
    _,params=request_params('characters',redirect)
    before=count_codes(app)
    with signed_client(app,cookie) as client:
        response=client.get('/oauth/authorize',params=params,follow_redirects=False)
    assert response.status_code==403 and 'Location' not in response.headers
    assert count_codes(app)==before


def test_auto_code_exchange_is_bound_to_pkce_and_one_time(setup):
    app,user,cookie=setup;redirect='https://codex.test/auth/callback'
    app.state.issuer.register_ui(user.id,cookie,'codex',redirect)
    verifier,params=request_params('codex',redirect)
    with signed_client(app,cookie) as client:
        response=client.get('/oauth/authorize',params=params,follow_redirects=False)
        assert response.status_code==303
        assert response.headers['Cache-Control']=='no-store' and response.headers['Referrer-Policy']=='no-referrer'
        query=parse_qs(urlsplit(response.headers['Location']).query)
        assert query['state']==[params['state']] and 'access_token' not in response.headers['Location']
        body={'client_id':'codex','redirect_uri':redirect,'code':query['code'][0],'code_verifier':verifier}
        assert client.post('/oauth/token',json=body|{'code_verifier':'wrong'*12}).status_code==403
        result=client.post('/oauth/token',json=body)
        assert result.status_code==200
        assert client.post('/oauth/token',json=body).status_code==403


def test_auto_authorize_inactive_registered_client_cannot_issue_code(setup):
    app,user,cookie=setup;redirect='https://codex.test/auth/callback'
    app.state.issuer.register_ui(user.id,cookie,'codex',redirect)
    with Session(app.state.accounts.engine) as db:
        row=db.get(UIClient,'codex');row.active=False;db.add(row);db.commit()
    _,params=request_params('codex',redirect);before=count_codes(app)
    with signed_client(app,cookie) as client:response=client.get('/oauth/authorize',params=params,follow_redirects=False)
    assert response.status_code==403 and count_codes(app)==before


def test_hub_logout_after_automatic_code_issuance_blocks_exchange(setup):
    app,user,cookie=setup;redirect='https://table.test/auth/callback'
    app.state.issuer.register_ui(user.id,cookie,'table',redirect)
    verifier,params=request_params('table',redirect)
    with signed_client(app,cookie) as client:
        response=client.get('/oauth/authorize',params=params,follow_redirects=False)
        code=parse_qs(urlsplit(response.headers['Location']).query)['code'][0]
        app.state.accounts.logout(cookie)
        assert client.post('/oauth/token',json={'client_id':'table','redirect_uri':redirect,'code':code,'code_verifier':verifier}).status_code==403


@pytest.fixture
def presence_world(setup):
    app,alice,alice_cookie=setup
    invitation=app.state.accounts.invite(alice.id)
    bob=app.state.accounts.register('bob',PASSWORD,invitation)
    _,bob_cookie=app.state.accounts.login('bob',PASSWORD,'test')
    actor={'sub':alice.id,'token_use':'user','scope':['hub:read','hub:write'],'campaigns':{}}
    campaign=app.state.campaigns.create(actor,{'fr':'Session de test'},'codex:universe/test','dnd5e-srd-5.2.1','ai')
    with Session(app.state.accounts.engine) as db:
        db.add(Membership(campaign_id=campaign.id,user_id=bob.id,role='gm'))
        game=GameSession(campaign_id=campaign.id,names={'fr':'Test'},scheduled_at=now(),state='open')
        db.add(game);db.commit();db.refresh(game);session_ref=game.id
    issuer=app.state.issuer
    issuer.register_ui(alice.id,alice_cookie,'table','https://table.test/auth/callback')
    issuer.register_ui(alice.id,alice_cookie,'table-presence','https://table.test/auth/presence/callback')
    return app,alice,alice_cookie,bob,bob_cookie,session_ref


def participants(app):
    with Session(app.state.accounts.engine) as db:return len(db.exec(select(SessionParticipant)).all())


def test_get_presence_authorization_issues_only_code_not_participation(presence_world):
    app,_,alice_cookie,_,_,session_ref=presence_world
    _,params=request_params('table-presence','https://table.test/auth/presence/callback',session_ref=session_ref)
    before=participants(app);codes=count_codes(app)
    with signed_client(app,alice_cookie) as client:response=client.get('/oauth/authorize',params=params,follow_redirects=False)
    assert response.status_code==303 and count_codes(app)==codes+1
    assert participants(app)==before==0


def test_hub_bob_cannot_authorize_presence_for_table_alice(presence_world,monkeypatch,tmp_path):
    table_repo=Path(__file__).resolve().parents[2]/'rpg-table'
    if not table_repo.is_dir():pytest.skip('Sibling Table source needed')
    monkeypatch.syspath_prepend(str(table_repo))
    from rpg_table.browser import Browser,digest
    from rpg_table.auth import IdentityVerifier
    from rpg_table.config import Settings
    from rpg_table.errors import TableError
    app,alice,alice_cookie,bob,bob_cookie,session_ref=presence_world
    settings=Settings(database_url='sqlite:///'+str(tmp_path/'table.sqlite'),development=True,
        issuer=ORIGIN,jwks_url=ORIGIN+'/.well-known/jwks.json',hub_origin=ORIGIN,allowed_origins=('https://table.test',))
    transport=httpx.ASGITransport(app=app)
    browser=Browser(settings,IdentityVerifier(settings,transport=transport),transport=transport)
    cookie='opaque-main-alice'
    token=app.state.issuer.user_token(alice_cookie,'rpg-table')['access_token']
    with browser.db() as db:
        db.execute('INSERT INTO browser_session VALUES (?,?,?,?)',(digest(cookie),token,alice.id,time()+300))
    pending,url=browser.begin('/sessions/'+session_ref.split('/')[1],main_cookie=cookie,presence=True)
    params={key:values[0] for key,values in parse_qs(urlsplit(url).query).items()}
    with signed_client(app,bob_cookie) as client:response=client.get('/oauth/authorize',params=params,follow_redirects=False)
    assert response.status_code==303
    query=parse_qs(urlsplit(response.headers['Location']).query)
    with pytest.raises(TableError) as error:
        asyncio.run(browser.callback(pending,query['state'][0],query['code'][0],'rid',main_cookie=cookie,presence=True))
    assert error.value.status==403 and participants(app)==0
    with browser.db() as db:assert db.execute('SELECT count(*) FROM browser_presence').fetchone()[0]==0


def test_presence_post_confirmation_still_requires_origin_and_csrf(presence_world):
    app,_,alice_cookie,_,_,session_ref=presence_world
    _,params=request_params('table-presence','https://table.test/auth/presence/callback',session_ref=session_ref)
    before=participants(app)
    with signed_client(app,alice_cookie) as client:
        response=client.post('/oauth/authorize/confirm',data=params|{'csrf_token':'wrong'},headers={'Origin':'https://attacker.test'},follow_redirects=False)
    assert response.status_code==403 and participants(app)==before
