from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
import pytest
from sqlmodel import Session

from rpg_hub.api.app import create_app
from rpg_hub.config import Settings
from rpg_hub.core.accounts import AccountError,User
from rpg_hub.core.campaigns import Campaigns,Membership

ORIGIN='https://hub.test'
PASSWORD='A-private-long-password'


class ValidDependencies:
    def universe(self,*args):pass
    def character(self,*args):pass


@pytest.fixture
def setup(tmp_path):
    app=create_app(Settings(tmp_path,'sqlite:///'+str(tmp_path/'hub.sqlite'),origin=ORIGIN),dependencies=ValidDependencies())
    admin=app.state.accounts.bootstrap('admin',PASSWORD)
    invitation=app.state.accounts.invite(admin.id)
    alice=app.state.accounts.register('alice',PASSWORD,invitation)
    invitation=app.state.accounts.invite(admin.id)
    bob=app.state.accounts.register('bob',PASSWORD,invitation)
    actors=[{'sub':user.id,'token_use':'user','scope':['hub:read','hub:write'],'campaigns':{}} for user in (admin,alice,bob)]
    app.state.issuer.rotate()
    yield app,actors
    app.state.accounts.close()


def campaign(app,actor):
    return app.state.campaigns.create(actor,{'en':'Campaign','fr':None},'codex:universe/demo','dnd5e-srd-5.2.1','human')


def test_ownership_invitation_replay_exclusion_and_current_claims(setup):
    app,(gm,alice,bob)=setup
    store=app.state.campaigns
    c=campaign(app,gm)
    token=store.invite(gm,c.id)
    assert store.accept(alice,token)==c.id
    with pytest.raises(AccountError):store.accept(bob,token)
    with Session(app.state.accounts.engine) as session:
        assert store.claims(session,session.get(User,alice['sub']))=={c.id:'player'}
    assert store.list(alice,1,0)[1]==1 and store.list(bob,1,0)[1]==0
    with pytest.raises(AccountError):store.update(alice,c.id,{},'ai',1)
    with pytest.raises(AccountError):store.remove(gm,c.id,gm['sub'])
    store.remove(gm,c.id,alice['sub'])
    assert store.list(alice,1,0)[1]==0
    with pytest.raises(AccountError):store.get(alice,c.id)


def test_invitation_atomic_concurrency_and_versions(setup):
    app,(gm,alice,bob)=setup
    store=app.state.campaigns
    c=campaign(app,gm)
    token=store.invite(gm,c.id)
    def accept(actor):
        try:return store.accept(actor,token)
        except AccountError as exc:return exc.code
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(accept,[alice,bob]))
    assert results.count(c.id)==1 and results.count('invitation_invalid')==1
    assert store.update(gm,c.id,{'en':'New'},'ai',1).version==2
    with pytest.raises(AccountError) as exc:store.update(gm,c.id,{'en':'Stale'},'human',1)
    assert exc.value.status==409


def test_machine_check_allocation_and_exclusion_with_old_token(setup):
    app,(gm,alice,bob)=setup
    store=app.state.campaigns
    c=campaign(app,gm)
    store.accept(alice,store.invite(gm,c.id))
    _,cookie=app.state.accounts.login('admin',PASSWORD,'local')
    secret=app.state.issuer.register_service(gm['sub'],cookie,'media',{'rpg-hub':['hub:membership']},{c.id:'gm'},True)
    token=app.state.issuer.service_token('media',secret,'rpg-hub',['hub:membership'])['access_token']
    headers={'Authorization':'Bearer '+token}
    with TestClient(app,base_url=ORIGIN) as client:
        response=client.get('/api/v1/identity/check',params={'subject':alice['sub'],'campaign_ref':c.id},headers=headers)
        assert response.json()=={'subject':alice['sub'],'campaign_ref':c.id,'active':True,'role':'player'}
        store.remove(gm,c.id,alice['sub'])
        assert client.get('/api/v1/identity/check',params={'subject':alice['sub'],'campaign_ref':c.id},headers=headers).json()['active'] is False
        assert client.get('/api/v1/identity/check',params={'subject':alice['sub']},headers=headers).json()['active'] is True
        assert client.get('/api/v1/identity/check',params={'subject':bob['sub'],'campaign_ref':'campaign/other'},headers=headers).status_code==403
        app.state.issuer.revoke_service(gm['sub'],cookie,'media')
        assert client.get('/api/v1/identity/check',params={'subject':alice['sub']},headers=headers).status_code==401


def test_routes_current_membership_csrf_pagination_and_dependencies(setup):
    app,(gm,alice,bob)=setup
    with TestClient(app,base_url=ORIGIN) as client:
        login=client.post('/api/v1/auth/login',headers={'Origin':ORIGIN},json={'username':'admin','password':PASSWORD})
        headers={'Origin':ORIGIN,'X-CSRF-Token':login.json()['csrf_token']}
        body={'names':{'en':'Adventure'},'universe_ref':'codex:universe/demo','edition_id':'dnd5e-srd-5.2.1'}
        assert client.post('/api/v1/campaigns',json=body).status_code==403
        created=client.post('/api/v1/campaigns',json=body,headers=headers)
        assert created.status_code==201
        identifier=created.json()['id'].split('/')[1]
        assert client.get('/api/v1/campaigns?limit=0').status_code==422
        assert client.get('/api/v1/campaigns?limit=1').json()['total']==1
        assert client.get('/api/v1/campaigns?offset=99').json()['items']==[]
        # SR-7 : le système choisi à la création est fixé pour toute la campagne.
        moved=client.patch('/api/v1/campaigns/'+identifier,headers=headers,json={'names':{'en':'Adventure'},'gm_type':'human',
                           'expected_version':created.json()['version'],'edition_id':'other-edition'})
        assert moved.status_code==422
        assert client.get('/api/v1/campaigns/'+identifier).json()['edition_id']=='dnd5e-srd-5.2.1'
        class Unavailable:
            def universe(self,*args):raise AccountError('dependency_unavailable',503)
        app.state.dependencies=Unavailable()
        # Routes hold the injected dependency object; replace its method to model outage.
        # A fresh app shares the persistent database and uses a failing dependency.
        other=create_app(app.state.settings,dependencies=Unavailable())
        try:
            with TestClient(other,base_url=ORIGIN) as other_client:
                login=other_client.post('/api/v1/auth/login',headers={'Origin':ORIGIN},json={'username':'admin','password':PASSWORD})
                h={'Origin':ORIGIN,'X-CSRF-Token':login.json()['csrf_token']}
                assert other_client.post('/api/v1/campaigns',json=body,headers=h).status_code==503
        finally:other.state.accounts.close()


def test_real_gateway_closed_origins_and_payload_checks(setup,monkeypatch):
    import httpx
    from rpg_hub.core.dependencies import Dependencies
    app,(gm,alice,bob)=setup
    gateway=Dependencies(app.state.issuer,app.state.settings)
    captured=[]
    responses={
        '/api/v1/editions/dnd5e-srd-5.2.1':{'data':{'id':'dnd5e-srd-5.2.1'}},
        '/api/v1/universes/demo':{'id':'universe/demo','edition_id':'dnd5e-srd-5.2.1',
            'data':{'id':'nested-domain-content'}},
    }
    def respond(request):
        captured.append(request)
        return httpx.Response(200,json=responses.get(request.url.path,{}))
    gateway.transport=httpx.MockTransport(respond)
    from uuid import uuid4
    gateway.universe('codex:universe/demo','dnd5e-srd-5.2.1',gm,str(uuid4()))
    assert captured[0].url.host=='rules.jdr.yvenat.eu' and 'Authorization' not in captured[0].headers
    assert captured[1].url.host=='codex.jdr.yvenat.eu'
    token=captured[1].headers['Authorization'].removeprefix('Bearer ')
    from rpg_hub.identity.claims import verify_token
    assert verify_token(token,app.state.issuer.jwks(),issuer=ORIGIN,audience='rpg-codex')['sub']==gm['sub']
    with pytest.raises(AccountError):gateway.universe('https://evil.test','edition',gm,str(uuid4()))
    responses['/api/v1/universes/demo']['edition_id']='wrong'
    with pytest.raises(AccountError) as exc:gateway.universe('codex:universe/demo','dnd5e-srd-5.2.1',gm,str(uuid4()))
    assert exc.value.status==422
    # SR-7 : tout système compatible de l'univers convient, et seulement ceux-là.
    responses['/api/v1/universes/demo']['editions']=['wrong','dnd5e-srd-5.2.1']
    gateway.universe('codex:universe/demo','dnd5e-srd-5.2.1',gm,str(uuid4()))
    responses['/api/v1/universes/demo']['editions']=['wrong']
    with pytest.raises(AccountError) as exc:gateway.universe('codex:universe/demo','dnd5e-srd-5.2.1',gm,str(uuid4()))
    assert exc.value.status==422
    del responses['/api/v1/universes/demo']['editions']
    c=campaign(app,gm)
    # Métadonnées d'autorisation seules (YVE-512) : la fiche calculée n'est jamais demandée pour ce contrôle.
    authority='/api/v1/characters/demo/authority'
    responses[authority]={'id':'character/demo','owner_sub':alice['sub'],
        'campaign_ref':c.id,'edition_id':c.edition_id,'universe_ref':c.universe_ref,'name':'Alice','version':1}
    gateway.character('characters:character/demo',c,alice,str(uuid4()))
    assert captured[-1].url.path==authority
    for field in ('id','owner_sub','campaign_ref','edition_id','universe_ref'):
        original=responses[authority][field]
        responses[authority][field]='wrong'
        with pytest.raises(AccountError) as error:
            gateway.character('characters:character/demo',c,alice,str(uuid4()))
        assert error.value.code=='invalid_character'
        responses[authority][field]=original
    # La fiche d'un autre joueur de la campagne : rpg-characters refuse ses métadonnées (403), toujours 422.
    def forbidden(request):
        captured.append(request)
        return httpx.Response(403,json={})
    gateway.transport=httpx.MockTransport(forbidden)
    with pytest.raises(AccountError) as error:
        gateway.character('characters:character/demo',c,alice,str(uuid4()))
    assert error.value.status==422 and error.value.code=='invalid_character'
    gateway.transport=httpx.MockTransport(respond)
    with pytest.raises(AccountError):gateway.character('characters:character/demo',c,gm,str(uuid4()))
    monkeypatch.setenv('HUB_CODEX_ORIGIN','https://codex.test/redirect?url=evil')
    with pytest.raises(ValueError):Dependencies(app.state.issuer,app.state.settings)


def test_list_newest_first_and_finished_campaigns_last_YVE572(setup):
    """YVE-572 : « Vos campagnes » commence par la plus récente ; une campagne dont toutes les parties sont terminées
    (ou dont la fin est posée) passe après les autres, sans quitter la liste ni changer de contrat."""
    from datetime import datetime,timezone
    from rpg_hub.core.campaigns import Campaign
    from rpg_hub.core.sessions import GameSession
    app,(gm,alice,bob)=setup
    store=app.state.campaigns
    old,over,new,empty,ended=(campaign(app,gm) for _ in range(5))
    stamp=lambda day:datetime(2026,12,day,tzinfo=timezone.utc)
    with Session(app.state.accounts.engine) as session:
        for day,item in enumerate((old,over,new,empty,ended),1):
            session.get(Campaign,item.id).created_at=stamp(day)
        session.get(Campaign,ended.id).ended_at=stamp(20)
        for item,states in ((old,('closed','planned')),(over,('closed','closed')),(new,('running',))):
            for state in states:
                session.add(GameSession(campaign_id=item.id,names={'en':'G'},scheduled_at=stamp(1),state=state))
        session.commit()
    rows,total=store.list(gm,50,0)
    assert total==5
    assert [row.id for row in rows]==[empty.id,new.id,old.id,ended.id,over.id]
    assert store.finished(gm,[row.id for row in rows])=={over.id,ended.id}
    page,_=store.list(gm,2,0)
    assert [row.id for row in page]==[empty.id,new.id]
