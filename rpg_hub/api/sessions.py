import os
import re
from datetime import datetime
from typing import Literal
from uuid import UUID
from urllib.parse import urlsplit

from fastapi import Depends, Query, Request
from pydantic import Field, StrictBool, StrictInt, field_validator

from rpg_hub.core.accounts import AccountError, utc
from rpg_hub.core.sessions import Sessions
from rpg_hub.core.references import CHARACTER_PATTERN
from .views import SessionView, SessionPage, SessionContext
from .projections import session_view, context_view


def table_origin(settings):
    value = os.environ.get('HUB_TABLE_ORIGIN', 'https://table.jdr.yvenat.eu')
    url = urlsplit(value)
    # La valeur entre aussi dans la CSP du hub (ART-4) : rien d'autre qu'un hôte et un port.
    if (not url.hostname or not re.fullmatch(r'(\[[0-9A-Fa-f:]+\]|[A-Za-z0-9.-]+)(:[0-9]+)?', url.netloc)
            or url.query or url.fragment or url.path not in ('', '/') or (url.scheme != 'https' and not
                (settings.development and url.scheme == 'http' and url.hostname in ('localhost','127.0.0.1','::1')))):
        raise ValueError('Invalid table origin')
    return value.rstrip('/')


def register_sessions(app, accounts, settings, Input):
    store = Sessions(accounts, app.state.campaigns, app.state.providers)
    app.state.sessions = store
    scoped = app.state.hub_scoped
    origin = table_origin(settings)
    app.state.table_origin=origin

    class Names(Input):
        en: str | None = Field(default=None, max_length=200)
        fr: str | None = Field(default=None, max_length=200)

    def iso_date(value):
        if not isinstance(value, (str, datetime)):
            raise ValueError('ISO datetime required')
        return value

    class Plan(Input):
        names: Names
        scheduled_at: datetime
        _date = field_validator('scheduled_at', mode='before')(iso_date)

    class Update(Input):
        expected_version: StrictInt = Field(ge=1)
        state: Literal['open','running','closed'] | None = None
        names: Names | None = None
        scheduled_at: datetime | None = None
        voice_enabled: StrictBool | None = None
        _date = field_validator('scheduled_at', mode='before')(iso_date)

    class Presence(Input):
        character_ref: str | None = Field(default=None, pattern=CHARACTER_PATTERN, max_length=128)

    def view(game, lang):
        return session_view(game,lang,origin)

    @app.get('/api/v1/campaigns/{ident}/sessions', response_model=SessionPage)
    def listing(ident: UUID, lang: Literal['en','fr']='en', limit: int=Query(50,ge=1,le=200),
                offset: int=Query(0,ge=0), actor=Depends(scoped('hub:read'))):
        rows, total = store.list(actor,'campaign/'+str(ident),limit,offset)
        return {'items':[view(row,lang) for row in rows], 'total':total,'limit':limit,'offset':offset,'lang':lang}

    @app.post('/api/v1/campaigns/{ident}/sessions',status_code=201,response_model=SessionView)
    def plan(ident: UUID, body: Plan, actor=Depends(scoped('hub:state',True))):
        if not any(body.names.model_dump().values()):
            raise AccountError('invalid_names',422)
        return view(store.plan(actor,'campaign/'+str(ident),body.names.model_dump(),body.scheduled_at),'en')

    @app.patch('/api/v1/sessions/{ident}',response_model=SessionView)
    def update(ident: UUID, body: Update, request: Request, actor=Depends(scoped('hub:state',True))):
        fields = body.model_fields_set - {'expected_version'}
        if not fields or any(getattr(body,field) is None for field in fields):
            raise AccountError('invalid_update',422)
        if body.names is not None and not any(body.names.model_dump().values()):
            raise AccountError('invalid_names',422)
        return view(store.update(actor,'session/'+str(ident),body.expected_version,state=body.state,
                names=body.names.model_dump() if body.names is not None else None,
                scheduled_at=body.scheduled_at,voice_enabled=body.voice_enabled,
                request_id=request.state.request_id),'en')

    @app.get('/api/v1/sessions/{ident}/context',response_model=SessionContext)
    def context(ident: UUID,lang: Literal['en','fr']='en',limit: int=Query(50,ge=1,le=200),
                offset: int=Query(0,ge=0), actor=Depends(scoped('hub:read'))):
        return context_view(store.context(actor,'session/'+str(ident),limit,offset),lang,origin,limit,offset)

    @app.get('/api/v1/sessions/{ident}/attendance')
    def attendance(ident: UUID, actor=Depends(scoped('hub:read'))):
        return store.attendance(actor,'session/'+str(ident))

    @app.put('/api/v1/sessions/{ident}/presence')
    def presence(ident: UUID,body: Presence,request: Request,actor=Depends(scoped('hub:state',True))):
        if actor['token_use'] != 'user':
            raise AccountError('forbidden',403)
        _, campaign, _ = store.get(actor,'session/'+str(ident))
        if body.character_ref is not None:
            app.state.dependencies.character(body.character_ref,campaign,actor,request.state.request_id)
        participant=store.presence(actor,'session/'+str(ident),body.character_ref)
        return {'user_id':participant.user_id,'last_seen':utc(participant.last_seen),'expires_in':90}
