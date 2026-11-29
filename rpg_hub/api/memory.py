"""Campaign memory REST facade (GM only). Same inputs and projections as the MCP tools."""
from typing import Literal
from uuid import UUID

from fastapi import Depends, Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from rpg_hub.core.memory import KEY_PATTERN, OPERATION_PATTERN, SUBJECT_PATTERN, Memory
from .projections import memory_overview_view, memory_view
from .views import MemoryOverview, MemoryPage, MemoryRecorded, MemoryView

Kind = Literal['fact', 'npc', 'promise', 'lead', 'place_visited', 'place_missed', 'summary']
Attitude = Literal['hostile', 'indifferent', 'friendly']
ACTING = r'^user/[0-9a-f-]{36}$'


class MemoryFields(BaseModel):
    model_config = ConfigDict(extra='forbid')
    kind: Kind
    title: str = Field(min_length=1, max_length=200)
    text: str = Field(default='', max_length=4000)
    attitude: Attitude | None = None
    subject_ref: str | None = Field(default=None, pattern=SUBJECT_PATTERN, max_length=200)
    scene_ref: str | None = Field(default=None, min_length=1, max_length=200)
    status: Literal['open', 'closed'] = 'open'
    lang: Literal['en', 'fr'] = 'en'


class MemoryRecord(MemoryFields):
    """AI observation (service gm-agents): a stable key makes the write idempotent; the origin session is mandatory."""
    key: str = Field(pattern=KEY_PATTERN, max_length=128)
    session_id: UUID


class MemoryAdd(MemoryFields):
    """GM addition; `acting_sub` only when the table relays a human GM; `operation_id` makes a retry idempotent."""
    session_id: UUID | None = None
    acting_sub: str | None = Field(default=None, pattern=ACTING)
    operation_id: str | None = Field(default=None, pattern=OPERATION_PATTERN)


class MemoryCorrection(BaseModel):
    """GM correction: only the fields sent change; `removed` retires or restores; the entry is then protected."""
    model_config = ConfigDict(extra='forbid')
    expected_version: StrictInt = Field(ge=1)
    kind: Kind | None = None
    title: str | None = Field(default=None, min_length=1, max_length=200)
    text: str | None = Field(default=None, max_length=4000)
    attitude: Attitude | None = None
    subject_ref: str | None = Field(default=None, pattern=SUBJECT_PATTERN, max_length=200)
    scene_ref: str | None = Field(default=None, min_length=1, max_length=200)
    status: Literal['open', 'closed'] | None = None
    lang: Literal['en', 'fr'] | None = None
    removed: StrictBool | None = None
    acting_sub: str | None = Field(default=None, pattern=ACTING)


def correction_args(body):
    fields = body.model_fields_set - {'expected_version', 'acting_sub', 'removed'}
    return {'acting_sub': body.acting_sub, 'removed': body.removed,
            **{name: getattr(body, name) for name in fields}}


def add_args(body):
    data = body.model_dump()
    data['session_id'] = str(body.session_id) if body.session_id else None
    return data


def record_args(body):
    return body.model_dump() | {'session_id': str(body.session_id)}


def register_memory(app, accounts):
    store = Memory(accounts, app.state.campaigns)
    app.state.memory = store
    scoped = app.state.hub_scoped

    @app.get('/api/v1/campaigns/{ident}/memory', response_model=MemoryPage)
    def listing(ident: UUID, kind: Kind | None = None, status: Literal['open', 'closed'] | None = None,
                session: UUID | None = None, q: str | None = Query(None, min_length=1, max_length=200),
                corrected: bool | None = None, include_removed: bool = False,
                limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), actor=Depends(scoped('hub:read'))):
        rows, total = store.list(actor, 'campaign/'+str(ident), limit, offset, kind=kind, status=status,
                                 session=session, q=q, corrected=corrected, include_removed=include_removed)
        return {'items': [memory_view(row) for row in rows], 'total': total, 'limit': limit, 'offset': offset}

    @app.get('/api/v1/campaigns/{ident}/memory/overview', response_model=MemoryOverview)
    def overview(ident: UUID, actor=Depends(scoped('hub:read'))):
        return memory_overview_view(store.overview(actor, 'campaign/'+str(ident)))

    @app.post('/api/v1/campaigns/{ident}/memory', status_code=201, response_model=MemoryView)
    def add(ident: UUID, body: MemoryAdd, actor=Depends(scoped('hub:append', True))):
        return memory_view(store.add(actor, 'campaign/'+str(ident), **add_args(body)))

    @app.post('/api/v1/campaigns/{ident}/memory/records', response_model=MemoryRecorded)
    def record(ident: UUID, body: MemoryRecord, actor=Depends(scoped('hub:append', True))):
        row, outcome = store.record(actor, 'campaign/'+str(ident), **record_args(body))
        return {'entry': memory_view(row), 'outcome': outcome}

    @app.get('/api/v1/memory/{ident}', response_model=MemoryView)
    def get(ident: UUID, actor=Depends(scoped('hub:read'))):
        return memory_view(store.get(actor, 'memory/'+str(ident)))

    @app.patch('/api/v1/memory/{ident}', response_model=MemoryView)
    def correct(ident: UUID, body: MemoryCorrection, actor=Depends(scoped('hub:append', True))):
        return memory_view(store.correct(actor, 'memory/'+str(ident), body.expected_version, **correction_args(body)))
