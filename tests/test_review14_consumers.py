"""Optional sibling-consumer regression: real table/gm providers renew via hub API."""
import asyncio
from datetime import timedelta
from pathlib import Path
import sys
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import func
from sqlmodel import Session, select

ROOT=Path(__file__).resolve().parents[2]
for repo in ('rpg-table','rpg-gm-agents'):
    sys.path.insert(0,str(ROOT/repo))
pytest.importorskip('rpg_table.sources', reason='Sibling table repository is required')
pytest.importorskip('rpg_gm_agents.mcp_clients.tokens', reason='Sibling gm-agents repository is required')
pytestmark=pytest.mark.integration
from test_identity import setup, ORIGIN
from test_service_tokens import clock
from rpg_hub.core.accounts import Attempt, digest
from rpg_hub.identity.claims import verify_token
from rpg_table.sources import Sources
from rpg_gm_agents.mcp_clients.tokens import HubTokenProvider
import rpg_table.sources as table_sources
import rpg_gm_agents.mcp_clients.tokens as gm_tokens


def test_real_table_gm_providers_refresh_restart_over_36_minutes(setup,monkeypatch,tmp_path):
    app,user,cookie=setup
    grants={'rpg-characters':['characters:read'],'rpg-codex':['codex:read']}
    secrets={name:app.state.issuer.register_service(user.id,cookie,name,grants,{})
             for name in ('table','gm-agents')}
    secret_file=tmp_path/'table.secret'
    secret_file.touch(mode=0o600)
    secret_file.write_text(secrets['table'])
    initial,moment=clock(monkeypatch)
    tick=[0]
    monkeypatch.setattr(table_sources,'monotonic',lambda:tick[0])
    monkeypatch.setattr(gm_tokens,'time',SimpleNamespace(monotonic=lambda:tick[0]))
    settings=SimpleNamespace(hub_origin=ORIGIN,hub_secret_file=secret_file,development=False)
    records=[]
    class RealHubTransport(httpx.ASGITransport):
        async def handle_async_request(self,request):
            response=await super().handle_async_request(request)
            assert request.url.path=='/api/v1/auth/service-token'
            assert response.status_code==200
            records.append((tick[0],request.url.path))
            return response
    transport=RealHubTransport(app=app)
    async def run():
        async with httpx.AsyncClient(transport=transport) as client:
            table=Sources(settings,transports={'hub':transport})
            gm=HubTokenProvider(ORIGIN,'gm-agents',secrets['gm-agents'],client=client)
            prior={}
            for second in (0,1,269,270,284,285,570,855,900,1140,1425,1710,1995,2160):
                tick[0]=second
                moment[0]=initial+timedelta(seconds=second)
                if second==900:
                    table=Sources(settings,transports={'hub':transport})
                    gm=HubTokenProvider(ORIGIN,'gm-agents',secrets['gm-agents'],client=client)
                count=len(records)
                for audience,scopes in grants.items():
                    service=audience.removeprefix('rpg-')
                    tokens={'table':await table._token(service,'14-review'),
                            'gm-agents':await gm.token(audience,scopes)}
                    for name,token in tokens.items():
                        claims=verify_token(token,app.state.issuer.jwks(),issuer=ORIGIN,audience=audience)
                        assert claims['sub']=='service/'+name and claims['scope']==scopes
                        assert claims['exp']-claims['iat']==300
                        key=(name,audience)
                        if second in (1,269):assert prior[key]==token
                        if second==900:assert prior[key]!=token
                        if second==270:assert (prior[key]!=token)==(name=='gm-agents')
                        if second==285:assert (prior[key]!=token)==(name=='table')
                        prior[key]=token
                if second in (1,269):assert len(records)==count
                if second==900:assert len(records)==count+4
            assert len(records)>4
    asyncio.run(run())
    with Session(app.state.accounts.engine) as db:
        for name in ('table','gm-agents'):
            assert db.exec(select(func.count(Attempt.id)).where(
                Attempt.key_hash==digest('service-token:success:service:'+name))).one()>0
