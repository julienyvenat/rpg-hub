import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
from time import time
from urllib.parse import parse_qs,urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session,select

from rpg_hub.api.app import create_app
from rpg_hub.config import Settings
from rpg_hub.core.accounts import AccountError
from rpg_hub.identity.issuer import SSOCode,SigningKey,ServiceClient
from rpg_hub.identity.claims import InvalidIdentity,verify_token

ORIGIN='https://hub.test'
PASSWORD='A-private-long-password'


@pytest.fixture
def setup(tmp_path):
    app=create_app(Settings(tmp_path,'sqlite:///'+str(tmp_path/'hub.sqlite'),origin=ORIGIN))
    user=app.state.accounts.bootstrap('admin',PASSWORD)
    issuer=app.state.issuer
    issuer.rotate()
    _,cookie=app.state.accounts.login('admin',PASSWORD,'local')
    yield app,user,cookie
    app.state.accounts.close()


def verify(app,token,audience):
    return verify_token(token,app.state.issuer.jwks(),issuer=ORIGIN,audience=audience)


def test_rotation_production_claims_private_files(setup):
    app,user,cookie=setup
    old=app.state.issuer.user_token(cookie,'rpg-characters')['access_token']
    claims=verify(app,old,'rpg-characters')
    assert claims['sub']==user.id and claims['token_use']=='user'
    assert claims['exp']-claims['iat']==900 and claims['campaigns']=={}
    assert 'hub:admin' not in claims['scope']
    app.state.issuer.rotate()
    assert verify(app,old,'rpg-characters')==claims
    assert len(app.state.issuer.jwks()['keys'])==2
    public=app.state.issuer.jwks()
    assert all(not set(k)&{'d','p','q','dp','dq','qi'} for k in public['keys'])
    assert all(path.stat().st_mode&0o777==0o600 for path in app.state.issuer.key_dir.glob('*.pem'))
    with Session(app.state.accounts.engine) as session:
        record=session.exec(select(SigningKey).where(SigningKey.active==False)).one()
        record.retired_at=time()-1201;session.add(record);session.commit()
    with pytest.raises(InvalidIdentity):
        verify(app,old,'rpg-characters')


def test_machine_grants_non_impersonation_and_revocation(setup):
    app,user,cookie=setup
    issuer=app.state.issuer
    secret=issuer.register_service(user.id,cookie,'media',{'rpg-hub':['hub:membership']},{'campaign/demo':'gm'},True)
    token=issuer.service_token('media',secret,'rpg-hub',['hub:membership'])['access_token']
    claims=verify(app,token,'rpg-hub')
    assert claims['sub']=='service/media' and claims['roles']==['service'] and claims['exp']-claims['iat']==300
    for args in [('bad-secret','rpg-hub',['hub:membership']), (secret,'rpg-hub',['hub:admin']), (secret,'rpg-characters',['characters:read'])]:
        with pytest.raises(AccountError):
            issuer.service_token('media',*args)
    with Session(app.state.accounts.engine) as session:
        client=session.get(ServiceClient,'media');client.active=False;session.add(client);session.commit()
    with pytest.raises(AccountError):
        issuer.service_token('media',secret,'rpg-hub',['hub:membership'])


def sso(setup):
    app,user,cookie=setup
    issuer=app.state.issuer
    redirect='https://characters.test/auth/callback'
    issuer.register_ui(user.id,cookie,'characters',redirect)
    verifier='x'*64
    challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
    code=issuer.authorize(cookie,'characters',redirect,challenge)
    return issuer,redirect,verifier,code


def test_characters_grant_scope_requires_current_gm_membership(setup):
    app, gm, gm_cookie = setup
    accounts, campaigns, issuer = app.state.accounts, app.state.campaigns, app.state.issuer
    player = accounts.register('player', PASSWORD, accounts.invite(gm.id))
    _, player_cookie = accounts.login('player', PASSWORD, 'local')
    actor = {'sub': gm.id, 'token_use': 'user', 'scope': ['hub:read', 'hub:write'], 'campaigns': {}}
    created = campaigns.create(actor, {'en': 'Grant scope'}, 'codex:universe/demo',
                               'dnd5e-srd-5.2.1', 'human')
    campaigns.accept({**actor, 'sub': player.id}, campaigns.invite(actor, created.id))

    gm_claims = verify(app, issuer.user_token(gm_cookie, 'rpg-characters')['access_token'], 'rpg-characters')
    player_claims = verify(app, issuer.user_token(player_cookie, 'rpg-characters')['access_token'], 'rpg-characters')
    assert 'characters:grant' in gm_claims['scope']
    assert 'characters:grant' not in player_claims['scope']

    redirect = 'https://characters.test/auth/callback'
    issuer.register_ui(gm.id, gm_cookie, 'characters', redirect)
    verifier = 'x' * 64
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
    for cookie, expected in ((gm_cookie, True), (player_cookie, False)):
        code = issuer.authorize(cookie, 'characters', redirect, challenge)
        claims = verify(app, issuer.exchange(code, 'characters', redirect, verifier)['access_token'],
                        'rpg-characters')
        assert ('characters:grant' in claims['scope']) is expected

    secret = issuer.register_service(gm.id, gm_cookie, 'gm-agents',
        {'rpg-characters': ['characters:grant']}, {created.id: 'gm'})
    machine = verify(app, issuer.service_token('gm-agents', secret, 'rpg-characters',
                                              ['characters:grant'])['access_token'], 'rpg-characters')
    assert machine['sub'] == 'service/gm-agents' and machine['campaigns'][created.id] == 'gm'
    with pytest.raises(AccountError) as rejected:
        issuer.register_service(gm.id, gm_cookie, 'table',
            {'rpg-characters': ['characters:grant']}, {created.id: 'gm'})
    assert rejected.value.code == 'invalid_grants'


def test_pkce_single_use_replay_concurrency(setup):
    issuer,redirect,verifier,code=sso(setup)
    with pytest.raises(AccountError):
        issuer.exchange(code,'characters',redirect,'wrong-verifier'*4)
    def redeem(_):
        try:return issuer.exchange(code,'characters',redirect,verifier)
        except AccountError as exc:return exc.code
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(redeem,[1,2]))
    assert sum(isinstance(x,dict) for x in results)==1
    assert results.count('invalid_grant')==1
    verify(setup[0],next(x for x in results if isinstance(x,dict))['access_token'],'rpg-characters')


def test_sso_expiry_logout_and_redirect_binding(setup):
    issuer,redirect,verifier,code=sso(setup)
    for client,uri in [('codex',redirect),('characters',redirect+'/evil')]:
        with pytest.raises(AccountError):issuer.exchange(code,client,uri,verifier)
    with Session(issuer.accounts.engine) as session:
        record=session.exec(select(SSOCode)).one();record.expires=time()-1;session.add(record);session.commit()
    with pytest.raises(AccountError):issuer.exchange(code,'characters',redirect,verifier)
    app,user,cookie=setup
    code=issuer.authorize(cookie,'characters',redirect,base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('='))
    issuer.accounts.logout(cookie)
    with pytest.raises(AccountError):issuer.exchange(code,'characters',redirect,verifier)


def test_routes_csrf_no_browser_secrets_and_public_jwks(setup):
    app,user,cookie=setup
    with TestClient(app,base_url=ORIGIN) as client:
        response=client.get('/.well-known/jwks.json')
        assert response.status_code==200 and 'private' not in response.text
        login=client.post('/api/v1/auth/login',headers={'Origin':ORIGIN},json={'username':'admin','password':PASSWORD})
        headers={'Origin':ORIGIN,'X-CSRF-Token':login.json()['csrf_token']}
        assert client.post('/api/v1/auth/token',json={'audience':'rpg-media'}).status_code==403
        result=client.post('/api/v1/auth/token',headers=headers,json={'audience':'rpg-media'})
        assert result.status_code==200 and result.headers['Cache-Control']=='no-store'
        verify(app,result.json()['access_token'],'rpg-media')
        response=client.post('/api/v1/auth/service-token',headers={'Origin':ORIGIN},json={'service':'media','secret':'x'*43,'audience':'rpg-hub','scopes':['hub:membership']})
        assert response.status_code==403
        assert client.post('/api/v1/auth/token',headers=headers,json={'audience':'rpg-media','sub':'user/other'}).status_code==422


def test_no_implicit_keys_or_untrusted_ui_registration(tmp_path):
    app=create_app(Settings(tmp_path,'sqlite:///'+str(tmp_path/'hub.sqlite'),origin=ORIGIN))
    try:
        assert app.state.issuer.jwks()=={'keys':[]}
        user=app.state.accounts.bootstrap('admin',PASSWORD)
        _,cookie=app.state.accounts.login('admin',PASSWORD,'local')
        with pytest.raises(AccountError) as exc:app.state.issuer.user_token(cookie,'rpg-media')
        assert exc.value.status==503
        for redirect in ['http://unsafe.test/callback','https://u:p@test/callback','https://test/callback?evil=x','https://*.test/callback','https://test;unsafe/callback','https://test:bad/callback','https://test/line break']:
            with pytest.raises(AccountError):app.state.issuer.register_ui(user.id,cookie,'characters',redirect)
    finally:app.state.accounts.close()


def test_automatic_registered_client_authorization_and_legacy_post_roundtrip(setup):
    app,user,cookie=setup
    issuer,redirect,verifier,_=sso(setup)
    challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
    with TestClient(app,base_url=ORIGIN) as client:
        login=client.post('/api/v1/auth/login',headers={'Origin':ORIGIN},json={'username':'admin','password':PASSWORD})
        params={'client_id':'characters','redirect_uri':redirect,'code_challenge':challenge,
                'code_challenge_method':'S256','state':'s'*43}
        with Session(app.state.accounts.engine) as session:before=len(session.exec(select(SSOCode)).all())
        response=client.get('/oauth/authorize',params=params,follow_redirects=False)
        assert response.status_code==303 and response.headers['Location'].startswith(redirect+'?')
        assert response.headers['Referrer-Policy']=='no-referrer'
        with Session(app.state.accounts.engine) as session:assert len(session.exec(select(SSOCode)).all())==before+1
        response=client.post('/oauth/authorize/confirm',headers={'Origin':ORIGIN},data=params|{'csrf_token':login.json()['csrf_token']},follow_redirects=False)
        assert response.status_code==303 and response.headers['Referrer-Policy']=='no-referrer'
        query=parse_qs(urlsplit(response.headers['Location']).query)
        assert query['state']==['s'*43] and 'access_token' not in response.headers['Location']
        response=client.post('/oauth/token',json={'client_id':'characters','redirect_uri':redirect,'code':query['code'][0],'code_verifier':verifier})
        assert response.status_code==200
        verify(app,response.json()['access_token'],'rpg-characters')


def test_anonymous_sso_redirects_to_local_login_without_issuing_code(setup):
    app, user, cookie = setup
    issuer, redirect, verifier, _ = sso(setup)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
    params = {'client_id': 'characters', 'redirect_uri': redirect, 'code_challenge': challenge,
              'code_challenge_method': 'S256', 'state': 's'*43}
    with TestClient(app, base_url=ORIGIN) as client:
        with Session(app.state.accounts.engine) as db: before = len(db.exec(select(SSOCode)).all())
        response = client.get('/oauth/authorize', params=params, follow_redirects=False)
        assert response.status_code == 303
        login = urlsplit(response.headers['Location'])
        assert login.path == '/login' and not login.netloc
        target = parse_qs(login.query)['next'][0]
        assert urlsplit(target).path == '/oauth/authorize'
        assert parse_qs(urlsplit(target).query) == {k: [v] for k, v in params.items()}
        with Session(app.state.accounts.engine) as db: assert len(db.exec(select(SSOCode)).all()) == before
        assert client.get('/oauth/authorize', params=params | {'redirect_uri': 'https://evil.test/callback'}, follow_redirects=False).status_code == 403
        assert client.get('/oauth/authorize', params=params | {'code_challenge': '<'*43}, follow_redirects=False).status_code == 422


def test_published_jwks_is_accepted_whole_by_rpg_kit_jwks(setup):
    """The hub stays a valid JWKS source for rpg-kit consumers, including during a rotation."""
    import httpx
    from rpg_kit.jwks import JwksCache
    app,user,cookie=setup
    old=app.state.issuer.user_token(cookie,'rpg-characters')['access_token']
    app.state.issuer.rotate()
    new=app.state.issuer.user_token(cookie,'rpg-characters')['access_token']
    with TestClient(app,base_url=ORIGIN) as client:
        published=client.get('/.well-known/jwks.json')
        assert published.status_code==200
        def upstream(request):
            assert str(request.url)==ORIGIN+'/.well-known/jwks.json'
            response=client.get('/.well-known/jwks.json')
            return httpx.Response(response.status_code,content=response.content,headers={'content-type':'application/json'})
        cache=JwksCache(ORIGIN+'/.well-known/jwks.json',transport=httpx.MockTransport(upstream))
        assert cache.verify(old,issuer=ORIGIN,audience='rpg-characters')['sub']==user.id
        assert cache.verify(new,issuer=ORIGIN,audience='rpg-characters')['sub']==user.id
    keys=published.json()['keys']
    kids=[k['kid'] for k in keys]
    assert len(keys)==2 and all(isinstance(kid,str) for kid in kids) and len(set(kids))==len(kids)
    assert not any({'d','p','q','dp','dq','qi','oth','k'}&set(k) for k in keys)
    assert all(k['kty']=='RSA' and k['alg']=='RS256' and k['use']=='sig' for k in keys)


def test_signing_key_read_by_rpg_kit_refuses_unsafe_directory(setup):
    app,user,cookie=setup
    key_dir=app.state.issuer.key_dir
    assert app.state.issuer.user_token(cookie,'rpg-characters')['access_token']
    key_dir.chmod(0o770)
    try:
        with pytest.raises(AccountError) as refused:
            app.state.issuer.user_token(cookie,'rpg-characters')
        assert (refused.value.code,refused.value.status)==('issuer_unavailable',503)
    finally:
        key_dir.chmod(0o700)
    assert app.state.issuer.user_token(cookie,'rpg-characters')['access_token']


def test_the_signing_key_is_parsed_once_but_still_read_and_checked_at_every_signature(setup, monkeypatch):
    """YVE-512 : analyser la clé RSA coûte ~60 ms, signer ~1 ms ; elle l'était à chaque jeton (3 à 4 par ouverture de
    table). Le fichier reste relu et contrôlé à chaque signature ; seule la clé analysée est gardée, par contenu."""
    from cryptography.hazmat.primitives import serialization
    import rpg_hub.identity.issuer as issuer_module
    app,user,cookie=setup
    parsed,original=[],serialization.load_pem_private_key
    def counted(*args,**kwargs):
        parsed.append(1)
        return original(*args,**kwargs)
    monkeypatch.setattr(issuer_module.serialization,'load_pem_private_key',counted)
    reads,read=[],issuer_module.private_bytes
    monkeypatch.setattr(issuer_module,'private_bytes',lambda path:reads.append(path) or read(path))
    tokens=[app.state.issuer.user_token(cookie,'rpg-characters')['access_token'] for _ in range(3)]
    assert len(parsed)<=1 and len(reads)==3
    assert all(verify(app,token,'rpg-characters')['sub']==user.id for token in tokens)
    app.state.issuer.rotate()  # nouvelle clé : analysée à son tour, et c'est elle qui signe
    rotated=app.state.issuer.user_token(cookie,'rpg-characters')['access_token']
    assert len(parsed)<=2
    import jwt
    assert jwt.get_unverified_header(rotated)['kid']!=jwt.get_unverified_header(tokens[0])['kid']
    assert verify(app,rotated,'rpg-characters')['sub']==user.id


def test_presence_claims_are_checked_on_top_of_rpg_kit(setup):
    from rpg_hub.identity.claims import validate_claims
    app,user,cookie=setup
    claims=verify(app,app.state.issuer.user_token(cookie,'rpg-hub')['access_token'],'rpg-hub')
    validate_claims(claims)
    presence={'purpose':'table_presence','session_ref':'session/'+'0'*8+'-0000-4000-8000-'+'0'*12,
              'browser_ref':'a'*64,'scope':['hub:state']}
    validate_claims(claims|presence)
    for bad in ({'purpose':'other'},{'session_ref':'session/not-a-uuid'},{'session_ref':None},
                {'browser_ref':'A'*64},{'character_ref':'codex:character/x'},{'scope':['hub:read']}):
        with pytest.raises(InvalidIdentity):
            validate_claims(claims|presence|bad)
    with pytest.raises(InvalidIdentity):
        validate_claims(claims|{'browser_ref':'a'*64})


def test_codex_prepare_scope_is_service_only(setup):
    """Préparation du scénario : codex:prepare ne va qu'au compte de service de l'agent, jamais à un humain ni au Studio."""
    app, admin, cookie = setup
    issuer = app.state.issuer
    human = verify(app, issuer.user_token(cookie, 'rpg-codex')['access_token'], 'rpg-codex')
    assert 'codex:write' in human['scope'] and 'codex:prepare' not in human['scope']
    redirect = 'https://codex.test/auth/callback'
    issuer.register_ui(admin.id, cookie, 'codex', redirect)
    verifier = 'v' * 64
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
    code = issuer.authorize(cookie, 'codex', redirect, challenge)
    studio = verify(app, issuer.exchange(code, 'codex', redirect, verifier)['access_token'], 'rpg-codex')
    assert 'codex:prepare' not in studio['scope']
    secret = issuer.register_service(admin.id, cookie, 'gm-agents', {'rpg-codex': ['codex:read', 'codex:prepare']}, {})
    machine = verify(app, issuer.service_token('gm-agents', secret, 'rpg-codex', ['codex:prepare'])['access_token'],
                     'rpg-codex')
    assert machine['token_use'] == 'service' and machine['scope'] == ['codex:prepare']


def test_media_prepare_scope_is_service_only(setup):
    """Médias de préparation (rpg-media, hors campagne) : media:prepare ne va qu'aux comptes de service."""
    app, admin, cookie = setup
    issuer = app.state.issuer
    human = verify(app, issuer.user_token(cookie, 'rpg-media')['access_token'], 'rpg-media')
    assert 'media:generate' in human['scope'] and 'media:prepare' not in human['scope']
    secret = issuer.register_service(admin.id, cookie, 'codex', {'rpg-media': ['media:read', 'media:prepare']}, {})
    machine = verify(app, issuer.service_token('codex', secret, 'rpg-media', ['media:read', 'media:prepare'])['access_token'],
                     'rpg-media')
    assert machine['token_use'] == 'service' and machine['scope'] == ['media:read', 'media:prepare']
