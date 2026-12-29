"""Routes de la bibliothèque publique d'univers (CDC « Partage d'univers… », lot 4 : PU-22 à PU-25). Les membres
parcourent, notent et signalent ; seul l'admin (session navigateur) lit les signalements et décide."""
from typing import Literal
from uuid import UUID

from fastapi import Depends, Path, Query, Request
from pydantic import Field
from sqlmodel import Session

from rpg_hub.core.accounts import AccountError
from rpg_hub.core.library import DECISIONS, REASONS

SLUG = r'^[a-z0-9]+(?:[_-][a-z0-9]+)*$'
SCENARIO = r'^scenario/[a-z0-9]+(?:[_-][a-z0-9]+)*$'


def register_library(app, accounts, settings, Input, mutation):
    library = app.state.library

    def current(request: Request):
        return accounts.authenticate(request.cookies.get(settings.cookie_name))[0]

    def admin(request: Request):
        # Comme la page santé : ni jeton délégué ni jeton de service, seulement la session navigateur de l'admin.
        if request.headers.get('Authorization') is not None:
            raise AccountError('forbidden', 403)
        cookie = request.cookies.get(settings.cookie_name)
        user = accounts.authenticate(cookie)[0]
        with Session(accounts.engine) as session:
            return accounts.require_admin(session, user.id, cookie)

    def admin_mutation(request: Request, user=Depends(mutation)):
        with Session(accounts.engine) as session:
            return accounts.require_admin(session, user.id, request.cookies.get(settings.cookie_name))

    class Review(Input):
        rating: int = Field(ge=1, le=5)
        comment: str = Field(default='', max_length=1000)

    class Report(Input):
        reason: Literal[REASONS]
        comment: str = Field(default='', max_length=500)
        scenario_id: str | None = Field(default=None, pattern=SCENARIO, max_length=128)

    class Decision(Input):
        decision: Literal[tuple(DECISIONS)]
        note: str = Field(default='', max_length=500)

    @app.get('/api/v1/library')
    def browse(request: Request, genre: str | None = Query(default=None, pattern=r'^[a-z0-9_-]{1,64}$'),
               limit: int = Query(default=24, ge=1, le=100), offset: int = Query(default=0, ge=0, le=10000),
               user=Depends(current)):
        return library.browse(user, genre, limit, offset, request.state.request_id)

    @app.get('/api/v1/library/{slug}/reviews')
    def reviews(slug: str = Path(pattern=SLUG, max_length=100), user=Depends(current)):
        return library.reviews('universe/'+slug)

    @app.put('/api/v1/library/{slug}/review')
    def review(body: Review, slug: str = Path(pattern=SLUG, max_length=100), user=Depends(mutation)):
        return library.review(user, 'universe/'+slug, body.rating, body.comment.strip())

    @app.delete('/api/v1/library/{slug}/review')
    def withdraw_review(slug: str = Path(pattern=SLUG, max_length=100), user=Depends(mutation)):
        library.withdraw_review(user, 'universe/'+slug)
        return {'status': 'ok'}

    @app.post('/api/v1/library/{slug}/reports', status_code=201)
    def report(body: Report, slug: str = Path(pattern=SLUG, max_length=100), user=Depends(mutation)):
        return library.report(user, 'universe/'+slug, body.scenario_id, body.reason, body.comment.strip())

    @app.get('/api/v1/admin/library/reports')
    def reports(status: Literal['open', 'withdrawn', 'warned', 'dismissed', 'all'] = 'open', user=Depends(admin)):
        return library.reports(status)

    @app.post('/api/v1/admin/library/reports/{ident}/decision')
    def decide(body: Decision, request: Request, ident: UUID,
               admin_user=Depends(admin_mutation)):
        return library.decide(admin_user, 'report/'+str(ident), body.decision, body.note.strip(), request.state.request_id)
