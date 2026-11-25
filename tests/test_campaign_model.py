"""Human GM proxy boundary: current membership, CSRF and fresh audience tokens."""
import json
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from rpg_hub.api.app import create_app
from rpg_hub.config import Settings
from rpg_hub.core.campaigns import Membership
from rpg_hub.identity.claims import verify_token

ORIGIN='https://hub.test'
PASSWORD='A-private-long-password'

@pytest.fixture
def world(tmp_path):
    app=create_app(Settings(tmp_path,'sqlite:///'+str(tmp_path/'hub.sqlite'),origin=ORIGIN))
    user=app.state.accounts.bootstrap('admin',PASSWORD)
    app.state.issuer.rotate()
    actor={'sub':user.id,'token_use':'user','scope':['hub:read','hub:write'],'campaigns':{}}
    campaign=app.state.campaigns.create(actor,{'fr':'Aventure'},'codex:universe/test','dnd5e-srd-5.2.1','ai')
    with TestClient(app,base_url=ORIGIN) as client:
        login=client.post('/api/v1/auth/login',headers={'Origin':ORIGIN},json={'username':'admin','password':PASSWORD})
        yield app,client,user,campaign,{'Origin':ORIGIN,'X-CSRF-Token':login.json()['csrf_token']}


def selection(campaign):
    return {'campaign_ref':campaign.id,'model_id':None,'effective_model_id':'demo/model:free',
            'choices':[{'id':'demo/model:free','label':'Modèle gratuit'}],'version':0,'server_default':True}


def test_model_proxy_get_and_put_are_user_scoped_and_projected(world):
    app,client,user,campaign,headers=world
    endpoint='/api/v1/campaigns/'+campaign.id.split('/')[1]+'/model'
    calls=[]
    def upstream(request):
        calls.append(request)
        assert request.url.path==endpoint
        claims=verify_token(request.headers['Authorization'].removeprefix('Bearer '),app.state.issuer.jwks(),issuer=ORIGIN,audience='rpg-gm-agents')
        assert claims['sub']==user.id and claims['token_use']=='user'
        assert claims['campaigns'][campaign.id]=='gm'
        assert claims['scope']==['gm-agents:write' if request.method=='PUT' else 'gm-agents:read']
        if request.method=='PUT':assert json.loads(request.content)=={'model_id':'demo/model:free','expected_version':0}
        return httpx.Response(200,json=selection(campaign)|{'provider_key':'DO-NOT-FORWARD'})
    app.state.dependencies.transport=httpx.MockTransport(upstream)
    response=client.get(endpoint)
    assert response.status_code==200 and response.json()==selection(campaign)
    assert client.put(endpoint,headers=headers,json={'model_id':'demo/model:free','expected_version':0}).status_code==200
    assert len(calls)==2


def test_model_proxy_checks_csrf_and_current_membership_before_upstream(world):
    app,client,user,campaign,headers=world
    endpoint='/api/v1/campaigns/'+campaign.id.split('/')[1]+'/model'
    calls=[]
    app.state.dependencies.transport=httpx.MockTransport(lambda request:calls.append(request) or httpx.Response(200,json=selection(campaign)))
    assert client.put(endpoint,json={'model_id':None,'expected_version':0}).status_code==403
    assert client.get('/api/v1/campaigns/'+str(uuid4())+'/model').status_code==404
    with Session(app.state.accounts.engine) as db:
        member=db.get(Membership,(campaign.id,user.id));member.role='player';db.add(member);db.commit()
    assert client.get(endpoint).status_code==404
    assert client.put(endpoint,headers=headers,json={'model_id':None,'expected_version':0}).status_code==404
    assert not calls


@pytest.mark.parametrize('status',[403,404,409,422,429,503,401,302])
def test_model_proxy_errors_are_controlled_and_hide_provider_payload(world,status):
    app,client,_,campaign,_=world
    app.state.dependencies.transport=httpx.MockTransport(lambda request:httpx.Response(status,json={'secret':'DO-NOT-FORWARD'}))
    response=client.get('/api/v1/campaigns/'+campaign.id.split('/')[1]+'/model')
    assert response.status_code==(status if status in (403,404,409,422,429) else 503)
    assert 'DO-NOT-FORWARD' not in response.text


@pytest.mark.parametrize('body',[{'model_id':None,'expected_version':True},{'model_id':None,'expected_version':-1},{'model_id':1,'expected_version':0},{'model_id':None,'expected_version':0,'provider_key':'secret'}])
def test_model_update_validation(world,body):
    _,client,_,campaign,headers=world
    assert client.put('/api/v1/campaigns/'+campaign.id.split('/')[1]+'/model',headers=headers,json=body).status_code==422


def test_model_proxy_rejects_wrong_campaign_or_malformed_response(world):
    app,client,_,campaign,_=world
    endpoint='/api/v1/campaigns/'+campaign.id.split('/')[1]+'/model'
    for bad in (selection(campaign)|{'campaign_ref':'campaign/'+str(uuid4())},selection(campaign)|{'version':True},selection(campaign)|{'choices':'oops'}):
        app.state.dependencies.transport=httpx.MockTransport(lambda request:httpx.Response(200,json=bad))
        assert client.get(endpoint).status_code==503
