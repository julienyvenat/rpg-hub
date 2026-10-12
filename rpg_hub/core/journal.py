"""Append-only journal with current membership and visibility checks."""
from datetime import datetime
import html
import json
import re
from uuid import UUID, uuid4

from sqlalchemy import Column, JSON, UniqueConstraint, func, or_
from sqlmodel import Field, Session, SQLModel, select

from .accounts import AccountError, User, now, utc
from .campaigns import Membership
from .sessions import GameSession


class LogEntry(SQLModel, table=True):
    __table_args__ = (UniqueConstraint('session_id', 'sequence'),
                      UniqueConstraint('session_id', 'event_id'))
    id: str = Field(default_factory=lambda: 'log/'+str(uuid4()), primary_key=True)
    session_id: str = Field(foreign_key='gamesession.id', index=True)
    sequence: int
    event_id: str
    sender_ref: str
    type: str
    text: str
    data: dict = Field(sa_column=Column(JSON, nullable=False))
    visibility: str = 'public'
    owner_sub: str | None = None
    created_at: datetime = Field(default_factory=now)


def escaped(value):
    return re.sub(r'([\\`*_{}\[\]()#+.!|~\-])', r'\\\1', html.escape(value, quote=True))


class Journal:
    def __init__(self, accounts, sessions):
        self.accounts = accounts
        self.sessions = sessions
        SQLModel.metadata.create_all(accounts.engine)

    def append(self, actor, ident, *, event_id, type, text, data=None,
               visibility='public', owner_sub=None):
        data = {} if data is None else data
        try:
            if not isinstance(text, str) or not isinstance(event_id, str):
                raise ValueError('Text and event_id must be strings')
            encoded = json.dumps(data, ensure_ascii=False, allow_nan=False)
            UUID(event_id)
            text.encode('utf-8')
            valid = (isinstance(data, dict) and len(encoded.encode('utf-8')) <= 32768
                     and isinstance(text, str) and len(text) <= 16000
                     and type in ('message', 'narration', 'roll', 'effect')
                     and visibility in ('public', 'gm', 'owner')
                     and (visibility == 'owner') == (owner_sub is not None))
        except (TypeError, ValueError, RecursionError, OverflowError):
            valid = False
        if not valid:
            raise AccountError('invalid_log', 422)
        if 'hub:append' not in actor.get('scope', []):
            raise AccountError('forbidden', 403)
        if actor['token_use'] == 'service' and actor['sub'] not in ('service/table', 'service/gm-agents'):
            raise AccountError('forbidden', 403)
        event_id = str(UUID(event_id))
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            # Lock the session row when the database supports row locks.
            db.exec(select(GameSession).where(GameSession.id == ident).with_for_update()).first()
            game, _, _ = self.sessions.member(db, actor, ident, gm=True)
            if owner_sub is not None:
                member = db.get(Membership, (game.campaign_id, owner_sub))
                user = db.get(User, owner_sub)
                if member is None or not member.active or user is None or not user.active:
                    raise AccountError('invalid_owner', 422)
            payload = dict(event_id=event_id, sender_ref=actor['sub'], type=type, text=text,
                           data=data, visibility=visibility, owner_sub=owner_sub)
            previous = db.exec(select(LogEntry).where(LogEntry.session_id == ident,
                                                      LogEntry.event_id == event_id)).first()
            if previous is not None:
                if any(getattr(previous, key) != value for key, value in payload.items()):
                    raise AccountError('event_conflict', 409)
                return previous
            sequence = db.exec(select(func.coalesce(func.max(LogEntry.sequence), 0))
                               .where(LogEntry.session_id == ident)).one()+1
            entry = LogEntry(session_id=ident, sequence=sequence, **payload)
            db.add(entry)
            db.commit()
            db.refresh(entry)
            return entry

    def visible(self, db, actor, ident):
        _, _, role = self.sessions.member(db, actor, ident)
        statement = select(LogEntry).where(LogEntry.session_id == ident)
        if role != 'gm':
            statement = statement.where(or_(LogEntry.visibility == 'public',
                                            (LogEntry.visibility == 'owner') &
                                            (LogEntry.owner_sub == actor['sub'])))
        return statement

    def list(self, actor, ident, limit=50, offset=0):
        with Session(self.accounts.engine) as db:
            statement = self.visible(db, actor, ident)
            total = db.exec(select(func.count()).select_from(statement.subquery())).one()
            rows = db.exec(statement.order_by(LogEntry.sequence).offset(offset).limit(limit)).all()
            return rows, total

    def markdown(self, actor, ident):
        rows, total = self.list(actor, ident, limit=1001)
        if total > 1000:
            raise AccountError('export_too_large', 422)
        parts = ['# Journal '+escaped(ident)+'\n']
        size = len(parts[0].encode('utf-8'))
        for row in rows:
            block = ('\n## '+str(row.sequence)+' · '+escaped(row.type)+'\n\n'
                     +escaped(utc(row.created_at).isoformat())+' · '+escaped(row.sender_ref)
                     +'\n\n'+escaped(row.text)+'\n')
            if row.data:
                block += '\n'+escaped(json.dumps(row.data, ensure_ascii=False, sort_keys=True))+'\n'
            size += len(block.encode('utf-8'))
            if size > 1024*1024:
                raise AccountError('export_too_large', 422)
            parts.append(block)
        return ''.join(parts)
