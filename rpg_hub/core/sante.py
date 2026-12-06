"""Page santé, lots 2 et 3 : lecture du collecteur rpg-sante et message manuel de l'admin (SA-1 à SA-12).

Le collecteur (rpg-platform/sante) n'a aucune route publique : seul le hub le lit, avec `HUB_SANTE_API_TOKEN`. Les
membres ne voient que le voyant (niveau, phrase FR + EN) et le message manuel ; le détail reste à la page admin.
Jamais de faux vert : collecteur injoignable, non configuré ou relevé de plus de 90 s = « état inconnu »."""
from datetime import datetime, timezone
import threading
import time

import httpx
from sqlmodel import Field, Session, SQLModel

from .accounts import AccountError, utc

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
        """Page admin : voyant, services (dernière mesure), sauvegarde, message manuel. Un échec arrête la lecture."""
        deadline = time.monotonic() + BUDGET_S
        body = {'collector': 'ok', 'services': [], 'backup': None}
        try:
            with self.client() as client:
                status = self.fetch(client, '/api/v1/status', deadline)
                body['services'] = self.fetch(client, '/api/v1/services', deadline).get('items') or []
                body['backup'] = self.fetch(client, '/api/v1/backup', deadline).get('backup')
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
