from contextlib import asynccontextmanager
import hmac
import logging
import os
import re
import threading
import time
import unicodedata
from uuid import UUID, uuid4
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, text
from sqlmodel import Session, select
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse
from starlette.routing import Match

from rpg_hub.config import Settings
from rpg_hub.core.accounts import AccountError, Accounts, csrf, utc
from rpg_hub.core.sessions import GameSession, SessionParticipant
from rpg_hub.core.observability import CONTEXT, LOGGER, RING, STARTED_AT, begin, propagate_request_id

HTTP_CODES={400:"bad_request",401:"unauthorized",403:"forbidden",404:"not_found",
            409:"conflict",422:"validation_error",429:"rate_limited",500:"internal_error",503:"service_unavailable"}


def normalize_username(value):
    value=unicodedata.normalize("NFKC",value).strip().casefold()
    if not re.fullmatch(r"[a-z0-9_.-]{3,64}",value):
        raise ValueError("Invalid username")
    return value


class Input(BaseModel):
    model_config=ConfigDict(extra="forbid")


class Credentials(Input):
    username: str = Field(max_length=128)
    password: str = Field(min_length=12,max_length=128)
    _username=field_validator("username")(normalize_username)


class Registration(Credentials):
    invitation: str | None = Field(default=None,min_length=20,max_length=128)


class Reset(Input):
    token: str = Field(min_length=20,max_length=128)
    password: str = Field(min_length=12,max_length=128)


class ResetRequest(Input):
    username: str = Field(max_length=128)
    _username=field_validator("username")(normalize_username)


class AdminReset(Input):
    user_id: str = Field(pattern=r"^user/[0-9a-f-]{36}$")


def user_view(user):
    return {"id":user.id,"username":user.username,"role":user.global_role}


def create_app(settings=None,*,dependencies=None,platform=None,provider_transport=None,sante_transport=None):
    settings=settings or Settings.from_env()
    propagate_request_id()
    settings.data_dir.mkdir(parents=True,exist_ok=True)
    if settings.data_dir.is_symlink():
        raise ValueError("Invalid hub data directory")
    accounts=Accounts(settings.database_url,registration=settings.registration,invitations=settings.invitations_enabled)
    @asynccontextmanager
    async def lifespan(app):
        if not settings.development and not settings.trusted_proxies:
            logging.getLogger("rpg.hub").warning("HUB_TRUSTED_PROXIES is empty: without trusted proxies, per-IP limits are global behind a reverse proxy")
        if settings.demo_prepare:
            app.state.demo.prepare_later(retry=True)  # jamais bloquant : le hub démarre même codex arrêté
        try:
            async with app.state.mcp_app.router.lifespan_context(app.state.mcp_app):
                yield
        finally:
            app.state.demo.stop()
            accounts.close()
    app=FastAPI(title="RPG Hub",version="0.1.0",docs_url="/api/docs",openapi_url="/api/openapi.json",lifespan=lifespan)
    app.state.accounts=accounts
    app.state.settings=settings

    def error(request,code,status,headers=None,details=None):
        return JSONResponse({"error":{"code":code,"message":code,"details":details or []},"request_id":request.state.request_id},status_code=status,headers=headers)

    def invalid_query(request):
        if not request.url.path.startswith('/api/v1/') or not request.query_params:
            return False
        for route in app.routes:
            if isinstance(route,APIRoute) and route.matches(request.scope)[0]==Match.FULL:
                pending=[route.dependant]
                allowed=set()
                while pending:
                    dependency=pending.pop()
                    allowed.update(field.alias for field in dependency.query_params)
                    pending.extend(dependency.dependencies)
                return any(key not in allowed or len(request.query_params.getlist(key))!=1 for key in request.query_params)
        return False

    @app.middleware("http")
    async def correlate(request,call_next):
        value=request.headers.get("X-Request-ID","")
        try:
            ident=str(UUID(value))
        except ValueError:
            ident=str(uuid4())
        request.state.request_id=ident
        context_token=begin(ident)
        start=time.monotonic()
        try:
            try:
                response=error(request,'validation_error',422) if invalid_query(request) else await call_next(request)
            except Exception:
                response=error(request,"internal_error",500)
            response.headers["X-Request-ID"]=ident
            if request.url.path!="/.well-known/jwks.json":
                response.headers["Cache-Control"]="no-store"
            LOGGER.info("http_request",extra={"event":"http_request","request_id":ident,"health_probe":request.url.path.startswith("/healthz"),
                "method":request.method,"status":response.status_code,"duration_ms":round((time.monotonic()-start)*1000,2)})
        finally:
            CONTEXT.reset(context_token)
        return response

    def navigation(request):
        """Page ouverte par une personne (lien, redirection SSO) et non appel d'API : elle ne voit jamais le JSON brut (YVE-544)."""
        return (request.method=="GET" and "text/html" in request.headers.get("accept","")
                and not request.url.path.startswith("/api/"))

    def error_page(request,status,code=None):
        from html import escape
        from rpg_hub.identity.claude_routes import page
        home='<a class="button" href="/dashboard">Retour à l’accueil</a>'
        session=str(request.query_params.get("session_ref","")).removeprefix("session/")
        if code=="lobby_closed":
            try:
                journal='<a class="button primary" href="/sessions/'+str(UUID(session))+'/journal">Lire le journal</a>'
            except ValueError:
                journal=''
            response=page("La partie est terminée",'<h1>La partie est terminée</h1><p>L’hôte a clos cette séance. Le journal '
                          'reste consultable.</p><p>'+journal+home+'</p>')
        else:
            response=page("Page indisponible",'<h1>Cette page n’a pas pu s’ouvrir</h1><p>Le lien a peut-être expiré. '
                          'Revenez à l’accueil pour retrouver vos parties.</p><p>'+home+'</p><p><small>Référence : '
                          +escape(str(request.state.request_id))+'</small></p>')
        response.status_code=status
        return response

    @app.exception_handler(AccountError)
    async def account_error(request,exc):
        if navigation(request) and exc.status!=429:
            return error_page(request,exc.status,exc.code)
        headers={"Retry-After":str(exc.retry_after or 900)} if exc.status==429 else {"WWW-Authenticate":"Bearer"} if exc.status==401 else None
        code=HTTP_CODES.get(exc.status,"bad_request")
        details=[{"code":exc.code,**(exc.detail or {})}] if exc.code!=code else []
        return error(request,code,exc.status,headers,details)

    @app.exception_handler(RequestValidationError)
    async def invalid(request,exc):
        if navigation(request):
            return error_page(request,422)
        return error(request,"validation_error",422)

    @app.exception_handler(HTTPException)
    async def http_error(request,exc):
        if navigation(request) and exc.status_code!=429:
            return error_page(request,exc.status_code)
        return error(request,HTTP_CODES.get(exc.status_code,"bad_request"),exc.status_code,exc.headers)

    def origin(request:Request):
        if request.headers.get("Origin")!=settings.origin:
            raise AccountError("origin_invalid",403)

    def current(request:Request):
        return accounts.authenticate(request.cookies.get(settings.cookie_name))[0]

    def mutation(request:Request, _:None=Depends(origin)):
        return accounts.mutation(request.cookies.get(settings.cookie_name),request.headers.get("X-CSRF-Token"))

    def ip(request):
        return request.client.host if request.client else "unknown"

    # Page santé, lot 1 : réglages lus à la création ; jeton vide = ni métriques ni journaux.
    version=os.environ.get("RPG_VERSION") or None
    sante_token=os.environ.get("RPG_SANTE_TOKEN","")
    checked={"at":None,"database":None}
    check_lock=threading.Lock()

    def sante_allowed(request):
        sent=request.headers.get("X-Sante-Token","")
        return bool(sante_token) and hmac.compare_digest(sent.encode(),sante_token.encode())

    def database_status():
        # Gardé 10 s : des sondes rapprochées ne touchent la base qu'une fois. Aucun texte d'exception rendu.
        with check_lock:
            if checked["at"] is None or time.monotonic()-checked["at"]>=10:
                start=time.monotonic()
                try:
                    with accounts.engine.connect() as connection:
                        connection.execute(text("SELECT 1"))
                    status="ok"
                except Exception:
                    status="down"
                checked["database"]={"status":status,"latency_ms":int((time.monotonic()-start)*1000)}
                checked["at"]=time.monotonic()
            return dict(checked["database"])

    def running_sessions():
        # Page santé, lot 4 : parties en cours, nommées dans les alertes urgentes du collecteur. Base injoignable : rien.
        # `last_seen` : dernière présence d'un participant (battement de la table), ou null ; rpg-media ne génère pas de
        # musique pendant une partie où quelqu'un est encore là (CDC Musique générée en local, MG-3).
        try:
            with Session(accounts.engine) as db:
                rows=db.exec(select(GameSession).where(GameSession.state=="running").order_by(GameSession.id).limit(200)).all()
                seen=dict(db.exec(select(SessionParticipant.session_id,func.max(SessionParticipant.last_seen))
                                  .where(SessionParticipant.session_id.in_([row.id for row in rows]))
                                  .group_by(SessionParticipant.session_id)).all()) if rows else {}
        except Exception as exc:
            LOGGER.warning("health_sessions_failed",extra={"event":"health_sessions_failed","error_type":type(exc).__name__})
            return None
        def name(names):
            names=names or {}
            return next((value[:100] for value in (names.get("fr"),*names.values()) if isinstance(value,str) and value),None)
        def when(value):
            return utc(value).isoformat().replace("+00:00","Z") if value is not None else None
        return [{"session_id":row.id,"name":name(row.names),"last_seen":when(seen.get(row.id))} for row in rows]

    @app.get("/healthz")
    def health(request:Request):
        dependencies={"database":database_status()}
        body={"status":"ok" if all(item["status"]=="ok" for item in dependencies.values()) else "degraded",
              "service":"rpg-hub","version":version,"started_at":STARTED_AT,"dependencies":dependencies}
        if sante_allowed(request):
            sessions=running_sessions() if dependencies["database"]["status"]=="ok" else None
            body["metrics"]={} if sessions is None else {"sessions":sessions}
        return body

    @app.get("/healthz/journaux",include_in_schema=False)
    def health_logs(request:Request):
        if not sante_allowed(request):
            raise HTTPException(404)
        try:
            after=int(request.query_params.get("after","0"))
            limit=int(request.query_params.get("limit","1000"))
        except ValueError:
            raise RequestValidationError([]) from None
        if after<0 or not 1<=limit<=5000:
            raise RequestValidationError([])
        return Response(content=RING.read(after,limit),media_type="application/json")

    @app.post("/api/v1/auth/register",dependencies=[Depends(origin)],status_code=201)
    def register(body:Registration,request:Request):
        accounts.throttle("register",body.username,ip(request))
        user=accounts.register(body.username,body.password,body.invitation)
        app.state.onboarding.start(user.id)  # parcours : l'assistant « Préparer ta première partie » s'ouvre à la première connexion
        return user_view(user)

    @app.post("/api/v1/auth/login",dependencies=[Depends(origin)])
    def login(body:Credentials,request:Request,response:Response):
        user,cookie=accounts.login(body.username,body.password,ip(request))
        response.set_cookie(settings.cookie_name,cookie,max_age=8*3600,secure=not settings.development,
                            httponly=True,samesite="lax",path="/")
        response.headers["Cache-Control"]="no-store"
        return {"user":user_view(user),"csrf_token":csrf(cookie)}

    @app.get("/api/v1/auth/me")
    def me(request:Request,response:Response,optional:bool=False):
        response.headers["Cache-Control"]="no-store"
        try:
            user=accounts.authenticate(request.cookies.get(settings.cookie_name))[0]
        except AccountError as exc:
            if optional and exc.status==401:
                return {"user":None,"csrf_token":None}
            raise
        return {"user":user_view(user),"csrf_token":csrf(request.cookies[settings.cookie_name])}

    @app.post("/api/v1/auth/logout")
    def logout(request:Request,response:Response,user=Depends(mutation)):
        accounts.logout(request.cookies[settings.cookie_name])
        response.delete_cookie(settings.cookie_name,path="/",secure=not settings.development,httponly=True,samesite="lax")
        return {"status":"ok"}

    @app.post("/api/v1/auth/logout-all")
    def logout_all(request:Request,user=Depends(mutation)):
        accounts.logout(request.cookies[settings.cookie_name],global_logout=True)
        return {"status":"ok"}

    @app.post("/api/v1/auth/reset-requests",dependencies=[Depends(origin)],status_code=202)
    def reset_request(body:ResetRequest,request:Request):
        accounts.throttle("reset-request",body.username,ip(request))
        return {"status":"accepted"}

    @app.post("/api/v1/auth/reset",dependencies=[Depends(origin)])
    def reset(body:Reset,request:Request):
        accounts.reset(body.token,body.password,ip(request))
        return {"status":"ok"}

    @app.post("/api/v1/admin/account-invitations",status_code=201)
    def invitation(request:Request,response:Response,user=Depends(mutation)):
        token=accounts.invite(user.id,cookie=request.cookies[settings.cookie_name])
        response.headers["Cache-Control"]="no-store"
        return {"token":token}

    @app.post("/api/v1/admin/password-resets",status_code=201)
    def admin_reset(body:AdminReset,request:Request,response:Response,user=Depends(mutation)):
        token=accounts.reset_token(user.id,body.user_id,cookie=request.cookies[settings.cookie_name])
        response.headers["Cache-Control"]="no-store"
        return {"token":token}

    from rpg_hub.identity.routes import register_identity
    register_identity(app,accounts,settings,Input,mutation)
    from rpg_hub.api.campaigns import register_campaigns
    register_campaigns(app,accounts,settings,Input,dependencies)
    from rpg_hub.identity.claude_routes import register_claude
    register_claude(app,accounts,settings,Input,mutation)
    from rpg_hub.api.choices import register_choices
    register_choices(app)
    from .providers import register_providers
    register_providers(app,accounts,settings,Input,mutation,transport=provider_transport)
    from .sessions import register_sessions
    register_sessions(app,accounts,settings,Input)
    from .games import register_games
    register_games(app,accounts,settings,Input,platform)
    from .observers import register_observers
    register_observers(app,accounts,settings,Input)
    from .onboarding import register_onboarding
    register_onboarding(app,accounts,settings,Input)
    from .universes import register_universes
    register_universes(app,accounts,settings,Input,mutation)
    from .library import register_library
    register_library(app,accounts,settings,Input,mutation)
    from .journal import register_journal
    register_journal(app,accounts,Input)
    from .memory import register_memory
    register_memory(app,accounts)
    from .journal_exports import register_journal_exports
    register_journal_exports(app,accounts)
    from .souvenirs import register_souvenirs
    register_souvenirs(app,accounts)
    from .limits import register_limits
    register_limits(app,accounts,settings,mutation)
    from .sante import register_sante
    register_sante(app,accounts,settings,Input,mutation,transport=sante_transport)
    from .frontend import register_frontend
    register_frontend(app,settings)
    from mcp.server.transport_security import TransportSecuritySettings
    from starlette.routing import Route
    from rpg_hub.mcp.server import create_mcp
    mcp=create_mcp(app)
    mcp_app=mcp.streamable_http_app(json_response=True,stateless_http=True,max_request_body_size=256*1024,
            transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True,
                allowed_hosts=[urlsplit(settings.origin).netloc,'localhost','localhost:*','127.0.0.1','127.0.0.1:*','[::1]','[::1]:*'],
                allowed_origins=[settings.origin]))
    app.state.mcp=mcp
    app.state.mcp_app=mcp_app
    app.router.routes.append(Route('/mcp',endpoint=mcp_app,methods=['GET','POST','DELETE']))
    return app
