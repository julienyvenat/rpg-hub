"""Co-création d'univers (CDC « Créer un univers par chat », lot 1 : UC-4).

Le codex garde l'univers et son créateur (`owner_sub`). Le hub garde les CO-CRÉATEURS que le créateur invite, comme il
garde les membres des campagnes :
- invitation à usage unique (7 jours), créée seulement par le créateur de l'univers ; le hub le vérifie auprès du codex,
  avec un jeton utilisateur neuf du créateur (jamais un droit du hub) ;
- un co-créateur a les mêmes droits de création et de modification que le créateur sur CET univers, et aucun autre :
  ni les réglages de l'univers (droits MJ, campagnes), ni les invitations ;
- les jetons utilisateur du codex portent la liste des univers co-créés (claim `universes`) ; le codex revérifie le rôle
  COURANT auprès du hub (`/api/v1/identity/universe-check`) à chaque accès : un retrait prend effet immédiatement.

Partage d'univers (CDC « Partage d'univers, monde partagé et co-création », lot 0 : PU-1, PU-3). Le codex garde le
niveau de partage et les personnes choisies ; le hub les règle pour le créateur et porte les LIENS DE PARTAGE : à usage
unique (7 jours), pour l'univers ou un de ses scénarios. À l'acceptation, le hub ajoute la personne dans le codex avec
un jeton neuf du créateur, s'il l'est toujours.

Co-création (même CDC, lot 2 : PU-17, PU-20). Une invitation porte un RÔLE : co-créateur (modifie tout directement) ou
contributeur (propose ; le codex met ses écritures en attente de la validation du créateur ou d'un co-créateur). Le rôle
voyage dans le claim `universes` et dans la vérification du rôle courant. Crédits : le créateur et tous les invités,
lisibles par quiconque lit l'univers dans le codex.
"""
from datetime import datetime, timedelta
import re
import secrets

from sqlalchemy import func
from sqlmodel import Field, Session, SQLModel, select

from .accounts import AccountError, User, digest, now, utc

UNIVERSE = re.compile(r'universe/[a-z0-9]+(?:[_-][a-z0-9]+)*\Z')
SCENARIO = re.compile(r'scenario/[a-z0-9]+(?:[_-][a-z0-9]+)*\Z')
INVITATION_DAYS = 7
MAX_CO_CREATORS = 20  # par univers
MAX_CO_CREATED = 100  # par membre : borne la taille du claim `universes` des jetons du codex
MAX_OPEN_INVITATIONS = 10  # codes non utilisés et non expirés, par univers
ROLES = ('co_creator', 'contributor')


class UniverseCoCreator(SQLModel, table=True):
    universe_id: str = Field(primary_key=True)  # identifiant du codex : universe/<slug>
    user_id: str = Field(foreign_key='user.id', primary_key=True, index=True)
    invited_by: str = Field(foreign_key='user.id')
    active: bool = True
    role: str = 'co_creator'  # ou 'contributor' (PU-17)
    created_at: datetime = Field(default_factory=now)


class UniverseInvitation(SQLModel, table=True):
    token_hash: str = Field(primary_key=True)
    universe_id: str = Field(index=True)
    creator_id: str = Field(foreign_key='user.id')
    expires_at: datetime
    used: bool = False
    role: str = 'co_creator'


class UniverseShareLink(SQLModel, table=True):  # type: ignore[call-arg]
    """Lien de partage d'un univers ou d'un de ses scénarios (``scenario_id``), créé par son créateur (PU-1, PU-3)."""
    token_hash: str = Field(primary_key=True)
    universe_id: str = Field(index=True)
    scenario_id: str | None = None
    creator_id: str = Field(foreign_key='user.id')
    expires_at: datetime
    used: bool = False


def scenario_id(value):
    if value is not None and (not isinstance(value, str) or len(value) > 128 or not SCENARIO.match(value)):
        raise AccountError('validation_error', 422)
    return value


def universe_id(value):
    if not isinstance(value, str) or len(value) > 128 or not UNIVERSE.match(value):
        raise AccountError('validation_error', 422)
    return value


class Universes:
    def __init__(self, accounts, platform):
        self.accounts, self.platform = accounts, platform
        self.library = None  # posée par `Library` : publication, avis et modération (lot 4)

    # -- Créateur (vérifié par le codex) -------------------------------------------------------------------------------

    def _owner(self, user_id, ident, request_id):
        """Vrai seulement si le codex répond que ce membre est le créateur de l'univers (refus amont : faux)."""
        try:
            context = self.platform.call('codex', 'GET', '/api/v1/universes/'+ident.removeprefix('universe/')
                                         + '/studio-context', user_id, request_id)
        except AccountError as exc:
            if exc.code == 'dependency_refused':
                return False
            raise
        return context.get('owner') is True

    def _require_owner(self, user, ident, request_id):
        if not self._owner(user.id, universe_id(ident), request_id):
            raise AccountError('not_found', 404)  # univers étranger ou inconnu : même réponse

    # -- Claims et vérification par le codex ---------------------------------------------------------------------------

    def claims(self, session, user):
        rows = session.exec(select(UniverseCoCreator).where(UniverseCoCreator.user_id == user.id,
                                                            UniverseCoCreator.active == True)  # noqa: E712
                            .order_by(UniverseCoCreator.universe_id).limit(MAX_CO_CREATED)).all()
        return {row.universe_id: row.role for row in rows}

    def check(self, caller, subject, ident):
        """Rôle COURANT d'un membre sur un univers, pour un service autorisé (hub:membership et appartenance globale)."""
        from rpg_hub.identity.issuer import ServiceClient
        if caller['token_use'] != 'service' or 'hub:membership' not in caller['scope']:
            raise AccountError('forbidden', 403)
        universe_id(ident)
        with Session(self.accounts.engine) as session:
            client = session.get(ServiceClient, caller['sub'].removeprefix('service/'))
            if (client is None or not client.active or 'hub:membership' not in client.grants.get('rpg-hub', [])
                    or not client.global_membership):
                raise AccountError('forbidden', 403)
            row = session.get(UniverseCoCreator, (ident, subject)) if subject.startswith('user/') else None
            user = session.get(User, subject) if row is not None else None
            active = row is not None and row.active and user is not None and user.active
            return {'subject': subject, 'universe_id': ident, 'active': active, 'role': row.role if active else None}

    # -- Invitations ---------------------------------------------------------------------------------------------------

    def invite(self, user, ident, request_id, role='co_creator'):
        if role not in ROLES:
            raise AccountError('validation_error', 422)
        self._require_owner(user, ident, request_id)
        token = secrets.token_urlsafe(32)
        expires = now()+timedelta(days=INVITATION_DAYS)
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            if len(self._open(session, ident)) >= MAX_OPEN_INVITATIONS:
                raise AccountError('invitation_limit', 409)
            session.add(UniverseInvitation(token_hash=digest(token), universe_id=ident, creator_id=user.id,
                                           expires_at=expires, role=role))
            session.commit()
        return {'token': token, 'universe_id': ident, 'role': role, 'expires_at': expires.isoformat()}

    @staticmethod
    def _open(session, ident):
        rows = session.exec(select(UniverseInvitation).where(UniverseInvitation.universe_id == ident,
                                                             UniverseInvitation.used == False)).all()  # noqa: E712
        return [row for row in rows if utc(row.expires_at) > now()]

    def accept(self, user, token, request_id):
        with Session(self.accounts.engine) as session:
            invitation = session.get(UniverseInvitation, digest(token))
            creator = session.get(User, invitation.creator_id) if invitation else None
            if (invitation is None or invitation.used or utc(invitation.expires_at) <= now() or creator is None
                    or not creator.active):
                raise AccountError('invitation_invalid', 403)
            ident, creator_id, role = invitation.universe_id, invitation.creator_id, invitation.role
        # L'invitation ne vaut que si son auteur est TOUJOURS le créateur de l'univers.
        if not self._owner(creator_id, ident, request_id):
            raise AccountError('invitation_invalid', 403)
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            invitation = session.get(UniverseInvitation, digest(token))
            if invitation is None or invitation.used or utc(invitation.expires_at) <= now():
                raise AccountError('invitation_invalid', 403)
            invitation.used = True
            session.add(invitation)
            if user.id != creator_id:  # le créateur qui ouvre son propre lien ne devient pas co-créateur
                row = session.get(UniverseCoCreator, (ident, user.id))
                if row is None or not row.active:
                    count = session.exec(select(func.count()).select_from(UniverseCoCreator).where(
                        UniverseCoCreator.universe_id == ident, UniverseCoCreator.active == True)).one()  # noqa: E712
                    mine = session.exec(select(func.count()).select_from(UniverseCoCreator).where(
                        UniverseCoCreator.user_id == user.id, UniverseCoCreator.active == True)).one()  # noqa: E712
                    if count >= MAX_CO_CREATORS or mine >= MAX_CO_CREATED:
                        raise AccountError('co_creator_limit', 409)
                row = row or UniverseCoCreator(universe_id=ident, user_id=user.id, invited_by=creator_id)
                row.active, row.invited_by, row.created_at, row.role = True, creator_id, now(), role
                session.add(row)
            session.commit()
        return {'universe_id': ident, 'role': role}

    # -- Liste et retrait ----------------------------------------------------------------------------------------------

    def co_creators(self, user, ident, request_id):
        self._require_owner(user, ident, request_id)
        with Session(self.accounts.engine) as session:
            rows = session.exec(select(UniverseCoCreator, User).join(User, User.id == UniverseCoCreator.user_id).where(
                UniverseCoCreator.universe_id == ident, UniverseCoCreator.active == True)  # noqa: E712
                .order_by(User.username)).all()
            return {'universe_id': ident, 'items': [{'user_id': row.user_id, 'username': member.username, 'role': row.role,
                                                     'since': utc(row.created_at).isoformat()} for row, member in rows]}

    def credits(self, user, ident, request_id):
        """Crédits de l'univers (PU-13, PU-20) : son créateur, puis ses co-créateurs et contributeurs. Pour quiconque lit
        l'univers dans le codex (créateur, invités, membres qui l'ont reçu), sinon `404`."""
        try:
            universe = self.platform.call('codex', 'GET', '/api/v1/universes/'+universe_id(ident).removeprefix('universe/'),
                                          user.id, request_id)
        except AccountError as exc:
            if exc.code == 'dependency_refused':
                raise AccountError('not_found', 404) from None
            raise
        owner = universe.get('owner_sub') if isinstance(universe, dict) else None
        if owner is None:  # membre qui a reçu l'univers : sa vue ne le dit pas, sa liste le crédite (PU-13)
            listed = self.platform.call('codex', 'GET', '/api/v1/universes', user.id, request_id,
                                        params={'lang': 'fr', 'limit': 200})
            owner = next((item.get('owner_sub') for item in listed.get('items', [])
                          if isinstance(item, dict) and item.get('id') == ident), None)
        with Session(self.accounts.engine) as session:
            creator = session.get(User, owner) if isinstance(owner, str) else None
            rows = session.exec(select(UniverseCoCreator, User).join(User, User.id == UniverseCoCreator.user_id).where(
                UniverseCoCreator.universe_id == ident, UniverseCoCreator.active == True,  # noqa: E712
                User.active == True).order_by(UniverseCoCreator.created_at, User.username)).all()  # noqa: E712
            team = [(row.role, member.username) for row, member in rows]
        return {'universe_id': ident, 'creator': creator.username if creator is not None else None,
                'co_creators': [name for role, name in team if role == 'co_creator'],
                'contributors': [name for role, name in team if role == 'contributor']}

    def mine(self, user):
        with Session(self.accounts.engine) as session:
            rows = session.exec(select(UniverseCoCreator, User).join(User, User.id == UniverseCoCreator.invited_by).where(
                UniverseCoCreator.user_id == user.id, UniverseCoCreator.active == True)  # noqa: E712
                .order_by(UniverseCoCreator.universe_id)).all()
            return {'items': [{'universe_id': row.universe_id, 'invited_by': creator.username, 'role': row.role,
                               'since': utc(row.created_at).isoformat()} for row, creator in rows]}

    def remove(self, user, ident, target, request_id):
        """Le créateur retire un co-créateur ; un co-créateur peut se retirer lui-même."""
        universe_id(ident)
        if target != user.id:
            self._require_owner(user, ident, request_id)
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            row = session.get(UniverseCoCreator, (ident, target))
            if row is None or not row.active:
                raise AccountError('not_found', 404)
            row.active = False
            session.add(row)
            if target != user.id:  # un membre retiré ne revient pas avec un autre code déjà transmis
                for invitation in self._open(session, ident):
                    invitation.used = True
                    session.add(invitation)
            session.commit()

    # -- Partage d'univers (lot 0) -------------------------------------------------------------------------------------

    def _codex_sharing(self, user_id, ident, method, suffix='', **kwargs):
        return self.platform.call('codex', method, '/api/v1/universes/'+ident.removeprefix('universe/')+'/sharing'+suffix,
                                  user_id, kwargs.pop('request_id'), **kwargs)

    def sharing(self, user, ident, request_id):
        """Niveau de partage, personnes choisies (avec leur nom) et scénarios partagés à part, pour le créateur."""
        self._require_owner(user, ident, request_id)
        data = self._codex_sharing(user.id, ident, 'GET', request_id=request_id)
        subjects = set(data.get('recipients') or []) | {sub for item in data.get('scenarios') or []
                                                        for sub in item.get('recipients') or []}
        with Session(self.accounts.engine) as session:
            names = {row.id: row.username for row in session.exec(select(User).where(User.id.in_(sorted(subjects))))}

        def people(values):
            return [{'user_id': sub, 'username': names.get(sub)} for sub in values or [] if isinstance(sub, str)]
        return {'universe_id': ident, 'level': data.get('level', 'private'), 'recipients': people(data.get('recipients')),
                'publications': self.library.publications(ident),
                'scenarios': [{'scenario_id': item.get('scenario_id'), 'level': item.get('level', 'private'),
                               'recipients': people(item.get('recipients'))} for item in data.get('scenarios') or []]}

    def set_sharing(self, user, ident, level, scenario, request_id, rights_declaration=False):
        """`public` publie dans la bibliothèque (lot 4) : seulement avec la déclaration de droits du créateur (PU-23)."""
        self._require_owner(user, ident, request_id)
        resource = scenario_id(scenario)
        self.library.check_publish(ident, resource or '', level, rights_declaration)
        data = self._codex_sharing(user.id, ident, 'PUT', request_id=request_id,
                                   body={'level': level, 'scenario_id': resource})
        if not self.library.record(user.id, ident, resource or '', level):
            self._codex_sharing(user.id, ident, 'PUT', request_id=request_id, body={'level': 'private', 'scenario_id': resource})
            raise AccountError('withdrawn', 409)
        return data

    def _level(self, user_id, ident, scenario, request_id):
        data = self._codex_sharing(user_id, ident, 'GET', request_id=request_id)
        return data.get('level') if scenario is None else next(
            (item.get('level') for item in data.get('scenarios') or [] if item.get('scenario_id') == scenario), None)

    def share_link(self, user, ident, scenario, request_id):
        self._require_owner(user, ident, request_id)
        scenario_id(scenario)
        # Un lien vers un univers (ou un scénario) encore privé ne donnerait rien : le créateur choisit d'abord un niveau.
        if self._level(user.id, ident, scenario, request_id) not in ('people', 'public'):
            raise AccountError('sharing_private', 409)
        token = secrets.token_urlsafe(32)
        expires = now()+timedelta(days=INVITATION_DAYS)
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            if len(self._open_links(session, ident)) >= MAX_OPEN_INVITATIONS:
                raise AccountError('invitation_limit', 409)
            session.add(UniverseShareLink(token_hash=digest(token), universe_id=ident, scenario_id=scenario,
                                          creator_id=user.id, expires_at=expires))
            session.commit()
        return {'token': token, 'universe_id': ident, 'scenario_id': scenario, 'expires_at': expires.isoformat()}

    @staticmethod
    def _open_links(session, ident):
        rows = session.exec(select(UniverseShareLink).where(UniverseShareLink.universe_id == ident,
                                                            UniverseShareLink.used == False)).all()  # noqa: E712
        return [row for row in rows if utc(row.expires_at) > now()]

    def accept_share(self, user, token, request_id):
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            link = session.get(UniverseShareLink, digest(token))
            creator = session.get(User, link.creator_id) if link else None
            if link is None or link.used or utc(link.expires_at) <= now() or creator is None or not creator.active:
                raise AccountError('invitation_invalid', 403)
            link.used = True  # usage unique, même si la suite échoue : le créateur en crée un autre
            session.add(link)
            session.commit()
            ident, scenario, creator_id = link.universe_id, link.scenario_id, link.creator_id
        # Le lien ne vaut que si son auteur est TOUJOURS le créateur de l'univers.
        if not self._owner(creator_id, ident, request_id):
            raise AccountError('invitation_invalid', 403)
        if user.id != creator_id:  # le créateur qui ouvre son propre lien ne s'ajoute pas
            if self._level(creator_id, ident, scenario, request_id) not in ('people', 'public'):
                raise AccountError('invitation_invalid', 403)  # repassé en privé depuis : le lien ne donne plus rien
            self._codex_sharing(creator_id, ident, 'POST', '/recipients', request_id=request_id,
                                body={'user_sub': user.id, 'scenario_id': scenario})
        return {'universe_id': ident, 'scenario_id': scenario}

    def remove_recipient(self, user, ident, target, scenario, request_id):
        self._require_owner(user, ident, request_id)
        scenario_id(scenario)
        self._codex_sharing(user.id, ident, 'DELETE', '/recipients/'+target.removeprefix('user/'), request_id=request_id,
                            params={'scenario_id': scenario} if scenario else None)
        with Session(self.accounts.engine) as session:  # une personne retirée ne revient pas avec un lien déjà transmis
            self.accounts.transaction(session)
            for link in self._open_links(session, ident):
                link.used = True
                session.add(link)
            session.commit()
