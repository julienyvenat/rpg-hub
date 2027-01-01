"""Real issuer, JWKS, human browser sessions and presence store; no forged JWT."""
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import hashlib
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient
import pytest
from sqlmodel import Session, select

from rpg_hub.api.app import create_app
from rpg_hub.config import Settings
from rpg_hub.core.accounts import AccountError, User, csrf, digest, now
from rpg_hub.core.campaigns import Membership
from rpg_hub.core.sessions import SessionParticipant
from rpg_hub.identity.issuer import SSOCode
from rpg_hub.identity.claims import InvalidIdentity, validate_claims, verify_token

ORIGIN='https://hub.test'
CALLBACK='https://table.test/auth/presence/callback'
PASSWORD='A-private-long-password'
VERIFIER='a'*64
CHALLENGE=base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip('=')


@pytest.fixture
def world(tmp_path):
    app=create_app(Settings(tmp_path,'sqlite:///'+str(tmp_path/'hub.sqlite'),origin=ORIGIN))
    accounts=app.state.accounts
    gm=accounts.bootstrap('admin',PASSWORD)
    player=accounts.register('alice',PASSWORD,accounts.invite(gm.id))
    cookies=[accounts.login(name,PASSWORD,'local')[1] for name in ('admin','alice')]
    actors=[{'sub':u.id,'token_use':'user','scope':['hub:read','hub:state','hub:write'],'campaigns':{}} for u in (gm,player)]
    issuer=app.state.issuer;issuer.rotate()
    issuer.register_ui(gm.id,cookies[0],'table','https://table.test/auth/callback')
    issuer.register_ui(gm.id,cookies[0],'table-presence',CALLBACK)
    campaign=app.state.campaigns.create(actors[0],{'en':'A'},'codex:universe/demo','demo','human')
    app.state.campaigns.accept(actors[1],app.state.campaigns.invite(actors[0],campaign.id))
    app.state.campaigns.assign(actors[1],campaign.id,'characters:character/alice')
    games=[]
    for _ in range(2):
        game=app.state.sessions.plan(actors[0],campaign.id,{'en':'A'},now()+timedelta(days=1))
        games.append(app.state.sessions.update(actors[0],game.id,1,state='open'))
    # Dependency character verification is exercised separately by platform integration;
    # no character is sent in the successful GM heartbeat below.
    yield app,actors,cookies,campaign,games
    accounts.close()


def grant(world,index=0,game_index=0):
    app,actors,cookies,campaign,games=world
    issuer=app.state.issuer;ref=games[game_index].id
    code=issuer.authorize(cookies[index],'table-presence',CALLBACK,CHALLENGE,ref)
    return issuer.exchange(code,'table-presence',CALLBACK,VERIFIER,ref)['access_token']


def path(game):return '/api/v1/sessions/'+game.id.split('/')[1]+'/presence'


def test_presence_route_isolation_real_jwks_and_heartbeat_after_90s(world,monkeypatch):
    app,actors,cookies,campaign,games=world
    token=grant(world)
    actor=verify_token(token,app.state.issuer.jwks(),issuer=ORIGIN,audience='rpg-hub')
    assert actor['scope']==['hub:state'] and actor['purpose']=='table_presence'
    assert actor['sub']==actors[0]['sub'] and actor['token_use']=='user'
    assert actor['session_ref']==games[0].id and actor['exp']-actor['iat']==900
    with TestClient(app,base_url=ORIGIN) as client:
        headers={'Authorization':'Bearer '+token}
        assert client.put(path(games[0]),json={},headers=headers).status_code==200
        future=now()+timedelta(seconds=95)
        monkeypatch.setattr('rpg_hub.core.sessions.now',lambda:future)
        assert app.state.sessions.context(actors[0],games[0].id)[-1]==0
        # No lobby request refreshes presence; the BFF grant alone does.
        response=client.put(path(games[0]),json={},headers=headers)
        assert response.status_code==200 and response.headers['Cache-Control']=='no-store'
        assert app.state.sessions.context(actors[0],games[0].id)[-1]==1
        assert client.put(path(games[1]),json={},headers=headers).status_code==403
        ident=games[0].id.split('/')[1]
        mutations=[('patch','/api/v1/sessions/'+ident,{'expected_version':2,'state':'running'}),
            ('post','/api/v1/campaigns/'+campaign.id.split('/')[1]+'/sessions',{'names':{'en':'x'},'scheduled_at':future.isoformat()}),
            ('patch','/api/v1/campaigns/'+campaign.id.split('/')[1],{'names':{'en':'x'},'gm_type':'human','expected_version':1})]
        for method,url,body in mutations:
            assert getattr(client,method)(url,json=body,headers=headers).status_code==403
        assert client.get('/api/v1/sessions/'+ident+'/context',headers=headers).status_code==403
        ordinary=app.state.issuer.user_token(cookies[0],'rpg-hub')['access_token']
        assert client.put(path(games[1]),json={},headers={'Authorization':'Bearer '+ordinary}).status_code==200
    with pytest.raises(AccountError):app.state.hub_identity.bearer(token)  # MCP denies purpose tokens.


def test_two_subjects_sessions_revalidation_and_revocation(world,monkeypatch):
    app,actors,cookies,campaign,games=world
    gm_token=grant(world); player_token=grant(world,1,1)
    claims=verify_token(player_token,app.state.issuer.jwks(),issuer=ORIGIN,audience='rpg-hub')
    assert claims['sub']==actors[1]['sub'] and claims['session_ref']==games[1].id
    with Session(app.state.accounts.engine) as db:
        member=db.get(Membership,(campaign.id,actors[1]['sub']))
        member.role='gm';member.character_ref=None;db.add(member);db.commit()
    second_gm_token=grant(world,1,1)
    with TestClient(app,base_url=ORIGIN) as client:
        assert client.put(path(games[0]),json={},headers={'Authorization':'Bearer '+gm_token}).status_code==200
        assert client.put(path(games[1]),json={},headers={'Authorization':'Bearer '+second_gm_token}).status_code==200
        headers={'Authorization':'Bearer '+gm_token}
        app.state.accounts.logout(cookies[0])
        assert client.put(path(games[0]),json={},headers=headers).status_code==401
        with Session(app.state.accounts.engine) as db:
            member=db.get(Membership,(campaign.id,actors[1]['sub']))
            member.character_ref='characters:character/changed';db.add(member);db.commit()
        headers={'Authorization':'Bearer '+player_token}
        assert client.put(path(games[1]),json={'character_ref':'characters:character/changed'},headers=headers).status_code==422
        app.state.campaigns.remove(actors[0],campaign.id,actors[1]['sub'])
        assert client.put(path(games[1]),json={},headers=headers).status_code==404


def test_closed_expired_disabled_user_and_machine(world,monkeypatch):
    app,actors,cookies,campaign,games=world
    token=grant(world)
    app.state.sessions.update(actors[0],games[0].id,2,state='running')
    app.state.sessions.update(actors[0],games[0].id,3,state='closed')
    with TestClient(app,base_url=ORIGIN) as client:
        assert client.put(path(games[0]),json={},headers={'Authorization':'Bearer '+token}).status_code==409
        secret=app.state.issuer.register_service(actors[0]['sub'],cookies[0],'table',{'rpg-hub':['hub:state']},{campaign.id:'gm'})
        machine=app.state.issuer.service_token('table',secret,'rpg-hub',['hub:state'])['access_token']
        assert client.put(path(games[1]),json={},headers={'Authorization':'Bearer '+machine}).status_code==403
    # Advance JWT validation clock independently, without weakening signature checks.
    import jwt.api_jwt
    from datetime import datetime,timezone
    class Later(datetime):
        @classmethod
        def now(cls,tz=None):return datetime.now(timezone.utc)+timedelta(seconds=901)
    monkeypatch.setattr(jwt.api_jwt,'datetime',Later)
    with pytest.raises(AccountError):app.state.hub_identity.bearer(token,allow_presence=True)


def test_browser_consent_exchange_binding_state_no_token_and_replay(world):
    app,actors,cookies,campaign,games=world
    fields={'client_id':'table-presence','redirect_uri':CALLBACK,'code_challenge':CHALLENGE,
            'code_challenge_method':'S256','state':'s'*43,'session_ref':games[0].id}
    with TestClient(app,base_url=ORIGIN) as client:
        client.cookies.set(app.state.settings.cookie_name,cookies[0])
        response=client.get('/oauth/authorize',params=fields,follow_redirects=False)
        assert response.status_code==303 and 'access_token' not in response.headers['Location']
        response=client.post('/oauth/authorize/confirm',data=fields|{'csrf_token':csrf(cookies[0])},headers={'Origin':ORIGIN},follow_redirects=False)
        assert response.status_code==303
        query=parse_qs(urlsplit(response.headers['location']).query)
        assert query['state']==['s'*43] and set(query)=={'code','state'}
        body={'client_id':'table-presence','redirect_uri':CALLBACK,'code':query['code'][0],
              'code_verifier':VERIFIER,'session_ref':games[0].id}
        assert client.post('/oauth/token',json=body,headers={'Origin':'https://table.test'}).status_code==403
        assert client.post('/oauth/token',json=body|{'session_ref':games[1].id}).status_code==403
        assert client.post('/oauth/token',json=body|{'redirect_uri':CALLBACK+'/other'}).status_code==403
        assert client.post('/oauth/token',json=body|{'code_verifier':'z'*64}).status_code==403
        response=client.post('/oauth/token',json=body)
        assert response.status_code==200 and response.headers['Cache-Control']=='no-store'
        assert client.post('/oauth/token',json=body).status_code==403
        assert client.post('/oauth/authorize',json=fields|{'scope':['hub:read']},headers={'Origin':ORIGIN,'X-CSRF-Token':csrf(cookies[0])}).status_code==422
    issuer=app.state.issuer
    for bad in ('https://other.test/auth/callback','https://table.test/auth/callback?x=a','https://table.test/#x'):
        with pytest.raises(AccountError):issuer.register_ui(actors[0]['sub'],cookies[0],'table-presence',bad)
    with pytest.raises(AccountError):issuer.authorize(cookies[0],'table-presence',CALLBACK,CHALLENGE)
    code=issuer.authorize(cookies[0],'table-presence',CALLBACK,CHALLENGE,games[0].id)
    def redeem(_):
        try:return issuer.exchange(code,'table-presence',CALLBACK,VERIFIER,games[0].id)
        except AccountError:return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(isinstance(x,dict) for x in pool.map(redeem,[1,2]))==1
    code=issuer.authorize(cookies[0],'table-presence',CALLBACK,CHALLENGE,games[0].id)
    with Session(app.state.accounts.engine) as db:
        record=db.get(SSOCode,digest(code));record.expires=0;db.add(record);db.commit()
    with pytest.raises(AccountError):issuer.exchange(code,'table-presence',CALLBACK,VERIFIER,games[0].id)


def test_exchange_revalidates_membership_and_disabled_account(world):
    app,actors,cookies,campaign,games=world
    issuer=app.state.issuer
    code=issuer.authorize(cookies[1],'table-presence',CALLBACK,CHALLENGE,games[0].id)
    app.state.campaigns.remove(actors[0],campaign.id,actors[1]['sub'])
    with pytest.raises(AccountError):issuer.exchange(code,'table-presence',CALLBACK,VERIFIER,games[0].id)
    with pytest.raises(AccountError):issuer.authorize(cookies[1],'table-presence',CALLBACK,CHALLENGE,games[1].id)
    token=grant(world)
    with Session(app.state.accounts.engine) as db:
        user=db.get(User,actors[0]['sub']);user.active=False;db.add(user);db.commit()
    with TestClient(app,base_url=ORIGIN) as client:
        assert client.put(path(games[0]),json={},headers={'Authorization':'Bearer '+token}).status_code==401


@pytest.mark.parametrize('overrides',[
    {'purpose':'other'}, {'scope':['hub:state','hub:read']}, {'session_ref':'session/invalid'},
    {'character_ref':4}, {'browser_ref':'invalid'}, {'token_use':'service','sub':'service/table','roles':['service']},
])
def test_presence_claim_contract_is_strict(world,overrides):
    app,*_=world
    actor=verify_token(grant(world),app.state.issuer.jwks(),issuer=ORIGIN,audience='rpg-hub')
    with pytest.raises((InvalidIdentity,ValueError)):
        validate_claims(actor|overrides)


def test_gm_presence_grant_closes_its_own_running_session_and_nothing_else(world):
    """YVE-544 : « Terminer la séance » sur la table du MJ ferme la séance au hub avec le jeton de présence du MJ ; ce
    jeton ne sert à rien d'autre (ni un autre champ, ni une autre séance, ni un joueur)."""
    app,actors,cookies,campaign,games=world
    app.state.sessions.update(actors[0],games[0].id,2,state='running')
    closed=[]
    app.state.sessions.after_close=lambda actor,ident,rid:closed.append((actor['sub'],ident))
    gm,player=grant(world),grant(world,1)
    ident=games[0].id.split('/')[1]
    with TestClient(app,base_url=ORIGIN) as client:
        headers={'Authorization':'Bearer '+gm}
        for body in ({'expected_version':3,'state':'closed','voice_enabled':True},{'expected_version':3,'names':{'en':'x'}},
                     {'expected_version':3,'state':'running'}):
            assert client.patch('/api/v1/sessions/'+ident,json=body,headers=headers).status_code==403
        other=games[1].id.split('/')[1]
        assert client.patch('/api/v1/sessions/'+other,json={'expected_version':2,'state':'closed'},headers=headers).status_code==403
        assert client.patch('/api/v1/sessions/'+ident,json={'expected_version':3,'state':'closed'},
                            headers={'Authorization':'Bearer '+player}).status_code==404
        assert closed==[]
        response=client.patch('/api/v1/sessions/'+ident,json={'expected_version':3,'state':'closed'},headers=headers)
        assert response.status_code==200 and response.json()['state']=='closed'
    assert closed==[(actors[0]['sub'],games[0].id)]


def test_closing_survives_a_failing_table_end(world):
    """La table injoignable ne bloque pas la clôture : ses écrans lisent l'état du hub (YVE-544)."""
    app,actors,cookies,campaign,games=world
    app.state.sessions.update(actors[0],games[0].id,2,state='running')
    def fail(actor,ident,rid):raise AccountError('dependency_unavailable',503)
    app.state.sessions.after_close=fail
    assert app.state.sessions.update(actors[0],games[0].id,3,state='closed').state=='closed'


def test_presence_consent_of_a_closed_game_is_a_page_not_json(world):
    """YVE-544 : « Rejoindre » après la clôture montrait `{"error":{"code":"conflict",…"lobby_closed"}}` au joueur."""
    app,actors,cookies,campaign,games=world
    app.state.sessions.update(actors[0],games[0].id,2,state='running')
    app.state.sessions.update(actors[0],games[0].id,3,state='closed')
    fields={'client_id':'table-presence','redirect_uri':CALLBACK,'code_challenge':CHALLENGE,
            'code_challenge_method':'S256','state':'s'*43,'session_ref':games[0].id}
    with TestClient(app,base_url=ORIGIN) as client:
        client.cookies.set(app.state.settings.cookie_name,cookies[1])
        page=client.get('/oauth/authorize',params=fields,headers={'Accept':'text/html,application/xhtml+xml'},follow_redirects=False)
        assert page.status_code==409 and page.headers['content-type'].startswith('text/html')
        assert 'La partie est terminée' in page.text and '"error"' not in page.text
        assert '/sessions/'+games[0].id.split('/')[1]+'/journal' in page.text and '/dashboard' in page.text
        # Un client d'API garde l'enveloppe d'erreur commune.
        api=client.get('/oauth/authorize',params=fields,follow_redirects=False)
        assert api.status_code==409 and api.json()['error']['details'][0]['code']=='lobby_closed'


def test_other_navigation_errors_are_pages_too(world):
    """YVE-544 : lien incomplet (422) ouvert par une personne : une page, jamais le JSON ; l'API garde l'enveloppe."""
    app,actors,cookies,campaign,games=world
    fields={'client_id':'table-presence','redirect_uri':CALLBACK,'code_challenge_method':'S256','state':'<b>x</b>',
            'session_ref':games[0].id}
    with TestClient(app,base_url=ORIGIN) as client:
        client.cookies.set(app.state.settings.cookie_name,cookies[1])
        page=client.get('/oauth/authorize',params=fields,headers={'Accept':'text/html'},follow_redirects=False)
        assert page.status_code==422 and page.headers['content-type'].startswith('text/html')
        assert 'Cette page n’a pas pu s’ouvrir' in page.text and '"error"' not in page.text and '<b>x</b>' not in page.text
        assert client.get('/oauth/authorize',params=fields).json()['error']['code']=='validation_error'
