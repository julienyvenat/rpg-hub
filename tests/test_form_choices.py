from uuid import uuid4
import httpx
import pytest
from fastapi.testclient import TestClient
from rpg_hub.api.app import create_app
from rpg_hub.config import Settings
from rpg_hub.identity.claims import verify_token

ORIGIN='https://hub.test'

@pytest.fixture
def world(tmp_path):
    app=create_app(Settings(tmp_path,'sqlite:///'+str(tmp_path/'hub.sqlite'),origin=ORIGIN))
    user=app.state.accounts.bootstrap('admin','A-private-long-password')
    app.state.issuer.rotate()
    actor={'sub':user.id,'token_use':'user','scope':['hub:read','hub:write'],'campaigns':{}}
    campaign=app.state.campaigns.create(actor,{'fr':'Notre campagne'},'codex:universe/test','dnd5e-srd-5.2.1','ai')
    with TestClient(app,base_url=ORIGIN) as client:
        client.post('/api/v1/auth/login',headers={'Origin':ORIGIN},json={'username':'admin','password':'A-private-long-password'})
        yield app,client,user,campaign

def test_universes_use_real_user_audience_and_project_only_choices(world):
    app,client,user,campaign=world
    def upstream(request):
        claims=verify_token(request.headers['Authorization'].removeprefix('Bearer '),app.state.issuer.jwks(),issuer=ORIGIN,audience='rpg-codex')
        assert claims['sub']==user.id and claims['token_use']=='user'
        assert claims['scope']==['codex:read'] and claims['campaigns'][campaign.id]=='gm'
        assert request.url.path=='/api/v1/universes' and request.url.params['offset']=='200'
        return httpx.Response(200,json={'items':[{'id':'universe/test','name':{'text':'Test'},'edition_id':'dnd5e-srd-5.2.1','description':'SECRET'}],'total':201})
    app.state.dependencies.transport=httpx.MockTransport(upstream)
    response=client.get('/api/v1/ui/universes?limit=200&offset=200')
    assert response.status_code==200
    assert response.json()=={'items':[{'ref':'codex:universe/test','label':'Test','edition_id':'dnd5e-srd-5.2.1','editions':['dnd5e-srd-5.2.1']}],'total':201,'limit':200,'offset':200}
    assert 'SECRET' not in response.text

@pytest.mark.parametrize('bad_id',[None,1,[]])
def test_malformed_upstream_is_controlled(world,bad_id):
    app,client,_,_=world
    app.state.dependencies.transport=httpx.MockTransport(lambda r:httpx.Response(200,json={'items':[{'id':bad_id,'edition_id':'rules'}],'total':1}))
    assert client.get('/api/v1/ui/universes').status_code==503

def test_character_choices_are_own_compatible_and_authorized_before_read(world):
    app,client,user,campaign=world
    own={'id':'character/'+str(uuid4()),'name':'Alix','owner_sub':user.id,'campaign_ref':campaign.id,'universe_ref':campaign.universe_ref,'edition_id':campaign.edition_id}
    rows=[own,own|{'owner_sub':'user/'+str(uuid4())},own|{'campaign_ref':'campaign/'+str(uuid4())},own|{'universe_ref':'codex:universe/other'},own|{'edition_id':'other'}, {'id':own['id'],'name':'Public only'}]
    calls=[]
    def upstream(request):
        calls.append(request)
        assert request.url.params['campaign_ref']==campaign.id
        return httpx.Response(200,json={'items':rows,'total':len(rows)})
    app.state.dependencies.transport=httpx.MockTransport(upstream)
    response=client.get('/api/v1/ui/characters',params={'campaign_ref':campaign.id})
    assert response.status_code==200 and response.json()['items']==[{'ref':'characters:'+own['id'],'label':'Alix'}]
    assert client.get('/api/v1/ui/characters',params={'campaign_ref':'campaign/'+str(uuid4())}).status_code==404
    assert len(calls)==1
    client.cookies.clear()
    assert client.get('/api/v1/ui/universes').status_code==401
