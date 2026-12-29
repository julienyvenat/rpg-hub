"""Bibliothèque publique d'univers (CDC « Partage d'univers, monde partagé et co-création », lot 4 : PU-22 à PU-25).

Le codex garde le contenu et le niveau de partage ; il sert la fiche d'aperçu des univers et scénarios `public`
(`GET /api/v1/library`). Le hub garde ce qui fait d'une publication une publication de la bibliothèque :
- la DÉCLARATION DE DROITS du créateur (PU-23), date et membre, sans laquelle rien ne passe en `public` ;
- les AVIS et le nombre de campagnes jouées (PU-25) ;
- les SIGNALEMENTS, visibles de l'admin seul, et ses décisions (PU-24) : retrait, avertissement, classement.

La bibliothèque ne montre que ce que le codex rend `public` ET que le hub a publié avec une déclaration non retirée :
une fiche, un scénario ou un champ que le hub ne connaît pas n'en sort jamais.
"""
from datetime import datetime
import re
from uuid import uuid4

from sqlalchemy import func
from sqlmodel import Field, Session, SQLModel, select

from .accounts import AccountError, User, now, utc
from .campaigns import Campaign
from .platform import text as text_value
from .universes import scenario_id, universe_id

REASONS = ('rights', 'content', 'other')  # droits d'auteur, contenu inapproprié, autre
DECISIONS = {'withdraw': 'withdrawn', 'warn': 'warned', 'dismiss': 'dismissed'}
MAX_OPEN_REPORTS = 50  # par membre
THEME = re.compile(r'[a-z0-9_-]{1,64}\Z')


class UniversePublication(SQLModel, table=True):  # type: ignore[call-arg]
    """Univers (`resource_id` vide) ou scénario publié, avec la déclaration de droits de son créateur (PU-23)."""
    universe_id: str = Field(primary_key=True)
    resource_id: str = Field(primary_key=True, default='')
    creator_id: str = Field(foreign_key='user.id')
    status: str = 'published'  # published | unpublished | withdrawn
    declared_at: datetime = Field(default_factory=now)
    warning: str | None = None
    warned_at: datetime | None = None
    withdrawn_at: datetime | None = None


class UniverseReview(SQLModel, table=True):  # type: ignore[call-arg]
    universe_id: str = Field(primary_key=True)
    user_id: str = Field(foreign_key='user.id', primary_key=True)
    rating: int
    comment: str = ''
    at: datetime = Field(default_factory=now)


class UniverseReport(SQLModel, table=True):  # type: ignore[call-arg]
    id: str = Field(default_factory=lambda: 'report/'+str(uuid4()), primary_key=True)
    universe_id: str = Field(index=True)
    resource_id: str = ''
    reporter_id: str = Field(foreign_key='user.id')
    reason: str
    comment: str = ''
    at: datetime = Field(default_factory=now)
    status: str = Field(default='open', index=True)  # open | withdrawn | warned | dismissed
    handled_by: str | None = Field(default=None, foreign_key='user.id')
    handled_at: datetime | None = None


class Library:
    def __init__(self, accounts, platform, universes):
        self.accounts, self.platform, self.universes = accounts, platform, universes
        universes.library = self

    # -- Publication (PU-23) -------------------------------------------------------------------------------------------

    def check_publish(self, ident, resource, level, declared):
        """Appelé avant que le codex passe un univers ou un scénario en `public`."""
        if level != 'public':
            return
        if declared is not True:
            raise AccountError('rights_declaration_required', 422)
        with Session(self.accounts.engine) as session:
            for key in {'', resource}:
                row = session.get(UniversePublication, (ident, key))
                if row is not None and row.status == 'withdrawn':
                    raise AccountError('withdrawn', 409)  # retiré par la modération : pas de nouvelle publication

    def record(self, user_id, ident, resource, level):
        """Appelé une fois le niveau posé dans le codex : garde la déclaration (date, membre) ou dépublie. Faux si la
        modération a retiré la publication entre-temps."""
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            row = session.get(UniversePublication, (ident, resource))
            if row is not None and row.status == 'withdrawn':
                return False  # retiré pendant l'appel au codex : la modération l'emporte
            if level == 'public':
                row = row or UniversePublication(universe_id=ident, resource_id=resource, creator_id=user_id)
                row.creator_id, row.status, row.declared_at = user_id, 'published', now()
                session.add(row)
            elif row is not None and row.status == 'published':
                row.status = 'unpublished'
                session.add(row)
            session.commit()
        return True

    def publications(self, ident):
        """Ce que le créateur voit de l'état de ses publications : statut et avertissement de la modération."""
        with Session(self.accounts.engine) as session:
            rows = session.exec(select(UniversePublication).where(UniversePublication.universe_id == ident)
                                .order_by(UniversePublication.resource_id)).all()
            return [{'scenario_id': row.resource_id or None, 'status': row.status, 'declared_at': utc(row.declared_at).isoformat(),
                     'warning': row.warning, 'warned_at': utc(row.warned_at).isoformat() if row.warned_at else None}
                    for row in rows]

    # -- Parcours (PU-22) ----------------------------------------------------------------------------------------------

    def browse(self, user, genre, limit, offset, request_id):
        data = self.platform.call('codex', 'GET', '/api/v1/library', user.id, request_id,
                                  params={'lang': 'fr', 'limit': 200, **({'genre': genre} if genre else {})})
        with Session(self.accounts.engine) as session:
            published = {(row.universe_id, row.resource_id) for row in session.exec(
                select(UniversePublication).where(UniversePublication.status == 'published'))}
            items = []
            for raw in data.get('items') or []:
                if not isinstance(raw, dict):
                    continue
                ident = raw.get('id')
                if (not isinstance(ident, str) or raw.get('share_level') != 'public' or (ident, '') not in published
                        or not self._valid(universe_id, ident)):
                    continue
                items.append(self._card(raw, ident, published))
            orphans = [self._scenario(raw, published) for raw in data.get('orphan_scenarios') or []
                       if isinstance(raw, dict) and isinstance(raw.get('universe_id'), str)
                       and (raw['universe_id'], raw.get('id')) in published
                       and (raw['universe_id'], '') not in published]
            ids = [item['universe_id'] for item in items]
            stats = self._stats(session, ids)
            names = {row.id: row.username for row in session.exec(select(User).where(
                User.id.in_(sorted({item['creator'] for item in items if item['creator']}))))}
        for item in items:
            item.update(stats[item['universe_id']])
            item['creator'] = {'user_id': item['creator'], 'username': names.get(item['creator'])}
        total = len(items)
        return {'items': items[offset:offset+limit], 'orphan_scenarios': orphans, 'total': total, 'limit': limit,
                'offset': offset}

    @staticmethod
    def _valid(check, value):
        try:
            check(value)
        except AccountError:
            return False
        return True

    def _scenario(self, raw, published):
        ident = raw.get('universe_id')
        out = {'scenario_id': raw.get('id'), 'name': text_value(raw.get('name')) or raw.get('id'),
               'summary': text_value(raw.get('summary')),
               'sensitive_themes': self._themes(raw.get('sensitive_themes'))}
        return {'universe_id': ident, **out}

    @staticmethod
    def _themes(values):
        themes = []
        for value in values if isinstance(values, list) else []:
            theme = value.get('theme') if isinstance(value, dict) else value
            if isinstance(theme, str) and THEME.match(theme) and theme not in themes:
                themes.append(theme)
        return themes

    def _card(self, raw, ident, published):
        scenarios = [self._scenario({**item, 'universe_id': ident}, published) for item in raw.get('scenarios') or []
                     if isinstance(item, dict) and self._valid(scenario_id, item.get('id'))
                     and (ident, item.get('id')) in published]
        themes = []
        for scenario in scenarios:
            themes += [theme for theme in scenario['sensitive_themes'] if theme not in themes]
        genres = [g for g in raw.get('genre') or [] if isinstance(g, str) and THEME.match(g)]
        systems = [s for s in (raw.get('edition_id'), raw.get('rules_system')) if isinstance(s, str)]
        level = raw.get('recommended_level')
        return {'universe_id': ident, 'name': text_value(raw.get('name')) or ident,
                'summary': text_value(raw.get('description')), 'genre': genres,
                'cover': raw['cover'] if isinstance(raw.get('cover'), str) else None, 'sensitive_themes': themes,
                'recommended_level': level if isinstance(level, int) and not isinstance(level, bool) else None,
                'systems': systems, 'creator': raw.get('owner_sub') if isinstance(raw.get('owner_sub'), str) else None,
                'scenarios': scenarios}

    @staticmethod
    def _stats(session, idents):
        """Avis et nombre de campagnes jouées (PU-25) : campagnes du hub rattachées à l'univers."""
        stats = {ident: {'rating': None, 'reviews': 0, 'campaigns': 0} for ident in idents}
        for ident, average, count in session.exec(select(UniverseReview.universe_id, func.avg(UniverseReview.rating),
                                                         func.count()).where(UniverseReview.universe_id.in_(idents))
                                                  .group_by(UniverseReview.universe_id)):
            stats[ident].update(rating=round(float(average), 1), reviews=count)
        for ref, count in session.exec(select(Campaign.universe_ref, func.count()).where(
                Campaign.universe_ref.in_(['codex:'+ident for ident in idents])).group_by(Campaign.universe_ref)):
            stats[ref.removeprefix('codex:')]['campaigns'] = count
        return stats

    # -- Avis (PU-25) --------------------------------------------------------------------------------------------------

    def _published(self, session, ident):
        row = session.get(UniversePublication, (universe_id(ident), ''))
        if row is None or row.status != 'published':
            raise AccountError('not_found', 404)  # jamais publié, dépublié ou retiré : même réponse
        return row

    def review(self, user, ident, rating, comment):
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            if self._published(session, ident).creator_id == user.id:
                raise AccountError('forbidden', 403)  # pas d'avis sur son propre univers
            row = session.get(UniverseReview, (ident, user.id)) or UniverseReview(universe_id=ident, user_id=user.id,
                                                                                  rating=rating)
            row.rating, row.comment, row.at = rating, comment, now()
            session.add(row)
            session.commit()
        return {'universe_id': ident, 'rating': rating, 'comment': comment}

    def withdraw_review(self, user, ident):
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            row = session.get(UniverseReview, (universe_id(ident), user.id))
            if row is None:
                raise AccountError('not_found', 404)
            session.delete(row)
            session.commit()

    def reviews(self, ident, limit=20):
        with Session(self.accounts.engine) as session:
            self._published(session, ident)
            rows = session.exec(select(UniverseReview, User).join(User, User.id == UniverseReview.user_id).where(
                UniverseReview.universe_id == ident).order_by(UniverseReview.at.desc()).limit(limit)).all()
            return {'universe_id': ident, 'items': [{'user_id': row.user_id, 'username': member.username,
                                                     'rating': row.rating, 'comment': row.comment,
                                                     'at': utc(row.at).isoformat()} for row, member in rows]}

    # -- Signalement (PU-24) -------------------------------------------------------------------------------------------

    def report(self, user, ident, scenario, reason, comment):
        resource = scenario_id(scenario) or ''
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            self._published(session, ident)
            target = session.get(UniversePublication, (ident, resource)) if resource else None
            if resource and (target is None or target.status != 'published'):
                raise AccountError('not_found', 404)
            opened = session.exec(select(UniverseReport).where(UniverseReport.reporter_id == user.id,
                                                               UniverseReport.status == 'open')).all()
            if any(row.universe_id == ident and row.resource_id == resource for row in opened):
                return {'status': 'ok'}  # déjà signalé : sans doublon, sans rien révéler
            if len(opened) >= MAX_OPEN_REPORTS:
                raise AccountError('report_limit', 409)
            session.add(UniverseReport(universe_id=ident, resource_id=resource, reporter_id=user.id, reason=reason,
                                       comment=comment))
            session.commit()
        return {'status': 'ok'}

    # -- Modération (admin) --------------------------------------------------------------------------------------------

    def reports(self, status='open'):
        with Session(self.accounts.engine) as session:
            query = select(UniverseReport).order_by(UniverseReport.at)
            if status != 'all':
                query = query.where(UniverseReport.status == status)
            rows = session.exec(query.limit(200)).all()
            ids = {sub for row in rows for sub in (row.reporter_id, row.handled_by) if sub}
            names = {row.id: row.username for row in session.exec(select(User).where(User.id.in_(sorted(ids))))}
            out = []
            for row in rows:
                target = session.get(UniversePublication, (row.universe_id, row.resource_id))
                out.append({'id': row.id, 'universe_id': row.universe_id, 'scenario_id': row.resource_id or None,
                            'reporter': names.get(row.reporter_id), 'reason': row.reason, 'comment': row.comment,
                            'at': utc(row.at).isoformat(), 'status': row.status,
                            'handled_by': names.get(row.handled_by or ''),
                            'publication': target.status if target else None,
                            'creator_id': target.creator_id if target else None})
            return {'items': out}

    def decide(self, admin, report_id, decision, note, request_id):
        """Retrait, avertissement ou classement d'un signalement. Un retrait vaut pour l'univers entier (ses scénarios
        publics avec lui) ou pour le seul scénario signalé ; il vaut aussi pour les autres signalements ouverts de la
        même cible."""
        if decision not in DECISIONS:
            raise AccountError('validation_error', 422)
        withdrawn = []
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            report = session.get(UniverseReport, report_id)
            if report is None or report.status != 'open':
                raise AccountError('not_found', 404)
            ident, resource = report.universe_id, report.resource_id
            if decision == 'warn':
                target = session.get(UniversePublication, (ident, resource))
                if target is None or target.status != 'published':
                    raise AccountError('conflict', 409)
                target.warning, target.warned_at = note or 'Votre publication a été signalée : merci de la revoir.', now()
                session.add(target)
            if decision == 'withdraw':
                rows = session.exec(select(UniversePublication).where(
                    UniversePublication.universe_id == ident, UniversePublication.status != 'withdrawn')).all()
                for row in rows:  # même dépubliée entre-temps, la cible ne peut plus être republiée
                    if not resource or row.resource_id == resource:
                        if row.status == 'published':
                            withdrawn.append((row.creator_id, row.resource_id))
                        row.status, row.withdrawn_at = 'withdrawn', now()
                        session.add(row)
            for other in session.exec(select(UniverseReport).where(
                    UniverseReport.universe_id == ident, UniverseReport.status == 'open')):
                if other.id == report.id or decision != 'dismiss' and (
                        other.resource_id == resource or decision == 'withdraw' and not resource):
                    other.status, other.handled_by, other.handled_at = DECISIONS[decision], admin.id, now()
                    session.add(other)
            session.commit()
        # Le niveau repasse en privé dans le codex, avec le jeton du créateur ; la bibliothèque n'attend pas : elle ne
        # montre déjà plus la publication retirée.
        private = True
        for creator, key in withdrawn:
            try:
                self.platform.call('codex', 'PUT', '/api/v1/universes/'+ident.removeprefix('universe/')+'/sharing',
                                   creator, request_id, body={'level': 'private', 'scenario_id': key or None})
            except AccountError:
                private = False
        return {'status': DECISIONS[decision], 'codex_private': private if withdrawn else None}
