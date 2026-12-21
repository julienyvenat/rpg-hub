"""Page santé, lots 2 et 3 : routes de la page admin (réservée au compte admin, cookie de session seulement) et voyant
des membres (compte connecté ou jeton de service `hub:read`, pour la table)."""
from datetime import datetime
import os
from typing import Literal

from fastapi import Depends, Query, Request, Response
from pydantic import Field
from sqlmodel import Session, select

from rpg_hub.core.accounts import AccountError, User
from rpg_hub.core.sante import CAPTURE_BYTES, Health, REPORT_SCREENS, Reports, parse

SAFE = r'^[A-Za-z0-9_.:/+@-]{1,100}$'
LEVEL = Literal['debug', 'info', 'warning', 'error', 'critical', 'DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL']


def register_sante(app, accounts, settings, Input, mutation, transport=None):
    health = Health(accounts, os.environ.get('HUB_SANTE_URL'), os.environ.get('HUB_SANTE_API_TOKEN'), transport)
    app.state.health = health
    reports = Reports(accounts, app.state.sessions)
    scoped = app.state.hub_scoped

    class Notice(Input):
        text: str = Field(min_length=1, max_length=500)
        ends_at: datetime

    class Viewport(Input):
        width: int = Field(ge=0, le=20000)
        height: int = Field(ge=0, le=20000)
        ratio: float = Field(ge=0, le=16)

    class Entry(Input):
        at: str = Field(pattern=r'^[0-9T:.+Z-]{10,40}$')
        text: str = Field(max_length=300)

    class TechState(Input):
        """État technique de l'écran (ME-17) : rien d'autre que ces champs, chaque texte repassé au filet anti-secrets.
        La version n'est acceptée que de la table, qui donne la sienne ; le hub met la sienne pour ses pages."""
        viewport: Viewport | None = None
        browser: str = Field(default='', max_length=300)
        version: str | None = Field(default=None, pattern=SAFE)
        errors: list[Entry] = Field(default_factory=list, max_length=20)
        events: list[Entry] = Field(default_factory=list, max_length=30)

    class Report(Input):
        screen: Literal[REPORT_SCREENS]
        # Capture de l'écran en `data:image/…;base64,` (ME-17), absente si la personne l'a décochée (ME-18).
        capture: str | None = Field(default=None, max_length=CAPTURE_BYTES * 4 // 3 + 64)
        state: TechState | None = None
        text: str = Field(default='', max_length=1000)
        session_id: str | None = Field(default=None, pattern=r'^session/[0-9a-f-]{36}$')
        request_id: str | None = Field(default=None, pattern=SAFE)
        user_id: str | None = Field(default=None, pattern=r'^user/[0-9a-f-]{36}$')  # seulement quand la table signale

    def admin(request: Request):
        # Ni jeton délégué ni jeton de service : la page admin ne s'ouvre qu'avec la session navigateur de l'admin.
        if request.headers.get('Authorization') is not None:
            raise AccountError('forbidden', 403)
        cookie = request.cookies.get(settings.cookie_name)
        user = accounts.authenticate(cookie)[0]
        with Session(accounts.engine) as session:
            return accounts.require_admin(session, user.id, cookie)

    def admin_mutation(request: Request, user=Depends(mutation)):
        with Session(accounts.engine) as session:
            return accounts.require_admin(session, user.id, request.cookies.get(settings.cookie_name))

    @app.get('/api/v1/health/status')
    def status(actor=Depends(scoped('hub:read'))):
        return health.status()

    @app.get('/api/v1/admin/health/overview')
    def overview(user=Depends(admin)):
        return health.overview()

    @app.get('/api/v1/admin/health/logs')
    def logs(user=Depends(admin), service: str | None = Query(None, pattern=r'^rpg-[a-z-]{2,20}$'),
             level: LEVEL | None = None, session_id: str | None = Query(None, pattern=SAFE),
             user_name: str | None = Query(None, alias='user', max_length=128),
             request_id: str | None = Query(None, pattern=SAFE),
             since: str | None = Query(None, max_length=40), until: str | None = Query(None, max_length=40),
             limit: int = Query(200, ge=1, le=1000)):
        for value in (since, until):
            if value is not None:
                try:
                    parse(value)
                except ValueError:
                    raise AccountError('validation_error', 422) from None
        user_id = None
        if user_name:
            # Le joueur se choisit par son nom de compte ; le collecteur ne connaît que l'identifiant.
            with Session(accounts.engine) as session:
                found = session.exec(select(User).where(
                    (User.username == user_name.strip().casefold()) | (User.id == user_name))).first()
            if found is None:
                return {'items': []}
            user_id = found.id
        return health.logs({'service': service, 'level': level.upper() if level else None, 'session_id': session_id,
                            'user_id': user_id, 'request_id': request_id, 'since': since, 'until': until,
                            'limit': limit})

    @app.put('/api/v1/admin/health/notice')
    def set_notice(body: Notice, user=Depends(admin_mutation)):
        return {'notice': health.set_notice(user.id, body.text.strip() or body.text, body.ends_at)}

    @app.delete('/api/v1/admin/health/notice')
    def clear_notice(user=Depends(admin_mutation)):
        health.clear_notice()
        return {'notice': None}

    # ---- « Signaler un problème » (CDC Messages d'erreur guidés, lot 4) ----
    @app.post('/api/v1/reports', status_code=201)
    def send_report(body: Report, actor=Depends(scoped('hub:append', True))):
        return reports.send(actor, screen=body.screen, text=body.text, session_id=body.session_id,
                            request_id=body.request_id, user_id=body.user_id, capture=body.capture,
                            state=None if body.state is None else body.state.model_dump(exclude_unset=True))

    @app.get('/api/v1/admin/health/reports')
    def list_reports(user=Depends(admin)):
        return reports.groups()

    @app.get('/api/v1/admin/health/reports/{number}/capture')
    def report_capture(number: int, user=Depends(admin)):
        """ME-20 : la capture (d'un écran de MJ comme de joueur) ne s'ouvre qu'avec la session navigateur de l'admin."""
        found = reports.capture(number)
        if found is None:
            raise AccountError('not_found', 404)
        return Response(found[1], media_type=found[0], headers={
            'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
            'Content-Security-Policy': "default-src 'none'", 'Content-Disposition': 'inline'})
