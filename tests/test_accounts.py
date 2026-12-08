from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import json

from fastapi.testclient import TestClient
import pytest
from sqlmodel import Session, select

from rpg_hub.api.app import create_app
from rpg_hub.config import Settings
from rpg_hub.core.accounts import AccountError, AccountInvitation, BrowserSession, PasswordReset, User, digest, now
from rpg_hub.core.observability import JsonFormatter

PASSWORD="A-long-private-password"
ORIGIN="https://hub.test"


@pytest.fixture
def app(tmp_path):
    value=create_app(Settings(tmp_path,"sqlite:///"+str(tmp_path/"hub.sqlite"),origin=ORIGIN))
    yield value
    value.state.accounts.close()


@pytest.fixture
def client(app):
    with TestClient(app,base_url=ORIGIN) as value:
        yield value


def admin(app):
    return app.state.accounts.bootstrap("admin",PASSWORD)


def login(client,name="admin",password=PASSWORD):
    return client.post("/api/v1/auth/login",headers={"Origin":ORIGIN},json={"username":name,"password":password})


def test_login_cookie_csrf_logout_and_no_secrets(client,app):
    admin(app)
    response=login(client)
    assert response.status_code==200
    assert response.headers["cache-control"]=="no-store"
    cookie=response.headers["set-cookie"]
    assert cookie.startswith("__Host-rpg-session=") and "HttpOnly" in cookie and "Secure" in cookie and "Path=/" in cookie and "Domain=" not in cookie
    csrf=response.json()["csrf_token"]
    me=client.get("/api/v1/auth/me")
    assert me.status_code==200 and me.json()["csrf_token"]==csrf
    assert "password" not in me.text and "hash" not in me.text
    assert client.post("/api/v1/auth/logout",headers={"Origin":ORIGIN}).status_code==403
    assert client.post("/api/v1/auth/logout",headers={"Origin":"https://evil.test","X-CSRF-Token":csrf}).status_code==403
    assert client.post("/api/v1/auth/logout",headers={"Origin":ORIGIN,"X-CSRF-Token":csrf}).status_code==200
    assert client.get("/api/v1/auth/me").status_code==401
    with Session(app.state.accounts.engine) as session:
        browser=session.exec(select(BrowserSession)).one()
        assert browser.revoked and len(browser.token_hash)==64 and len(browser.csrf_hash)==64


def test_invitation_and_admin_rights(client,app):
    administrator=admin(app)
    assert client.post("/api/v1/auth/register",headers={"Origin":ORIGIN},json={"username":"alice","password":PASSWORD}).status_code==403
    csrf=login(client).json()["csrf_token"]
    invite=client.post("/api/v1/admin/account-invitations",headers={"Origin":ORIGIN,"X-CSRF-Token":csrf})
    assert invite.status_code==201 and invite.headers["cache-control"]=="no-store"
    token=invite.json()["token"]
    with Session(app.state.accounts.engine) as session:
        stored=session.get(AccountInvitation,digest(token))
        assert stored and stored.creator_id==administrator.id and token not in stored.model_dump_json()
    response=client.post("/api/v1/auth/register",headers={"Origin":ORIGIN},json={"username":" ALICE ","password":PASSWORD,"invitation":token})
    assert response.status_code==201 and response.json()["username"]=="alice"
    assert client.post("/api/v1/auth/register",headers={"Origin":ORIGIN},json={"username":"bob","password":PASSWORD,"invitation":token}).status_code==403
    csrf=login(client,"alice").json()["csrf_token"]
    assert client.post("/api/v1/admin/account-invitations",headers={"Origin":ORIGIN,"X-CSRF-Token":csrf}).status_code==403
    with Session(app.state.accounts.engine) as session:
        alice=session.exec(select(User).where(User.username=="alice")).one()
        assert alice.password_hash.startswith("$argon2id$") and alice.global_role=="user" and PASSWORD not in alice.password_hash


def test_single_use_invitation_under_concurrency(app):
    accounts=app.state.accounts
    token=accounts.invite(admin(app).id)
    def register(name):
        try:
            return accounts.register(name,PASSWORD,token).id
        except AccountError as exc:
            return exc.code
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(register,["alice","bob"]))
    assert results.count("invitation_invalid")==1
    with Session(accounts.engine) as session:
        assert len(session.exec(select(User)).all())==2


def test_reset_single_use_revokes_sessions_and_replaces_password(client,app):
    user=admin(app)
    csrf=login(client).json()["csrf_token"]
    token=client.post("/api/v1/admin/password-resets",headers={"Origin":ORIGIN,"X-CSRF-Token":csrf},json={"user_id":user.id}).json()["token"]
    new_password="New-private-long-password"
    def reset(_):
        try:
            app.state.accounts.reset(token,new_password,"127.0.0.1")
            return "ok"
        except AccountError as exc:
            return exc.code
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(reset,range(2)))
    assert sorted(results)==["ok","reset_invalid"]
    assert client.get("/api/v1/auth/me").status_code==401
    assert login(client,password=PASSWORD).status_code==401
    assert login(client,password=new_password).status_code==200
    with Session(app.state.accounts.engine) as session:
        record=session.get(PasswordReset,digest(token))
        assert record.used_at is not None and token not in record.model_dump_json()


def test_new_reset_invalidates_old_and_expired_invitation_refused(app):
    accounts=app.state.accounts
    user=admin(app)
    old=accounts.reset_token(user.id,user.id)
    latest=accounts.reset_token(user.id,user.id)
    with pytest.raises(AccountError,match="reset_invalid"):
        accounts.reset(old,"A-new-long-password","127.0.0.1")
    accounts.reset(latest,"A-new-long-password","127.0.0.1")
    token=accounts.invite(user.id)
    with Session(accounts.engine) as session:
        invite=session.get(AccountInvitation,digest(token))
        invite.expires_at=now()-timedelta(seconds=1)
        session.add(invite)
        session.commit()
    with pytest.raises(AccountError,match="invitation_invalid"):
        accounts.register("alice",PASSWORD,token)


def test_rate_limit_persists_and_is_atomic(app):
    accounts=app.state.accounts
    def attempt(_):
        try:
            accounts.throttle("login","alice","127.0.0.1")
            return "ok"
        except AccountError as exc:
            return exc.code
    with ThreadPoolExecutor(max_workers=4) as pool:
        results=list(pool.map(attempt,range(14)))
    assert results.count("ok")==10 and results.count("rate_limited")==4
    with pytest.raises(AccountError,match="rate_limited"):
        accounts.login("alice",PASSWORD,"127.0.0.2")
    # Username limit is independent of a changed IP; other usernames have their own allowance.
    accounts.throttle("login","bob","127.0.0.2")


def test_invalid_login_reset_requests_validation_and_error_correlation(client,app):
    admin(app)
    assert login(client,"missing").status_code==401
    incorrect=login(client,password="Incorrect-private-password").json()["error"]
    assert incorrect["code"]=="unauthorized" and incorrect["details"]==[{"code":"invalid_credentials"}]
    known=client.post("/api/v1/auth/reset-requests",headers={"Origin":ORIGIN},json={"username":"admin"})
    unknown=client.post("/api/v1/auth/reset-requests",headers={"Origin":ORIGIN},json={"username":"missing"})
    assert known.status_code==unknown.status_code==202 and known.json()==unknown.json()
    response=client.post("/api/v1/auth/login",headers={"Origin":ORIGIN,"X-Request-ID":"21b3acb1-e015-439f-8f07-55c7c90fdf4a"},json={"username":"admin","password":"SECRET"})
    assert response.status_code==422 and response.json()["error"]["code"]=="validation_error" and "SECRET" not in response.text
    assert response.json()["request_id"]==response.headers["x-request-id"]
    assert client.get("/missing").json()["error"]["code"]=="not_found"
    health=client.get("/healthz").json()
    assert health["status"]=="ok" and health["service"]=="rpg-hub" and health["dependencies"]["database"]["status"]=="ok"
    assert "/api/v1/auth/login" in client.get("/api/openapi.json").json()["paths"]


def test_inactive_and_expired_sessions_rejected(client,app):
    user=admin(app)
    login(client)
    with Session(app.state.accounts.engine) as session:
        stored=session.get(User,user.id)
        stored.active=False
        session.add(stored)
        session.commit()
    assert client.get("/api/v1/auth/me").status_code==401
    assert login(client).status_code==401
    with Session(app.state.accounts.engine) as session:
        stored=session.get(User,user.id)
        stored.active=True
        session.add(stored)
        for browser in session.exec(select(BrowserSession)).all():
            browser.expires_at=now()-timedelta(seconds=1)
            session.add(browser)
        session.commit()
    assert client.get("/api/v1/auth/me").status_code==401


def test_configuration_and_json_log_redaction():
    import logging
    from pathlib import Path
    with pytest.raises(ValueError):
        Settings(Path("unused"),"sqlite:///unused",origin="http://hub.test")
    dev=Settings(Path("unused"),"sqlite:///unused",origin="http://127.0.0.1:8000",development=True)
    assert dev.cookie_name=="rpg-dev-session"
    record=logging.LogRecord("httpx",logging.ERROR,"",1,"PRIVATE_TOKEN",(),None)
    output=JsonFormatter().format(record)
    assert "PRIVATE_TOKEN" not in output and json.loads(output)["message"]=="Library event"
    assert json.loads(output)["service"]=="rpg-hub"


def test_cli_serve_config_and_revoked_admin_transaction(app,monkeypatch):
    import sys
    import uvicorn
    import rpg_hub.api.app as api
    import rpg_hub.core.observability as observability
    from rpg_hub.cli import main
    administrator=admin(app)
    _,cookie=app.state.accounts.login("admin",PASSWORD,"127.0.0.1")
    app.state.accounts.logout(cookie)
    for operation in (lambda:app.state.accounts.invite(administrator.id,cookie=cookie),
                      lambda:app.state.accounts.reset_token(administrator.id,administrator.id,cookie=cookie)):
        with pytest.raises(AccountError,match="unauthorized"):
            operation()
    captured=[]
    monkeypatch.setattr(api,"create_app",lambda:app)
    monkeypatch.setattr(observability,"configure_logging",lambda:None)
    monkeypatch.setattr(uvicorn,"run",lambda *args,**kwargs:captured.append((args,kwargs)))
    monkeypatch.setattr(sys,"argv",["rpg-hub","serve","--port","8123"])
    main()
    assert captured[0][0]==(app,)
    assert captured[0][1]["port"]==8123 and captured[0][1]["proxy_headers"] is False and captured[0][1]["access_log"] is False


@pytest.mark.parametrize("username,password",[("admin","SECRET"),("admin","SECRET"*30),("invalid/user","SECRET-long-password")])
def test_bootstrap_validation_never_prints_password(app,monkeypatch,capsys,username,password):
    import sys
    import rpg_hub.api.app as api
    import rpg_hub.cli as cli
    monkeypatch.setattr(api,"create_app",lambda *args:app)
    monkeypatch.setattr(sys,"argv",["rpg-hub","bootstrap-admin"])
    monkeypatch.setattr(sys.stdin,"isatty",lambda:True)
    monkeypatch.setattr(sys.stderr,"isatty",lambda:True)
    monkeypatch.setattr("builtins.input",lambda *args:username)
    monkeypatch.setattr(cli,"getpass",lambda *args:password)
    with pytest.raises(SystemExit) as caught:
        cli.main()
    captured=capsys.readouterr()
    assert "SECRET" not in str(caught.value)+captured.out+captured.err
    assert str(caught.value)=="Admin creation failed: check account input and configuration"
    assert caught.value.__suppress_context__


def test_bootstrap_without_private_terminal_rejected(monkeypatch):
    import sys
    from rpg_hub.cli import main
    monkeypatch.setattr(sys,"argv",["rpg-hub","bootstrap-admin"])
    monkeypatch.setattr(sys.stdin,"isatty",lambda:False)
    with pytest.raises(SystemExit,match="private interactive terminal"):
        main()
