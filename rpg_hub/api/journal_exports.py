"""Campaign journal in PDF (CDC Exports PDF, lot 2), REST: start an export, follow its progress, download it once.
Contract: docs/journal-pdf.md."""
from typing import Literal
from uuid import UUID

from fastapi import Depends, Request
from pydantic import BaseModel, ConfigDict
from starlette.responses import Response

from rpg_hub.core.journal_exports import JournalExports


class ExportInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    version: Literal['players', 'gm'] = 'players'
    ink: Literal['normal', 'light'] = 'normal'
    lang: Literal['fr', 'en'] = 'fr'


class ExportView(BaseModel):
    id: str
    campaign_ref: str
    version: Literal['players', 'gm']
    ink: Literal['normal', 'light']
    lang: Literal['fr', 'en']
    status: Literal['queued', 'running', 'ready', 'failed']
    progress: int
    error: str | None


def register_journal_exports(app, accounts):
    store = JournalExports(accounts, app.state.campaigns, app.state.dependencies)
    app.state.journal_exports = store
    scoped = app.state.hub_scoped

    @app.post('/api/v1/campaigns/{ident}/journal-exports', status_code=202, response_model=ExportView)
    def start(ident: UUID, body: ExportInput, request: Request, actor=Depends(scoped('hub:read', True))):
        return store.start(actor, 'campaign/'+str(ident), version=body.version, ink=body.ink, lang=body.lang,
                           request_id=request.state.request_id)

    @app.get('/api/v1/journal-exports/{ident}', response_model=ExportView)
    def status(ident: UUID, response: Response, actor=Depends(scoped('hub:read'))):
        response.headers['Cache-Control'] = 'no-store'
        return store.get(actor, 'journal-export/'+str(ident))

    @app.get('/api/v1/journal-exports/{ident}/file', response_class=Response)
    def download(ident: UUID, actor=Depends(scoped('hub:read'))):
        pdf, filename = store.take(actor, 'journal-export/'+str(ident))
        return Response(pdf, media_type='application/pdf',
                        headers={'Content-Disposition': 'attachment; filename="'+filename+'"',
                                 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})
