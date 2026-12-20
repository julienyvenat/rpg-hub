"""Souvenir journal at the end of a campaign (CDC Exports PDF, lot 3: PDF-9, PDF-10). Contract: docs/journal-pdf.md.

The campaign GM ends the campaign (explicit action: the hub had no archiving). The hub then writes the campaign journal
of lot 2 once per version and language: players and GM versions, in French and in English (the hub does not know the
language of each player; the platform has these two, and each member downloads the one of their device). The books are
written on behalf of the GM, so the players version is built exactly like the one a GM exports in lot 2 (players'
recaps, revealed images only). They are the only PDFs the server keeps. Every member is told once the players version
is ready, until they download it. Asking for the end again never writes a second book: it only retries the versions
that failed or were cut by a restart.
"""
import logging
import threading
import time
from datetime import datetime
from uuid import uuid4

from sqlalchemy import Column, LargeBinary, UniqueConstraint
from sqlalchemy.exc import IntegrityError
from sqlmodel import Field, Session, SQLModel, col, select

from .accounts import AccountError, User, now, utc
from .campaigns import Campaign, Membership
from .pdf import journal

LOGGER = logging.getLogger('rpg.hub.souvenirs')
COMBOS = (('players', 'fr'), ('players', 'en'), ('gm', 'fr'), ('gm', 'en'))
INK = 'normal'


class CampaignSouvenir(SQLModel, table=True):  # type: ignore[call-arg]
    __table_args__ = (UniqueConstraint('campaign_id', 'version', 'lang'),)
    id: str = Field(default_factory=lambda: 'souvenir/' + str(uuid4()), primary_key=True)
    campaign_id: str = Field(foreign_key='campaign.id', index=True)
    version: str
    lang: str
    status: str = 'pending'
    pdf: bytes | None = Field(default=None, sa_column=Column(LargeBinary, nullable=True))
    size: int | None = None  # read by the listing, which never loads the books
    error: str | None = None
    created_at: datetime = Field(default_factory=now)
    ready_at: datetime | None = None


class SouvenirNotice(SQLModel, table=True):  # type: ignore[call-arg]
    campaign_id: str = Field(foreign_key='campaign.id', primary_key=True)
    user_id: str = Field(foreign_key='user.id', primary_key=True)
    created_at: datetime = Field(default_factory=now)
    seen_at: datetime | None = None


class Souvenirs:
    def __init__(self, accounts, campaigns, exports):
        self.accounts, self.campaigns, self.exports = accounts, campaigns, exports
        self.running: set[str] = set()  # campaigns whose books are being written by this process
        self.lock = threading.Lock()

    def _member(self, db, actor, campaign_id, gm=False):
        if actor['token_use'] != 'user':
            raise AccountError('forbidden', 403)
        return self.campaigns.member(db, actor, campaign_id, gm=gm)

    def end(self, actor, campaign_id, *, request_id):
        """GM only (404 otherwise, like every GM action on a campaign). Idempotent: one book per version and language."""
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            campaign, _ = self._member(db, actor, campaign_id, gm=True)
            if campaign.ended_at is None:
                campaign.ended_at = now()
                db.add(campaign)
                LOGGER.info('campaign.ended')
            db.commit()
            ended_at = utc(campaign.ended_at)
        for version, lang in COMBOS:
            try:
                with Session(self.accounts.engine) as db:
                    db.add(CampaignSouvenir(campaign_id=campaign_id, version=version, lang=lang))
                    db.commit()
            except IntegrityError:
                pass  # already asked: the unique constraint keeps one book per version and language
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            for row in db.exec(select(CampaignSouvenir).where(CampaignSouvenir.campaign_id == campaign_id,
                                                              CampaignSouvenir.status != 'ready')).all():
                row.status, row.error = 'pending', None
                db.add(row)
            db.commit()
        with self.lock:
            if campaign_id in self.running:
                return {'ended_at': ended_at}
            self.running.add(campaign_id)
        threading.Thread(target=self._write, args=(campaign_id, request_id), daemon=True, name='souvenir').start()
        return {'ended_at': ended_at}

    def list(self, actor, campaign_id):
        """The souvenir versions the member may download: the GM version is not even listed for a player."""
        with Session(self.accounts.engine) as db:
            campaign, role = self._member(db, actor, campaign_id)
            rows = db.exec(select(CampaignSouvenir.version, CampaignSouvenir.lang, CampaignSouvenir.status,
                                  CampaignSouvenir.size).where(CampaignSouvenir.campaign_id == campaign_id)
                           .order_by(col(CampaignSouvenir.version).desc(), col(CampaignSouvenir.lang).desc())).all()
            with self.lock:
                running = campaign_id in self.running
            items = [{'version': version, 'lang': lang,
                      # pending without a writer: cut by a restart, the GM asks for the end again
                      'status': 'failed' if status == 'pending' and not running else status, 'size': size}
                     for version, lang, status, size in rows if version == 'players' or role == 'gm']
            return {'ended_at': utc(campaign.ended_at) if campaign.ended_at else None, 'items': items}

    def download(self, actor, campaign_id, version, lang):
        """The kept book; rights are checked on every download (a removed member gets 404, a player asking for the GM
        version 403). Downloading it clears the member's notice."""
        if version not in ('players', 'gm') or lang not in journal.TEXT:
            raise AccountError('invalid_souvenir', 422)
        with Session(self.accounts.engine) as db:
            campaign, role = self._member(db, actor, campaign_id)
            if version == 'gm' and role != 'gm':
                raise AccountError('forbidden', 403)
            row = db.exec(select(CampaignSouvenir).where(CampaignSouvenir.campaign_id == campaign_id,
                                                         CampaignSouvenir.version == version,
                                                         CampaignSouvenir.lang == lang)).first()
            if row is None:
                raise AccountError('not_found', 404)
            if row.status != 'ready' or not row.pdf:
                raise AccountError('souvenir_not_ready', 409)
            notice = db.get(SouvenirNotice, (campaign_id, actor['sub']))
            if notice is not None and notice.seen_at is None:
                notice.seen_at = now()
                db.add(notice)
                db.commit()
            return row.pdf, f"souvenir-{version}-{lang}-{campaign.id.split('/')[1][:8]}.pdf"

    def notices(self, actor):
        """Souvenirs ready and not downloaded yet by the member, in the campaigns they still belong to."""
        if actor['token_use'] != 'user':
            raise AccountError('forbidden', 403)
        with Session(self.accounts.engine) as db:
            rows = db.exec(select(SouvenirNotice, Campaign).join(Campaign).join(
                Membership, (Membership.campaign_id == SouvenirNotice.campaign_id)
                & (Membership.user_id == SouvenirNotice.user_id)).where(
                SouvenirNotice.user_id == actor['sub'], col(SouvenirNotice.seen_at).is_(None), Membership.active == True)  # noqa: E712
                .order_by(col(SouvenirNotice.created_at)).limit(50)).all()
            items = [{'campaign_ref': campaign.id, 'name': campaign.names.get('fr') or campaign.names.get('en'),
                      'names': campaign.names} for _, campaign in rows]
        return {'items': items, 'unseen': len(items)}

    # --- writing the books --------------------------------------------------------------------------------------

    def _gm(self, db, campaign):
        """The GM on whose behalf the books are written: the owner when still GM, else another active GM."""
        rows = db.exec(select(Membership).join(User).where(Membership.campaign_id == campaign.id, Membership.role == 'gm',
                                                           Membership.active == True, User.active == True)).all()  # noqa: E712
        rows = sorted(rows, key=lambda row: (row.user_id != campaign.owner_id, row.user_id))
        return {'sub': rows[0].user_id, 'token_use': 'user'} if rows else None

    def _pending(self, db, campaign_id):
        return db.exec(select(CampaignSouvenir).where(CampaignSouvenir.campaign_id == campaign_id,
                                                      CampaignSouvenir.status == 'pending')
                       .order_by(col(CampaignSouvenir.version).desc(), col(CampaignSouvenir.lang).desc())).first()

    def _write(self, campaign_id, request_id):
        try:
            while True:
                with Session(self.accounts.engine) as db:
                    row = self._pending(db, campaign_id)
                    if row is None:
                        with self.lock, Session(self.accounts.engine) as fresh:
                            # a retry asked meanwhile either finds this writer gone or has its rows written by it
                            if self._pending(fresh, campaign_id) is None:
                                self.running.discard(campaign_id)
                                return
                        continue
                    campaign = db.get(Campaign, campaign_id)
                    actor = self._gm(db, campaign)
                    ident, version, lang = row.id, row.version, row.lang
                    db.expunge(campaign)
                pdf, error = None, None
                try:
                    if actor is None:
                        raise AccountError('no_gm', 409)
                    pdf = self._book(campaign, actor, version, lang, request_id)
                except AccountError as failure:
                    error = failure.code
                except Exception:
                    LOGGER.exception('souvenir.failed')
                    error = 'export_failed'
                self._store(ident, campaign_id, pdf, error)
        except Exception:
            LOGGER.exception('souvenir.writer_failed')
        with self.lock:
            self.running.discard(campaign_id)

    def _book(self, campaign, actor, version, lang, request_id):
        job = {'version': version, 'lang': lang, 'status': 'running', 'progress': 0}  # lot 2 book, followed by nobody
        with self.exports.renders:
            book = self.exports.book(job, actor, campaign, request_id, time.monotonic())
            return journal.render(book, INK)

    def _store(self, ident, campaign_id, pdf, error):
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            row = db.get(CampaignSouvenir, ident)
            if pdf is None:
                row.status, row.error = 'failed', error
                LOGGER.warning('souvenir.failed', extra={'version': row.version, 'error': error})
            else:
                row.status, row.pdf, row.size, row.ready_at = 'ready', pdf, len(pdf), now()
                LOGGER.info('souvenir.ready', extra={'version': row.version, 'bytes': len(pdf)})
            db.add(row)
            if pdf is not None and row.version == 'players':
                members = db.exec(select(Membership).where(Membership.campaign_id == campaign_id,
                                                           Membership.active == True)).all()  # noqa: E712
                for member in members:
                    if db.get(SouvenirNotice, (campaign_id, member.user_id)) is None:
                        db.add(SouvenirNotice(campaign_id=campaign_id, user_id=member.user_id))
            db.commit()
