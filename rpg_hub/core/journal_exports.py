"""Campaign journal in PDF (CDC Exports PDF, lot 2: PDF-2, PDF-4, PDF-5, PDF-8, PDF-10). Contract: docs/journal-pdf.md.

An export runs in the background (the full journal must be ready in under a minute, with a progress bar):
1. the played (closed) sessions of the campaign, read here;
2. the texts of the version, from rpg-gm-agents on behalf of the member who exports. Players version: the hub sends
   the session titles only, gm-agents answers with the players' recaps and what the players' notebooks know (MC-8);
   GM version: the hub adds its own campaign memory (GM summaries, NPCs, places), GM only;
3. the illustrations from rpg-media, with the member's own rights; the players version only takes revealed images,
   even when the GM asks for it;
4. the book, rendered in memory.
Rights are checked on the server before anything is read: a non-member gets 404, a player asking for the GM version
403. The PDF stays in memory until its download, then is dropped; an export never downloaded expires after 15 minutes.
Nothing is written to disk (PDF security rule; the souvenir journal of lot 3 is the only kept PDF).
"""
import io
import logging
import threading
import time
from datetime import datetime, timezone
from uuid import uuid4

from sqlmodel import Session, col, select

from .accounts import AccountError
from .memory import MemoryEntry
from .pdf import document, journal
from .sessions import GameSession

LOGGER = logging.getLogger('rpg.hub.journal_exports')
VERSIONS = ('players', 'gm')
TTL_S = 15 * 60
DEADLINE_S = 55  # the whole export, illustrations included, stays under a minute
MAX_CHAPTERS = 200
MAX_ENTRIES = 200
MAX_PICTURES = 24
PICTURES_PER_CHAPTER = 4
PICTURE_SIDE = 1400
NEXT_SESSION_KEY = 'ai/summary/next-session-'  # GM suggestions for the next session (MC-17), not a chapter


def picture(data):
    """Any image rpg-media serves (PNG, JPEG, WebP) → a bounded JPEG for the book; None when unreadable."""
    from PIL import Image
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.thumbnail((PICTURE_SIDE, PICTURE_SIDE))
            rgb = image.convert('RGB')
            out = io.BytesIO()
            rgb.save(out, format='JPEG', quality=82)
            return journal.Picture(out.getvalue(), rgb.width, rgb.height)
    except Exception:
        return None


def _when(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


class JournalExports:
    def __init__(self, accounts, campaigns, dependencies):
        self.accounts, self.campaigns, self.dependencies = accounts, campaigns, dependencies
        self.jobs: dict[str, dict] = {}
        self.lock = threading.Lock()
        self.renders = threading.BoundedSemaphore(2)  # small NAS: two books at most at the same time

    # --- rights -------------------------------------------------------------------------------------------------

    def allowed(self, actor, campaign_id, version):
        """Server-side filter by role: humans only; non-member 404; the GM version for the campaign GM only (403)."""
        if actor['token_use'] != 'user':
            raise AccountError('forbidden', 403)
        with Session(self.accounts.engine) as db:
            campaign, role = self.campaigns.member(db, actor, campaign_id)
            if version == 'gm' and role != 'gm':
                raise AccountError('forbidden', 403)
            db.expunge(campaign)
            return campaign

    # --- jobs ---------------------------------------------------------------------------------------------------

    def _purge(self):
        limit = time.monotonic() - TTL_S
        for ident in [k for k, job in self.jobs.items() if job['created'] < limit]:
            del self.jobs[ident]

    def _own(self, actor, ident):
        job = self.jobs.get(ident)
        if job is None or job['owner'] != actor.get('sub'):
            raise AccountError('not_found', 404)
        return job

    def start(self, actor, campaign_id, *, version, ink, lang, request_id):
        if version not in VERSIONS or ink not in document.INKS or lang not in journal.TEXT:
            raise AccountError('invalid_export', 422)
        campaign = self.allowed(actor, campaign_id, version)
        with self.lock:
            self._purge()
            if any(job['owner'] == actor['sub'] and job['status'] in ('queued', 'running') for job in self.jobs.values()):
                raise AccountError('export_in_progress', 409)
            for ident in [k for k, job in self.jobs.items() if job['owner'] == actor['sub']]:
                del self.jobs[ident]  # one kept export per member: a new one replaces the one never downloaded
            ident = 'journal-export/' + str(uuid4())
            job = {'id': ident, 'owner': actor['sub'], 'campaign_ref': campaign_id, 'version': version, 'ink': ink,
                   'lang': lang, 'status': 'queued', 'progress': 0, 'error': None, 'pdf': None,
                   'created': time.monotonic(), 'filename': None}
            self.jobs[ident] = job
        threading.Thread(target=self._run, args=(job, dict(actor), campaign, request_id), daemon=True,
                         name='journal-export').start()
        return self.view(job)

    def get(self, actor, ident):
        with self.lock:
            self._purge()
            return self.view(self._own(actor, ident))

    def take(self, actor, ident):
        """The PDF, once: it is dropped from memory as soon as it is handed over. Rights are checked again."""
        with self.lock:
            self._purge()
            job = self._own(actor, ident)
            if job['status'] != 'ready':
                raise AccountError('export_not_ready', 409)
        self.allowed(actor, job['campaign_ref'], job['version'])
        with self.lock:
            if self.jobs.pop(ident, None) is None:
                raise AccountError('not_found', 404)
        return job['pdf'], job['filename']

    @staticmethod
    def view(job):
        return {key: job[key] for key in ('id', 'campaign_ref', 'version', 'ink', 'lang', 'status', 'progress', 'error')}

    def _step(self, job, progress, status='running'):
        with self.lock:
            job['progress'], job['status'] = progress, status

    # --- the export ---------------------------------------------------------------------------------------------

    def _run(self, job, actor, campaign, request_id):
        try:
            with self.renders:
                started = time.monotonic()  # after the wait for a render slot: the queue never eats the pictures
                self._step(job, 5)
                book = self.book(job, actor, campaign, request_id, started)
                self._step(job, 90)
                pdf = journal.render(book, job['ink'])
            with self.lock:
                job['pdf'], job['filename'] = pdf, f"journal-{job['version']}-{campaign.id.split('/')[1][:8]}.pdf"
                job['progress'], job['status'] = 100, 'ready'
            LOGGER.info('journal_export.ready', extra={'version': job['version'], 'bytes': len(pdf)})
        except AccountError as error:
            with self.lock:
                job['status'], job['error'] = 'failed', error.code
        except Exception:
            LOGGER.exception('journal_export.failed')
            with self.lock:
                job['status'], job['error'] = 'failed', 'export_failed'

    def sessions(self, campaign_id, lang):
        with Session(self.accounts.engine) as db:
            rows = db.exec(select(GameSession).where(GameSession.campaign_id == campaign_id, GameSession.state == 'closed')
                           .order_by(col(GameSession.scheduled_at), col(GameSession.id)).limit(MAX_CHAPTERS)).all()
        return [{'session_ref': row.id, 'title': (row.names.get(lang) or row.names.get('fr') or row.names.get('en')
                                                  or row.id)[:200], 'date': _when(row.scheduled_at)} for row in rows]

    def gm_memory(self, campaign_id, sessions):
        """GM version only: summaries of the played sessions, NPCs and visited places of the campaign memory."""
        with Session(self.accounts.engine) as db:
            def entries(kind):
                return db.exec(select(MemoryEntry).where(MemoryEntry.campaign_id == campaign_id, MemoryEntry.kind == kind,
                                                         MemoryEntry.removed == False)  # noqa: E712
                               .order_by(col(MemoryEntry.created_at), col(MemoryEntry.id)).limit(MAX_ENTRIES * 2)).all()
            summaries: dict[str, list[str]] = {}
            for row in entries('summary'):
                if row.session_id in sessions and not (row.key or '').startswith(NEXT_SESSION_KEY) and row.text.strip():
                    summaries.setdefault(row.session_id, []).append(row.text.strip())
            npcs = [{'name': row.title, 'text': row.text} for row in entries('npc')][:MAX_ENTRIES]
            places = [{'name': row.title, 'text': row.text} for row in entries('place_visited')][:MAX_ENTRIES]
        return {ref: '\n\n'.join(texts)[:4000] for ref, texts in summaries.items()}, npcs, places

    def book(self, job, actor, campaign, request_id, started):
        version, lang = job['version'], job['lang']
        played = self.sessions(campaign.id, lang)
        chapters = [{'session_ref': s['session_ref'], 'title': s['title']} for s in played]
        body = {'version': version, 'lang': lang, 'chapters': chapters}
        if version == 'gm':
            summaries, npcs, places = self.gm_memory(campaign.id, {s['session_ref'] for s in played})
            body['chapters'] = [c | {'summary': summaries.get(c['session_ref'])} for c in chapters]
            body |= {'npcs': npcs, 'places': places}
        self._step(job, 15)
        try:
            texts = self.dependencies.journal_texts(campaign.id, body, actor, request_id) if played else {}
        except AccountError:
            if version == 'players':
                raise  # the players' texts live in gm-agents: no book rather than an empty one
            texts = {}  # GM version: the hub has the texts, only the linking texts are missing
        self._step(job, 45)
        out = {c.get('session_ref'): c for c in texts.get('chapters', []) if isinstance(c, dict)}
        book = journal.Book(campaign=(campaign.names.get(lang) or campaign.names.get('fr') or campaign.names.get('en')
                                      or 'Campagne')[:200], version=version, lang=lang,
                            universe_ref=campaign.universe_ref, intro=texts.get('intro'))
        for s in played:
            answer = out.get(s['session_ref'], {})
            text = body_text(body, s['session_ref']) if version == 'gm' else answer.get('text')
            if version == 'players' and not text:
                continue  # a session without players' recap has nothing to tell the players
            book.chapters.append(journal.Chapter(title=s['title'], date=s['date'], text=text, bridge=answer.get('bridge')))
        rows = (body['npcs'], body['places']) if version == 'gm' else (texts.get('npcs', []), texts.get('places', []))
        book.npcs, book.places = ([(r['name'], r.get('text') or '') for r in group if isinstance(r, dict) and r.get('name')]
                                  for group in rows)
        self.illustrate(job, actor, campaign, book, request_id, started)
        return book

    def illustrate(self, job, actor, campaign, book, request_id, started):
        """Cover and chapter illustrations; rpg-media down or an unreadable image: the book goes out without it."""
        try:
            assets = []
            for kind in ('cover', 'scene'):
                assets += self.dependencies.media_assets(campaign.id, kind, actor, request_id,
                                                         revealed_only=job['version'] == 'players')
        except AccountError:
            LOGGER.warning('journal_export.media_unavailable')
            return
        assets.sort(key=lambda a: (str(a.get('created_at')), str(a.get('id'))))
        covers = [a for a in assets if a.get('type') == 'cover'][:1]
        scenes = [a for a in assets if a.get('type') == 'scene'][:MAX_PICTURES]
        wanted = covers + scenes
        for index, asset in enumerate(wanted):
            if time.monotonic() - started > DEADLINE_S - 10:
                LOGGER.warning('journal_export.pictures_cut', extra={'kept': index, 'total': len(wanted)})
                break
            try:
                image = picture(self.dependencies.media_file(asset.get('url'), actor, request_id))
            except AccountError:
                image = None
            self._step(job, 45 + round(45 * (index + 1) / len(wanted)))
            if image is None:
                continue
            if asset in covers:
                book.cover = image
                continue
            chapter = self.chapter_of(book, _when(asset.get('created_at') or '1970-01-01T00:00:00+00:00'))
            if chapter is not None and len(chapter.pictures) < PICTURES_PER_CHAPTER:
                chapter.pictures.append(image)

    @staticmethod
    def chapter_of(book, created):
        """The last chapter that started before the image; an image older than the first session goes to it."""
        found = book.chapters[0] if book.chapters else None
        for chapter in book.chapters:
            if chapter.date <= created:
                found = chapter
        return found


def body_text(body, session_ref):
    return next((c.get('summary') for c in body['chapters'] if c['session_ref'] == session_ref), None)
