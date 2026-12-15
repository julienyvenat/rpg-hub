"""Page santé, lots 2 et 3 : lecture du collecteur rpg-sante et message manuel de l'admin (SA-1 à SA-12).

Le collecteur (rpg-platform/sante) n'a aucune route publique : seul le hub le lit, avec `HUB_SANTE_API_TOKEN`. Les
membres ne voient que le voyant (niveau, phrase FR + EN) et le message manuel ; le détail reste à la page admin.
Jamais de faux vert : collecteur injoignable, non configuré ou relevé de plus de 90 s = « état inconnu »."""
from datetime import datetime, timedelta, timezone
import threading
import time
from uuid import uuid4

import httpx
from sqlalchemy import func
from sqlmodel import Field, Session, SQLModel, select

from .accounts import AccountError, User, utc
from .campaigns import Membership
from .observability import redact

LEVELS = ('green', 'orange', 'red', 'unknown')
UNKNOWN = {'fr': 'État de la plateforme inconnu pour le moment.', 'en': 'Platform status is unknown right now.'}
STALE_S = 90
CACHE_S = 10
BUDGET_S = 1.5  # la page admin s'affiche en moins de 2 s, collecteur muet compris
MAX_BYTES = 2 * 1024 * 1024


class HealthNotice(SQLModel, table=True):
    """Message manuel de l'admin (SA-3) : une seule ligne, affichée jusqu'à sa date de fin."""
    id: int = Field(default=1, primary_key=True)
    text: str
    ends_at: datetime
    author_id: str = Field(foreign_key='user.id')
    created_at: datetime


class Unavailable(Exception):
    pass


def iso(moment):
    return utc(moment).strftime('%Y-%m-%dT%H:%M:%S.') + f'{moment.microsecond // 1000:03d}Z'


def parse(value):
    return datetime.fromisoformat(str(value).replace('Z', '+00:00'))


class Health:
    def __init__(self, accounts, url, token, transport=None):
        self.accounts, self.url, self.token, self.transport = accounts, (url or '').rstrip('/'), token or '', transport
        self.clock = lambda: datetime.now(timezone.utc)
        self.cached = None
        self.lock = threading.Lock()

    def forget(self):
        with self.lock:
            self.cached = None

    def fetch(self, client, path, deadline, params=None):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise Unavailable()
        try:
            response = client.get(self.url + path, params=params, timeout=remaining)
            if response.status_code != 200 or len(response.content) > MAX_BYTES:
                raise Unavailable()
            body = response.json()
        except (httpx.HTTPError, ValueError):
            raise Unavailable() from None
        if not isinstance(body, dict):
            raise Unavailable()
        return body

    def client(self):
        if not self.url or not self.token:
            raise Unavailable()
        return httpx.Client(headers={'Authorization': 'Bearer ' + self.token}, follow_redirects=False,
                            trust_env=False, transport=self.transport)

    def light(self, status):
        """Voyant tel que vu des membres, à partir de la réponse /api/v1/status du collecteur."""
        try:
            level, message, computed = status['level'], status['message'], parse(status['computed_at'])
            fresh = (self.clock() - utc(computed)).total_seconds() <= STALE_S
            if level in LEVELS and fresh and {'fr', 'en'} <= set(message):
                return {'level': level, 'message': {'fr': str(message['fr']), 'en': str(message['en'])},
                        'computed_at': iso(computed)}
        except (KeyError, TypeError, ValueError):
            pass
        return {'level': 'unknown', 'message': dict(UNKNOWN), 'computed_at': None}

    def status(self):
        with self.lock:
            if self.cached is None or time.monotonic() - self.cached[0] >= CACHE_S:
                try:
                    with self.client() as client:
                        light = self.light(self.fetch(client, '/api/v1/status', time.monotonic() + BUDGET_S))
                except Unavailable:
                    light = self.light(None)
                self.cached = (time.monotonic(), light)
            light = dict(self.cached[1])
        return light | {'notice': self.notice()}

    def overview(self):
        """Page admin : voyant, services (dernière mesure), sauvegarde, CI des dépôts, message manuel. Un échec arrête la
        lecture, sauf celui de la CI (collecteur d'avant le lot 4 de l'intégration continue : `ci` reste None)."""
        deadline = time.monotonic() + BUDGET_S
        body = {'collector': 'ok', 'services': [], 'backup': None, 'ci': None}
        try:
            with self.client() as client:
                status = self.fetch(client, '/api/v1/status', deadline)
                body['services'] = self.fetch(client, '/api/v1/services', deadline).get('items') or []
                body['backup'] = self.fetch(client, '/api/v1/backup', deadline).get('backup')
                try:
                    items = self.fetch(client, '/api/v1/ci', deadline).get('items')
                    body['ci'] = items if isinstance(items, list) else None
                except Unavailable:
                    pass
        except Unavailable:
            status, body['collector'] = None, 'unavailable'
        light = self.light(status)
        body['status'] = light | {'services': (status or {}).get('services') or {} if light['level'] != 'unknown' else {}}
        body['notice'] = self.notice()
        return body

    def logs(self, filters):
        try:
            with self.client() as client:
                items = self.fetch(client, '/api/v1/logs', time.monotonic() + BUDGET_S,
                                   {k: v for k, v in filters.items() if v is not None}).get('items')
        except Unavailable:
            raise AccountError('health_unavailable', 503) from None
        return {'items': items if isinstance(items, list) else []}

    def notice(self):
        with Session(self.accounts.engine) as session:
            row = session.get(HealthNotice, 1)
            if row is None or utc(row.ends_at) <= self.clock():
                return None
            return {'text': row.text, 'ends_at': iso(row.ends_at)}

    def set_notice(self, author_id, text, ends_at):
        if utc(ends_at) <= self.clock():
            raise AccountError('ends_at_past', 422)
        with Session(self.accounts.engine) as session:
            row = session.get(HealthNotice, 1) or HealthNotice(text=text, ends_at=ends_at, author_id=author_id,
                                                               created_at=self.clock())
            row.text, row.ends_at, row.author_id, row.created_at = text, utc(ends_at), author_id, self.clock()
            session.add(row)
            session.commit()
        return self.notice()

    def clear_notice(self):
        with Session(self.accounts.engine) as session:
            row = session.get(HealthNotice, 1)
            if row is not None:
                session.delete(row)
                session.commit()


# ---- « Signaler un problème » (CDC Messages d'erreur guidés, lot 4 : ME-8 à ME-10) ----
REPORT_SCREENS = ('player', 'host', 'gm', 'hub')
REPORTS_PER_MINUTE = 5  # par compte : un bouton martelé ne noie pas la page admin
REPORT_DAYS = 30
REPORTS_SHOWN = 200
LOGS_AROUND = timedelta(minutes=2)


class PlayerReport(SQLModel, table=True):
    """Un signalement : du texte seulement (aucune capture, aucun contenu privé), lu par l'admin seul."""
    id: str = Field(primary_key=True)
    at: datetime = Field(index=True)
    user_id: str = Field(foreign_key='user.id')
    session_id: str | None = None
    screen: str
    request_id: str | None = None
    text: str = ''


class Reports:
    def __init__(self, accounts, sessions):
        self.accounts, self.sessions = accounts, sessions

    def send(self, actor, *, screen, text, session_id, request_id, user_id):
        """Le joueur signale pour lui-même (cookie du hub) ; la table signale pour le joueur qu'elle a authentifié."""
        if actor['token_use'] == 'service':
            if actor['sub'] != 'service/table':
                raise AccountError('forbidden', 403)
            if user_id is None or session_id is None:
                raise AccountError('validation_error', 422)
        elif user_id is not None:
            raise AccountError('validation_error', 422)
        else:
            user_id = actor['sub']
        current = datetime.now(timezone.utc)
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            if session_id is not None:
                game, campaign, _ = self.sessions.member(db, actor, session_id)
                if actor['token_use'] == 'service':
                    member, user = db.get(Membership, (campaign.id, user_id)), db.get(User, user_id)
                    if member is None or not member.active or user is None or not user.active:
                        raise AccountError('not_found', 404)
            recent = db.exec(select(func.count()).select_from(PlayerReport).where(
                PlayerReport.user_id == user_id, PlayerReport.at > current - timedelta(minutes=1))).one()
            if recent >= REPORTS_PER_MINUTE:
                raise AccountError('rate_limited', 429, retry_after=60)
            for old in db.exec(select(PlayerReport).where(PlayerReport.at < current - timedelta(days=REPORT_DAYS))
                               .limit(256)).all():
                db.delete(old)
            # Filet de sécurité : une clé ou un mot de passe collé dans la phrase n'est jamais gardé.
            row = PlayerReport(id='report/' + str(uuid4()), at=current, user_id=user_id, session_id=session_id,
                               screen=screen, request_id=request_id, text=redact(text.strip()))
            db.add(row)
            db.commit()
            return {'id': row.id, 'at': iso(current)}

    def groups(self):
        """Page admin : derniers signalements, regroupés par partie et par minute, chacun relié aux journaux du moment."""
        with Session(self.accounts.engine) as db:
            rows = db.exec(select(PlayerReport, User.username).join(User, User.id == PlayerReport.user_id)
                           .order_by(PlayerReport.at.desc()).limit(REPORTS_SHOWN)).all()
        groups = {}
        for row, username in rows:
            at = utc(row.at)
            if row.request_id:
                logs = {'request_id': row.request_id}
            else:
                logs = ({'session_id': row.session_id} if row.session_id else {'user': username}) | {
                    'since': iso(at - LOGS_AROUND), 'until': iso(at + LOGS_AROUND)}
            minute = iso(at.replace(second=0, microsecond=0))
            group = groups.setdefault((row.session_id, minute), {'session_id': row.session_id, 'minute': minute,
                                                                 'count': 0, 'items': []})
            group['count'] += 1
            group['items'].append({'id': row.id, 'at': iso(at), 'user_id': row.user_id, 'username': username,
                                   'session_id': row.session_id, 'screen': row.screen, 'request_id': row.request_id,
                                   'text': row.text, 'logs': logs})
        return {'groups': list(groups.values())}
