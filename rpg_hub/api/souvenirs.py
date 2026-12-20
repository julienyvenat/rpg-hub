"""Souvenir journal at the end of a campaign (CDC Exports PDF, lot 3), REST: the GM ends the campaign, members list and
download the kept books, and see the souvenirs they have not downloaded yet. Contract: docs/journal-pdf.md."""
from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import Depends, Request
from pydantic import BaseModel
from starlette.responses import Response

from rpg_hub.core.souvenirs import Souvenirs


class Ended(BaseModel):
    ended_at: datetime


class Item(BaseModel):
    version: Literal['players', 'gm']
    lang: Literal['fr', 'en']
    status: Literal['pending', 'ready', 'failed']
    size: int | None


class Listing(BaseModel):
    ended_at: datetime | None
    items: list[Item]


class Notice(BaseModel):
    campaign_ref: str
    name: str | None
    names: dict


class Notices(BaseModel):
    items: list[Notice]
    unseen: int


def register_souvenirs(app, accounts):
    store = Souvenirs(accounts, app.state.campaigns, app.state.journal_exports)
    app.state.souvenirs = store
    scoped = app.state.hub_scoped

    @app.post('/api/v1/campaigns/{ident}/end', response_model=Ended)
    def end(ident: UUID, request: Request, actor=Depends(scoped('hub:write', True))):
        return store.end(actor, 'campaign/'+str(ident), request_id=request.state.request_id)

    @app.get('/api/v1/campaigns/{ident}/souvenirs', response_model=Listing)
    def listing(ident: UUID, actor=Depends(scoped('hub:read'))):
        return store.list(actor, 'campaign/'+str(ident))

    @app.get('/api/v1/campaigns/{ident}/souvenirs/{version}/{lang}', response_class=Response)
    def download(ident: UUID, version: Literal['players', 'gm'], lang: Literal['fr', 'en'],
                 actor=Depends(scoped('hub:read'))):
        pdf, filename = store.download(actor, 'campaign/'+str(ident), version, lang)
        return Response(pdf, media_type='application/pdf',
                        headers={'Content-Disposition': 'attachment; filename="'+filename+'"',
                                 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})

    @app.get('/api/v1/me/souvenirs', response_model=Notices)
    def notices(actor=Depends(scoped('hub:read'))):
        return store.notices(actor)
