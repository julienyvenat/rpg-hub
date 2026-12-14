"""Campaign memory (CDC mémoire de campagne, MC-1 to MC-6): GM-only entries, filled by the AI, corrected by the GM.

Every read and write requires the GM role on the campaign (human GM member, or a service allocated gm): players and
outsiders get 404, exactly like a foreign campaign. The AI writes only through `record` (stable key, service gm-agents);
a GM correction, addition or removal marks the entry `gm_corrected` and `record` then never rewrites it (MC-6)."""
from datetime import datetime
import re
from uuid import UUID, uuid4

from sqlalchemy import Column, JSON, UniqueConstraint, func, or_
from sqlmodel import Field, Session, SQLModel, select

from .accounts import AccountError, User, now
from .campaigns import Campaign, Membership
from .sessions import GameSession

KINDS = ('fact', 'npc', 'promise', 'lead', 'place_visited', 'place_missed', 'summary')
STATUSES = ('open', 'closed')
ATTITUDES = ('hostile', 'indifferent', 'friendly')  # SRD 5.2.1 attitudes
KEY_PATTERN = r'^[a-z0-9][a-z0-9._:/-]{0,127}$'
OPERATION_PATTERN = r'^[A-Za-z0-9._-]{1,64}$'
GM_OPERATION_PREFIX = 'gm-op/'  # key of an idempotent GM addition; an AI record on it is protected like any GM entry
SUBJECT_PATTERN = r'^[a-z][a-z-]*:[a-z_]+/[A-Za-z0-9][A-Za-z0-9_.:-]{0,150}$'
AI_SERVICE = 'service/gm-agents'
GM_SERVICES = ('service/table',)
READERS = (AI_SERVICE,)+GM_SERVICES  # other machines, even allocated gm, never read the memory
EDITABLE = ('kind', 'title', 'text', 'attitude', 'subject_ref', 'scene_ref', 'status', 'lang')
MAX_LIST = 200
OVERVIEW_ITEMS = 20


class MemoryEntry(SQLModel, table=True):
    __table_args__ = (UniqueConstraint('campaign_id', 'key'),)
    id: str = Field(default_factory=lambda: 'memory/'+str(uuid4()), primary_key=True)
    campaign_id: str = Field(foreign_key='campaign.id', index=True)
    session_id: str | None = Field(default=None, foreign_key='gamesession.id', index=True)
    scene_ref: str | None = None
    kind: str
    title: str
    text: str = ''
    attitude: str | None = None
    subject_ref: str | None = None
    status: str = 'open'
    lang: str = 'en'
    key: str | None = None
    source: str
    gm_corrected: bool = False
    removed: bool = False
    created_by: str
    updated_by: str
    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)
    version: int = 1
    # Last text written by the AI on a GM-corrected entry: kept for the GM, never applied (MC-6).
    ai_pending: dict | None = Field(default=None, sa_column=Column(JSON, nullable=True))


def _text(value, limit, *, empty=False):
    if not isinstance(value, str) or len(value) > limit or not empty and not value.strip():
        raise AccountError('invalid_memory', 422)
    return value


def validate(fields):
    """Shared field checks (REST, MCP and core callers): bounded texts, closed vocabularies, attitude only on an NPC."""
    out = dict(fields)
    if 'kind' in out and out['kind'] not in KINDS:
        raise AccountError('invalid_memory', 422)
    if 'status' in out and out['status'] not in STATUSES:
        raise AccountError('invalid_memory', 422)
    if 'lang' in out and out['lang'] not in ('en', 'fr'):
        raise AccountError('invalid_memory', 422)
    if 'title' in out:
        _text(out['title'], 200)
    if 'text' in out:
        _text(out['text'], 4000, empty=True)
    if out.get('attitude') is not None and out['attitude'] not in ATTITUDES:
        raise AccountError('invalid_memory', 422)
    if out.get('subject_ref') is not None and not (isinstance(out['subject_ref'], str) and re.fullmatch(SUBJECT_PATTERN, out['subject_ref'])):
        raise AccountError('invalid_memory', 422)
    if out.get('scene_ref') is not None:
        _text(out['scene_ref'], 200)
    return out


def session_ref(value):
    """Local session UUID (or `session/<uuid>`) → hub session id; None stays None."""
    if value is None:
        return None
    try:
        return 'session/'+str(UUID(str(value).removeprefix('session/')))
    except ValueError:
        raise AccountError('invalid_memory', 422) from None


class Memory:
    def __init__(self, accounts, campaigns):
        self.accounts = accounts
        self.campaigns = campaigns

    # --- authorization -------------------------------------------------------------------------------------------

    def gm(self, db, actor, campaign_id):
        """GM view only: a player, an outsider or a foreign service sees 404, never an empty memory."""
        if actor['token_use'] == 'service' and actor['sub'] not in READERS:
            raise AccountError('not_found', 404)
        campaign, role = self.campaigns.member(db, actor, campaign_id, gm=True)
        if role != 'gm':
            raise AccountError('not_found', 404)
        return campaign

    def editor(self, db, actor, campaign_id, acting_sub):
        """Who corrects as GM: the human GM themself, or the table acting for a current human GM of the campaign.
        The AI service never corrects as GM (it only records, and its records never override a GM correction).
        The GM check comes first: a non-GM gets 404 whatever it sends, so it never learns that an entry exists."""
        self.gm(db, actor, campaign_id)
        if 'hub:append' not in actor.get('scope', []):
            raise AccountError('forbidden', 403)
        if actor['token_use'] == 'user':
            if acting_sub not in (None, actor['sub']):
                raise AccountError('forbidden', 403)
            return actor['sub']
        if actor['token_use'] != 'service' or actor['sub'] not in GM_SERVICES:
            raise AccountError('forbidden', 403)
        member = db.get(Membership, (campaign_id, acting_sub)) if isinstance(acting_sub, str) else None
        user = db.get(User, acting_sub) if isinstance(acting_sub, str) else None
        if member is None or not member.active or member.role != 'gm' or user is None or not user.active:
            raise AccountError('invalid_acting_gm', 422)
        return acting_sub

    def session_of(self, db, campaign_id, ident):
        if ident is None:
            return None
        game = db.get(GameSession, ident)
        if game is None or game.campaign_id != campaign_id:
            raise AccountError('invalid_session', 422)
        return game.id

    def entry(self, db, actor, ident):
        row = db.get(MemoryEntry, ident)
        if row is None:
            raise AccountError('not_found', 404)
        # Existence of an entry is private to the GMs of its campaign.
        self.gm(db, actor, row.campaign_id)
        return row

    # --- reads ---------------------------------------------------------------------------------------------------

    def get(self, actor, ident):
        with Session(self.accounts.engine) as db:
            return self.entry(db, actor, ident)

    def query(self, campaign_id, *, kind=None, status=None, session=None, q=None, corrected=None, include_removed=False):
        statement = select(MemoryEntry).where(MemoryEntry.campaign_id == campaign_id)
        if not include_removed:
            statement = statement.where(MemoryEntry.removed == False)  # noqa: E712
        if kind is not None:
            kinds = [kind] if isinstance(kind, str) else list(kind)
            if not kinds or any(k not in KINDS for k in kinds):
                raise AccountError('invalid_memory', 422)
            statement = statement.where(MemoryEntry.kind.in_(kinds))
        if status is not None:
            if status not in STATUSES:
                raise AccountError('invalid_memory', 422)
            statement = statement.where(MemoryEntry.status == status)
        if session is not None:
            statement = statement.where(MemoryEntry.session_id == session_ref(session))
        if corrected is not None:
            statement = statement.where(MemoryEntry.gm_corrected == bool(corrected))
        if q is not None:
            words = [w for w in _text(q, 200).casefold().split() if w][:8]
            for word in words:
                pattern = '%'+word.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')+'%'
                statement = statement.where(or_(func.lower(MemoryEntry.title).like(pattern, escape='\\'),
                                                func.lower(MemoryEntry.text).like(pattern, escape='\\')))
        return statement

    def list(self, actor, campaign_id, limit=50, offset=0, **filters):
        if not 1 <= limit <= MAX_LIST or offset < 0:
            raise AccountError('invalid_memory', 422)
        with Session(self.accounts.engine) as db:
            self.gm(db, actor, campaign_id)
            statement = self.query(campaign_id, **filters)
            total = db.exec(select(func.count()).select_from(statement.subquery())).one()
            rows = db.exec(statement.order_by(MemoryEntry.created_at.desc(), MemoryEntry.id)
                           .offset(offset).limit(limit)).all()
            return rows, total

    def overview(self, actor, campaign_id):
        """Compact start-of-session read for the AI GM (MC-16): counts, open leads and promises, latest summary.
        Bounded on purpose: the full memory is read through targeted searches, never loaded at once."""
        with Session(self.accounts.engine) as db:
            self.gm(db, actor, campaign_id)
            counts = {kind: {'open': 0, 'closed': 0} for kind in KINDS}
            for kind, status, count in db.exec(select(MemoryEntry.kind, MemoryEntry.status, func.count())
                    .where(MemoryEntry.campaign_id == campaign_id, MemoryEntry.removed == False)  # noqa: E712
                    .group_by(MemoryEntry.kind, MemoryEntry.status)).all():
                counts[kind][status] = count

            def latest(kinds, status=None):
                statement = self.query(campaign_id, kind=kinds, status=status)
                return db.exec(statement.order_by(MemoryEntry.created_at.desc(), MemoryEntry.id).limit(OVERVIEW_ITEMS)).all()
            summary = latest(['summary'])
            return {'campaign_ref': campaign_id, 'counts': counts,
                    'open_leads': latest(['lead'], 'open'), 'open_promises': latest(['promise'], 'open'),
                    'missed_places': latest(['place_missed'], 'open'), 'npcs': latest(['npc']),
                    'latest_summary': summary[0] if summary else None}

    # --- AI writes (MC-4, MC-6) ----------------------------------------------------------------------------------

    def record(self, actor, campaign_id, *, key, kind, title, text='', session_id, scene_ref=None, attitude=None,
               subject_ref=None, status='open', lang='en'):
        """Idempotent AI upsert by stable key. A GM-corrected (or GM-removed) entry is never rewritten: the call
        returns it unchanged with outcome `protected` and keeps the proposal aside for the GM."""
        if 'hub:append' not in actor.get('scope', []) or actor['token_use'] != 'service' or actor['sub'] != AI_SERVICE:
            raise AccountError('forbidden', 403)
        if not isinstance(key, str) or not re.fullmatch(KEY_PATTERN, key):
            raise AccountError('invalid_memory', 422)
        fields = validate({'kind': kind, 'title': title, 'text': text, 'scene_ref': scene_ref, 'attitude': attitude,
                           'subject_ref': subject_ref, 'status': status, 'lang': lang})
        if fields['attitude'] is not None and kind != 'npc':
            raise AccountError('invalid_memory', 422)
        session = session_ref(session_id)
        if session is None:
            raise AccountError('invalid_memory', 422)
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            db.exec(select(Campaign).where(Campaign.id == campaign_id).with_for_update()).first()
            self.gm(db, actor, campaign_id)
            fields['session_id'] = self.session_of(db, campaign_id, session)
            row = db.exec(select(MemoryEntry).where(MemoryEntry.campaign_id == campaign_id, MemoryEntry.key == key)).first()
            if row is None:
                row = MemoryEntry(campaign_id=campaign_id, key=key, source='ai', created_by=actor['sub'],
                                  updated_by=actor['sub'], **fields)
                outcome = 'created'
            elif row.gm_corrected:
                # Checked before the kind: a GM reclassification is protected too, never a conflict for the AI.
                proposal = {k: v for k, v in fields.items() if getattr(row, k) != v}
                if proposal and row.ai_pending != proposal:
                    row.ai_pending = proposal
                    db.add(row)
                    db.commit()
                    db.refresh(row)
                return row, 'protected'
            elif row.kind != kind:
                raise AccountError('memory_key_conflict', 409)
            elif all(getattr(row, k) == v for k, v in fields.items()):
                return row, 'unchanged'
            else:
                for k, v in fields.items():
                    setattr(row, k, v)
                row.updated_by, row.updated_at, row.version = actor['sub'], now(), row.version+1
                outcome = 'updated'
            db.add(row)
            db.commit()
            db.refresh(row)
            return row, outcome

    # --- GM writes (MC-5): never blocking, always protecting the entry afterwards ---------------------------------

    def add(self, actor, campaign_id, *, kind, title, text='', session_id=None, scene_ref=None, attitude=None,
            subject_ref=None, status='open', lang='en', acting_sub=None, operation_id=None):
        """`operation_id` makes a retried addition (table timeout) return the first entry instead of a duplicate."""
        if operation_id is not None and not (isinstance(operation_id, str) and re.fullmatch(OPERATION_PATTERN, operation_id)):
            raise AccountError('invalid_memory', 422)
        fields = validate({'kind': kind, 'title': title, 'text': text, 'scene_ref': scene_ref, 'attitude': attitude,
                           'subject_ref': subject_ref, 'status': status, 'lang': lang})
        if fields['attitude'] is not None and kind != 'npc':
            raise AccountError('invalid_memory', 422)
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            author = self.editor(db, actor, campaign_id, acting_sub)
            fields['session_id'] = self.session_of(db, campaign_id, session_ref(session_id))
            key = GM_OPERATION_PREFIX+operation_id if operation_id is not None else None
            if key is not None:
                existing = db.exec(select(MemoryEntry).where(MemoryEntry.campaign_id == campaign_id,
                                                             MemoryEntry.key == key)).first()
                if existing is not None:
                    return existing
            row = MemoryEntry(campaign_id=campaign_id, source='gm', gm_corrected=True, created_by=author,
                              updated_by=author, key=key, **fields)
            db.add(row)
            db.commit()
            db.refresh(row)
            return row

    def correct(self, actor, ident, expected_version, *, acting_sub=None, removed=None, **changes):
        """Correct, close/reopen, remove or restore. Optimistic version: a stale screen gets 409, never a silent loss."""
        unknown = set(changes) - set(EDITABLE)
        if unknown or not changes and removed is None:
            raise AccountError('invalid_memory', 422)
        if removed is not None and not isinstance(removed, bool):
            raise AccountError('invalid_memory', 422)
        if any(changes.get(k) is None for k in ('kind', 'title', 'status', 'lang') if k in changes):
            raise AccountError('invalid_memory', 422)
        if 'text' in changes and changes['text'] is None:
            raise AccountError('invalid_memory', 422)
        changes = validate(changes)
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            row = db.get(MemoryEntry, ident)
            if row is None:
                raise AccountError('not_found', 404)
            author = self.editor(db, actor, row.campaign_id, acting_sub)
            if row.version != expected_version:
                raise AccountError('conflict', 409)
            final_kind = changes.get('kind', row.kind)
            final_attitude = changes['attitude'] if 'attitude' in changes else row.attitude
            if final_kind != 'npc' and final_attitude is not None:
                if 'attitude' in changes:
                    raise AccountError('invalid_memory', 422)
                changes['attitude'] = None  # reclassified away from an NPC: the attitude no longer applies
            for k, v in changes.items():
                setattr(row, k, v)
            if removed is not None:
                row.removed = removed
            row.gm_corrected, row.ai_pending = True, None
            row.updated_by, row.updated_at, row.version = author, now(), row.version+1
            db.add(row)
            db.commit()
            db.refresh(row)
            return row
