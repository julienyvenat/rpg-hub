"""Actual token API, signed JWTs and persisted quotas, with controlled clock."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import logging
from time import time

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func
from sqlmodel import Session, select

from rpg_hub.api.app import create_app
from rpg_hub.core.accounts import Attempt, now
from rpg_hub.identity.issuer import SCOPES
from rpg_hub.identity.reference import verify_token
from test_identity import setup, ORIGIN


def request(client,secret,service='table',audience='rpg-hub',scopes=None):
    return client.post('/api/v1/auth/service-token',json={'service':service,'secret':secret,
        'audience':audience,'scopes':scopes or [audience.removeprefix('rpg-')+':read']})


def register(world,services=('table','gm-agents')):
    app,user,cookie=world
    grants={'rpg-'+name:[name+':read'] for name in SCOPES}
    return {service:app.state.issuer.register_service(user.id,cookie,service,grants,{}) for service in services}


def clock(monkeypatch):
    initial=now()
    moment=[initial]
    monkeypatch.setattr('rpg_hub.core.accounts.now',lambda:moment[0])
    initial_ts=time()
    monkeypatch.setattr('rpg_hub.identity.issuer.time',lambda:initial_ts+(moment[0]-initial).total_seconds())
    # JWT validation still uses wall time; the test validates future emissions
    # at their corresponding real issuer clock by controlling PyJWT's clock too.
    import jwt.api_jwt
    from datetime import datetime, timezone
    class Controlled(datetime):
        @classmethod
        def now(cls,tz=None):return moment[0]
    monkeypatch.setattr(jwt.api_jwt,'datetime',Controlled)
    return initial,moment


def test_two_services_seven_audiences_refresh_and_restart_for_36_minutes(setup,monkeypatch):
    app,*_=setup
    secrets=register(setup)
    initial,moment=clock(monkeypatch)
    events=set(range(0,2161,240))
    for window in (0,900,1800):
        events.update(window+offset for offset in (30,90,150,210))
    with TestClient(app,base_url=ORIGIN,client=('203.0.113.1',123)) as client:
        for second in sorted(events):
            moment[0]=initial+timedelta(seconds=second)
            for service,secret in secrets.items():
                for name in SCOPES:
                    audience='rpg-'+name
                    response=request(client,secret,service,audience)
                    assert response.status_code==200
                    claims=verify_token(response.json()['access_token'],app.state.issuer.jwks(),issuer=ORIGIN,audience=audience)
                    assert claims['sub']=='service/'+service and claims['scope']==[name+':read']
                    assert claims['aud']==audience and claims['token_use']=='service'
                    assert claims['exp']-claims['iat']==300 and response.json()['expires_in']==300
    assert (moment[0]-initial).total_seconds()>1800


def test_failed_secrets_never_lock_valid_credentials_and_failure_is_ip_scoped(setup,monkeypatch):
    app,user,cookie=setup
    secrets=register(setup)
    initial,moment=clock(monkeypatch)
    with TestClient(app,base_url=ORIGIN,client=('203.0.113.2',123)) as client:
        for _ in range(10):assert request(client,'x'*43).status_code==401
        response=request(client,'x'*43)
        assert response.status_code==429 and response.headers['Retry-After']=='900'
        # A wrong secret cannot consume the distinct authenticated budget.
        assert request(client,secrets['table']).status_code==200
        for _ in range(10):assert request(client,'x'*43,'gm-agents').status_code==401
        for _ in range(10):assert request(client,'x'*43,'media').status_code==401
        assert request(client,'x'*43,'unknown').status_code==429
        assert request(client,secrets['gm-agents'],'gm-agents').status_code==200
        moment[0]=initial+timedelta(seconds=899)
        response=request(client,'x'*43)
        assert response.status_code==429 and response.headers['Retry-After']=='1'
        moment[0]=initial+timedelta(seconds=900)
        assert request(client,'x'*43).status_code==401
    # Another origin has its own failure budget, including the same service.
    app2=create_app(app.state.settings)
    try:
        with TestClient(app2,base_url=ORIGIN,client=('203.0.113.3',123)) as client:
            assert request(client,'x'*43).status_code==401
            assert request(client,secrets['table']).status_code==200
    finally:app2.state.accounts.close()


def test_success_quota_is_persistent_atomic_and_has_exact_boundary(setup,monkeypatch):
    app,*_=setup
    secret=register(setup,('table',))['table']
    initial,moment=clock(monkeypatch)
    with TestClient(app,base_url=ORIGIN,client=('203.0.113.4',123)) as client:
        for _ in range(124):assert request(client,secret).status_code==200
        def call(_):return request(client,secret).status_code
        with ThreadPoolExecutor(max_workers=8) as pool:
            results=list(pool.map(call,range(8)))
        assert results.count(200)==4 and results.count(429)==4
    app2=create_app(app.state.settings)
    try:
        with TestClient(app2,base_url=ORIGIN,client=('203.0.113.5',123)) as client:
            # A new process object AND origin cannot bypass the service ceiling.
            response=request(client,secret)
            assert response.status_code==429 and response.headers['Retry-After']=='900'
            moment[0]=initial+timedelta(seconds=899)
            assert request(client,secret).headers['Retry-After']=='1'
            moment[0]=initial+timedelta(seconds=900)
            assert request(client,secret).status_code==200
            # Cleanup preserves the strict historical cutoff of unrelated
            # login/OAuth counters, while this emission window is half-open.
            moment[0]=initial+timedelta(seconds=901)
            assert request(client,secret).status_code==200
            with Session(app2.state.accounts.engine) as db:
                assert db.exec(select(func.count(Attempt.id)).where(Attempt.created_at<=initial)).one()==0
    finally:app2.state.accounts.close()


def test_invalid_scopes_revocation_and_no_secret_or_token_in_errors(setup,caplog):
    app,user,cookie=setup
    secret=register(setup,('table',))['table']
    caplog.set_level(logging.INFO)
    with TestClient(app,base_url=ORIGIN) as client:
        assert request(client,secret,scopes=['hub:admin']).status_code==403
        assert request(client,secret,scopes=['hub:read','hub:read']).status_code==403
        response=request(client,secret)
        assert response.status_code==200 and response.headers['Cache-Control']=='no-store'
        token=response.json()['access_token']
        app.state.issuer.revoke_service(user.id,cookie,'table')
        for service,candidate in [('table',secret),('unknown',secret),('table','z'*43)]:
            response=request(client,candidate,service)
            assert response.status_code==401 and secret not in response.text and token not in response.text
        assert secret not in caplog.text and token not in caplog.text


def test_success_ip_ceiling_bounds_cumulative_services_without_sharing_failures(setup):
    app,*_=setup
    services=('table','gm-agents','hub','codex','media')
    secrets=register(setup,services)
    with TestClient(app,base_url=ORIGIN,client=('203.0.113.6',123)) as client:
        for service in services[:4]:
            for _ in range(128):
                assert request(client,secrets[service],service).status_code==200
        response=request(client,secrets['media'],'media')
        assert response.status_code==429 and 1<=int(response.headers['Retry-After'])<=900
        # This is an authenticated-only ceiling: failed attempts remain bounded
        # separately and the failed call reveals no credential material.
        assert request(client,'x'*43,'media').status_code==401
    app2=create_app(app.state.settings)
    try:
        with TestClient(app2,base_url=ORIGIN,client=('203.0.113.7',123)) as client:
            assert request(client,secrets['media'],'media').status_code==200
    finally:app2.state.accounts.close()
