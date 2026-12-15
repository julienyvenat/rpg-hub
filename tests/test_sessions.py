from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from fastapi.testclient import TestClient
import pytest
from sqlmodel import Session, select

from rpg_hub.api.app import create_app
from rpg_hub.config import Settings
from rpg_hub.core.accounts import AccountError, now
from rpg_hub.core.sessions import GameSession, SessionParticipant

ORIGIN='https://hub.test'
PASSWORD='A-private-long-password'


class Dependencies:
    def universe(self,*args): pass
    def character(self,*args): pass


@pytest.fixture
def setup(tmp_path):
    app=create_app(Settings(tmp_path,'sqlite:///'+str(tmp_path/'hub.sqlite'),origin=ORIGIN),dependencies=Dependencies())
    gm=app.state.accounts.bootstrap('admin',PASSWORD)
    alice=app.state.accounts.register('alice',PASSWORD,app.state.accounts.invite(gm.id))
    outsider=app.state.accounts.register('outside',PASSWORD,app.state.accounts.invite(gm.id))
    actors=[{'sub':user.id,'token_use':'user','scope':['hub:read','hub:state','hub:write'],'campaigns':{}} for user in (gm,alice,outsider)]
    campaign=app.state.campaigns.create(actors[0],{'en':'Adventure'},'codex:universe/demo','dnd5e-srd-5.2.1','human')
    app.state.campaigns.accept(actors[1],app.state.campaigns.invite(actors[0],campaign.id))
    yield app,actors,campaign
    app.state.accounts.close()


def plan(app,gm,campaign):
    return app.state.sessions.plan(gm,campaign.id,{'en':'Evening','fr':'Soirée'},now()+timedelta(days=1))


def test_lifecycle_mj_versions_and_concurrency(setup):
    app,(gm,alice,outsider),campaign=setup
    store=app.state.sessions
    game=plan(app,gm,campaign)
    assert game.state=='planned' and game.voice_enabled is False
    assert store.list(alice,campaign.id)[1]==1
    with pytest.raises(AccountError): store.get(outsider,game.id)
    with pytest.raises(AccountError): store.plan(alice,campaign.id,{},now())
    with pytest.raises(AccountError) as error: store.update(gm,game.id,1,state='running')
    assert error.value.status==409
    with pytest.raises(AccountError): store.plan(gm,campaign.id,{},now().replace(tzinfo=None))
    def opening(_):
        try: return store.update(gm,game.id,1,state='open').version
        except AccountError as error: return error.status
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(opening,[1,2]))==[2,409]
    with pytest.raises(AccountError): store.update(alice,game.id,2,voice_enabled=True)
    game=store.update(gm,game.id,2,state='running',voice_enabled=True)
    assert game.version==3 and game.voice_enabled is True
    with pytest.raises(AccountError): store.update(gm,game.id,3,scheduled_at=now())
    game=store.update(gm,game.id,3,state='closed')
    with pytest.raises(AccountError): store.update(gm,game.id,4,state='open')
    with pytest.raises(AccountError): store.update(gm,game.id,4,voice_enabled=False)


def test_presence_expiry_assignment_lock_and_exclusion(setup):
    app,(gm,alice,outsider),campaign=setup
    store=app.state.sessions
    game=plan(app,gm,campaign)
    with pytest.raises(AccountError): store.presence(gm,game.id,None)
    store.update(gm,game.id,1,state='open')
    with pytest.raises(AccountError): store.presence(alice,game.id,None)
    app.state.campaigns.assign(alice,campaign.id,'characters:character/alice')
    store.presence(alice,game.id,'characters:character/alice')
    store.presence(gm,game.id,None)
    context=store.context(alice,game.id,limit=1)
    assert context[-1]==2 and len(context[-2])==1
    assert store.context(gm,game.id,offset=99)[-2]==[]
    with pytest.raises(AccountError) as error: app.state.campaigns.assign(alice,campaign.id,'characters:character/another')
    assert error.value.status==409
    with Session(app.state.accounts.engine) as db:
        participant=db.get(SessionParticipant,(game.id,alice['sub']))
        participant.last_seen=now()-timedelta(seconds=91)
        db.add(participant);db.commit()
    assert store.context(gm,game.id)[-1]==1
    store.presence(alice,game.id,'characters:character/alice')
    app.state.campaigns.remove(gm,campaign.id,alice['sub'])
    assert store.context(gm,game.id)[-1]==1
    with Session(app.state.accounts.engine) as db:
        assert db.get(SessionParticipant,(game.id,alice['sub'])).active is False
    with pytest.raises(AccountError): store.presence(alice,game.id,'characters:character/alice')
    store.update(gm,game.id,2,state='running')
    store.update(gm,game.id,3,state='closed')
    assert store.context(gm,game.id)[-1]==0


def test_routes_csrf_context_safe_table_url_and_dependency_failure(setup):
    app,(gm,alice,outsider),campaign=setup
    with TestClient(app,base_url=ORIGIN) as client:
        login=client.post('/api/v1/auth/login',headers={'Origin':ORIGIN},json={'username':'admin','password':PASSWORD})
        h={'Origin':ORIGIN,'X-CSRF-Token':login.json()['csrf_token']}
        path='/api/v1/campaigns/'+campaign.id.split('/')[1]+'/sessions'
        body={'names':{'en':'Session','fr':'Séance'},'scheduled_at':'2026-10-12T19:00:00+02:00'}
        assert client.post(path,json=body).status_code==403
        assert client.post(path,json=body|{'table_url':'https://evil.test'},headers=h).status_code==422
        assert client.post(path,json=body|{'scheduled_at':'2026-10-12T19:00:00'},headers=h).status_code==422
        assert client.post(path,json=body|{'scheduled_at':1791831600},headers=h).status_code==422
        created=client.post(path,json=body,headers=h)
        assert created.status_code==201
        data=created.json()
        assert data['scheduled_at']=='2026-10-12T17:00:00Z'
        assert data['table_url'] is None and data['voice_enabled'] is False
        ident=data['id'].split('/')[1]
        route='/api/v1/sessions/'+ident
        assert client.get(path+'?limit=0').status_code==422
        assert client.get(path+'?offset=100').json()['total']==1
        assert client.patch(route,json={'expected_version':True,'state':'open'},headers=h).status_code==422
        assert client.patch(route,json={'expected_version':1,'voice_enabled':'true'},headers=h).status_code==422
        assert client.patch(route,json={'expected_version':1,'voice_enabled':None},headers=h).status_code==422
        assert client.patch(route,json={'expected_version':1,'state':'open'},headers=h).status_code==200
        presence=client.put(route+'/presence',json={},headers=h)
        assert presence.status_code==200 and presence.json()['expires_in']==90
        response=client.get(route+'/context?lang=fr&limit=1')
        context=response.json()
        assert context['viewer_role']=='gm' and context['session']['name']=='Séance'
        assert context['scenario_ref'] is None  # campagne sans partie lancée : aucun scénario à reprendre
        assert response.headers['Cache-Control']=='no-store'
        assert 'owner_sub' not in str(context)
        running=client.patch(route,json={'expected_version':2,'state':'running'},headers=h)
        assert running.json()['table_url']=='https://table.jdr.yvenat.eu/sessions/'+ident
        assert 'token' not in running.json()['table_url']
        def unavailable(*args): raise AccountError('dependency_unavailable',503)
        app.state.dependencies.character=unavailable
        assert client.put(route+'/presence',json={'character_ref':'characters:character/admin'},headers=h).status_code==503


def test_table_origin_rejects_untrusted_configuration(tmp_path,monkeypatch):
    from rpg_hub.api.sessions import table_origin
    settings=Settings(tmp_path,'sqlite://')
    for value in ('https://evil.test/path','https://user:secret@evil.test','http://table.test','https://table.test?next=evil',
                'https://table.test;script-src *','https://table .test'):
        monkeypatch.setenv('HUB_TABLE_ORIGIN',value)
        with pytest.raises(ValueError):table_origin(settings)


def test_machine_read_allocation_rechecked_and_machine_mutations_refused(setup):
    app,(gm,alice,outsider),campaign=setup
    store=app.state.sessions
    game=plan(app,gm,campaign)
    app.state.issuer.rotate()
    _,cookie=app.state.accounts.login('admin',PASSWORD,'local')
    secret=app.state.issuer.register_service(gm['sub'],cookie,'table',
             {'rpg-hub':['hub:read','hub:state']},{campaign.id:'gm'},False)
    token=app.state.issuer.service_token('table',secret,'rpg-hub',['hub:read','hub:state'])['access_token']
    headers={'Authorization':'Bearer '+token}
    route='/api/v1/sessions/'+game.id.split('/')[1]
    with TestClient(app,base_url=ORIGIN) as client:
        assert client.get(route+'/context',headers=headers).json()['viewer_role']=='gm'
        assert client.patch(route,json={'expected_version':1,'state':'open'},headers=headers).status_code==403
        assert client.put(route+'/presence',json={},headers=headers).status_code==403
        from rpg_hub.identity.issuer import ServiceClient
        with Session(app.state.accounts.engine) as db:
            service=db.get(ServiceClient,'table')
            service.campaigns={}
            db.add(service);db.commit()
        assert client.get(route+'/context',headers=headers).status_code==404
