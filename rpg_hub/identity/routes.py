from typing import Literal
from urllib.parse import urlencode, parse_qs, urlsplit

from fastapi import Depends, Request, Response
from pydantic import Field
from starlette.responses import RedirectResponse, HTMLResponse
from html import escape
from sqlmodel import Session
from .issuer import UIClient
from rpg_hub.core.accounts import csrf

from rpg_hub.core.accounts import AccountError
from .issuer import Issuer


def register_identity(app, accounts, settings, Input, mutation):
    issuer=Issuer(accounts,settings)
    app.state.issuer=issuer

    class Audience(Input):
        audience: str = Field(pattern=r'^rpg-[a-z-]+$',max_length=32)

    class ServiceRegistration(Input):
        service: str = Field(max_length=32)
        grants: dict[str,list[str]] = Field(max_length=7)
        campaigns: dict[str,str] = Field(default_factory=dict,max_length=200)
        global_membership: bool = False
        all_campaigns: bool = False

    class ServiceToken(Audience):
        service: str = Field(max_length=32)
        secret: str = Field(min_length=32,max_length=128)
        scopes: list[str] = Field(min_length=1,max_length=16)

    class UIRegistration(Input):
        client_id: Literal['characters','codex','table','table-presence']
        redirect_uri: str = Field(max_length=512)

    class Authorization(UIRegistration):
        session_ref: str | None = Field(default=None,max_length=44)
        code_challenge: str = Field(min_length=43,max_length=43,pattern=r'^[A-Za-z0-9_-]+$')
        code_challenge_method: Literal['S256']
        state: str = Field(min_length=32,max_length=128,pattern=r'^[A-Za-z0-9_-]+$')

    class Exchange(UIRegistration):
        session_ref: str | None = Field(default=None,max_length=44)
        code: str = Field(min_length=32,max_length=128)
        code_verifier: str = Field(min_length=43,max_length=128)

    @app.get('/.well-known/jwks.json')
    def jwks(response:Response):
        response.headers['Cache-Control']='public, max-age=30'
        return issuer.jwks()

    @app.post('/api/v1/auth/token')
    def user_token(body:Audience,request:Request,response:Response,user=Depends(mutation)):
        response.headers['Cache-Control']='no-store'
        return issuer.user_token(request.cookies[settings.cookie_name],body.audience)

    @app.post('/api/v1/admin/service-clients',status_code=201)
    def register_service(body:ServiceRegistration,request:Request,response:Response,user=Depends(mutation)):
        response.headers['Cache-Control']='no-store'
        return {'service':body.service,'secret':issuer.register_service(user.id,request.cookies[settings.cookie_name],
            body.service,body.grants,body.campaigns,body.global_membership,body.all_campaigns)}

    @app.delete('/api/v1/admin/service-clients/{service}')
    def revoke_service(service:str,request:Request,user=Depends(mutation)):
        issuer.revoke_service(user.id,request.cookies[settings.cookie_name],service)
        return {'status':'ok'}

    @app.post('/api/v1/auth/service-token')
    def service_token(body:ServiceToken,request:Request,response:Response):
        if request.headers.get('Origin') is not None:
            raise AccountError('browser_service_credentials_forbidden',403)
        response.headers['Cache-Control']='no-store'
        return issuer.service_token(body.service,body.secret,body.audience,body.scopes,
                                    ip=request.client.host if request.client else 'unknown')

    @app.post('/api/v1/admin/ui-clients',status_code=201)
    def register_ui(body:UIRegistration,request:Request,user=Depends(mutation)):
        issuer.register_ui(user.id,request.cookies[settings.cookie_name],body.client_id,body.redirect_uri)
        return {'client_id':body.client_id}

    @app.get('/oauth/authorize',response_class=HTMLResponse,include_in_schema=False)
    def consent(request:Request,client_id:str,redirect_uri:str,code_challenge:str,
                state:str,code_challenge_method:Literal['S256']='S256',session_ref:str|None=None):
        try:
            body=Authorization(client_id=client_id,redirect_uri=redirect_uri,code_challenge=code_challenge,
                               state=state,code_challenge_method=code_challenge_method,session_ref=session_ref)
        except Exception:
            raise AccountError('invalid_request',422) from None
        with Session(accounts.engine) as session:
            client=session.get(UIClient,body.client_id)
            if client is None or not client.active or client.redirect_uri!=body.redirect_uri:
                raise AccountError('invalid_client',403)
        try:
            accounts.authenticate(request.cookies.get(settings.cookie_name))
        except AccountError as exc:
            if exc.status != 401:
                raise
            target='/oauth/authorize?'+urlencode(body.model_dump(exclude_none=True))
            return RedirectResponse('/login?'+urlencode({'next':target}),status_code=303,
                                    headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer'})
        fields=body.model_dump(exclude_none=True)|{'csrf_token':csrf(request.cookies[settings.cookie_name])}
        hidden=''.join('<input type="hidden" name="'+escape(k,quote=True)+'" value="'+escape(v,quote=True)+'">' for k,v in fields.items())
        return HTMLResponse('<!doctype html><html lang="fr"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Connexion RPG</title><h1>Connexion '+escape(body.client_id)+'</h1><form method="post" action="/oauth/authorize/confirm">'+hidden+'<button>Continuer / Continue</button></form></html>',
                            headers={'Cache-Control':'no-store','Referrer-Policy':'same-origin',
                                     'Content-Security-Policy':"default-src 'none'; form-action 'self' "+urlsplit(body.redirect_uri).scheme+'://'+urlsplit(body.redirect_uri).netloc+"; frame-ancestors 'none'"})

    @app.post('/oauth/authorize/confirm',include_in_schema=False)
    async def confirm(request:Request):
        if request.headers.get('Origin')!=settings.origin:
            raise AccountError('origin_invalid',403)
        if request.headers.get('Content-Type','').split(';')[0]!='application/x-www-form-urlencoded':
            raise AccountError('invalid_request',422)
        raw=bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw)>4096:
                raise AccountError('invalid_request',422)
        try:
            parsed=parse_qs(raw.decode(),strict_parsing=True,max_num_fields=9)
            if any(len(v)!=1 for v in parsed.values()):
                raise ValueError()
            values={k:v[0] for k,v in parsed.items()}
            csrf_token=values.pop('csrf_token')
            body=Authorization(**values)
        except Exception:
            raise AccountError('invalid_request',422) from None
        accounts.mutation(request.cookies.get(settings.cookie_name),csrf_token)
        code=issuer.authorize(request.cookies[settings.cookie_name],body.client_id,body.redirect_uri,body.code_challenge,body.session_ref)
        return RedirectResponse(body.redirect_uri+'?'+urlencode({'code':code,'state':body.state}),status_code=303,
                                headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer'})

    @app.post('/oauth/authorize')
    def authorize(body:Authorization,request:Request,user=Depends(mutation)):
        code=issuer.authorize(request.cookies[settings.cookie_name],body.client_id,body.redirect_uri,body.code_challenge,body.session_ref)
        return RedirectResponse(body.redirect_uri+'?'+urlencode({'code':code,'state':body.state}),status_code=303,
                                headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer'})

    @app.post('/oauth/token')
    def exchange(body:Exchange,request:Request,response:Response):
        if request.headers.get('Origin') is not None:
            raise AccountError('backend_exchange_required',403)
        ip=request.client.host if request.client else 'unknown'
        # Only refused exchanges count, keyed by (client_id, IP) plus IP: a public
        # client_id alone must never let a stranger lock out legitimate sign-ins.
        key=body.client_id+':'+ip
        accounts.throttle('sso-exchange',key,ip,record=False)
        response.headers['Cache-Control']='no-store'
        try:
            return issuer.exchange(body.code,body.client_id,body.redirect_uri,body.code_verifier,body.session_ref)
        except AccountError as exc:
            if exc.code!='rate_limited':
                accounts.throttle('sso-exchange',key,ip,check=False)
            raise
