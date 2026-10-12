from typing import Literal
from uuid import UUID

from fastapi import Depends, Query
from pydantic import Field
from starlette.responses import Response

from rpg_hub.core.accounts import utc
from rpg_hub.core.journal import Journal
from .views import LogView, LogPage


def register_journal(app, accounts, Input):
    store = Journal(accounts, app.state.sessions)
    app.state.journal = store
    scoped = app.state.hub_scoped

    class Append(Input):
        event_id: UUID
        type: Literal['message', 'narration', 'roll', 'effect']
        text: str = Field(max_length=16000)
        data: dict = Field(default_factory=dict)
        visibility: Literal['public', 'gm', 'owner'] = 'public'
        owner_sub: str | None = Field(default=None, pattern=r'^user/[0-9a-f-]{36}$')

    def view(row):
        return row.model_dump() | {'created_at': utc(row.created_at)}

    @app.post('/api/v1/sessions/{ident}/journal', status_code=201, response_model=LogView)
    def append(ident: UUID, body: Append, actor=Depends(scoped('hub:append', True))):
        return view(store.append(actor, 'session/'+str(ident),
                                 **(body.model_dump() | {'event_id': str(body.event_id)})))

    @app.get('/api/v1/sessions/{ident}/journal', response_model=LogPage)
    def listing(ident: UUID, limit: int = Query(50, ge=1, le=200),
                offset: int = Query(0, ge=0), actor=Depends(scoped('hub:read'))):
        rows, total = store.list(actor, 'session/'+str(ident), limit, offset)
        return {'items': [view(row) for row in rows], 'total': total, 'limit': limit, 'offset': offset}

    @app.get('/api/v1/sessions/{ident}/journal.md', response_class=Response)
    def export(ident: UUID, actor=Depends(scoped('hub:read'))):
        return Response(store.markdown(actor, 'session/'+str(ident)), media_type='text/markdown',
                        headers={'Content-Disposition': 'attachment; filename="journal-'+str(ident)+'.md"',
                                 'X-Content-Type-Options': 'nosniff'})
