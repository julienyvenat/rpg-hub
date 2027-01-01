"""Versioned session lifecycle and current membership-filtered lobby presence."""
from datetime import datetime, timedelta
import logging
from uuid import uuid4

from sqlalchemy import Column, JSON, func
from sqlmodel import Field, Session, SQLModel, select

from .accounts import AccountError, BrowserSession, User, now, utc
from .campaigns import Membership
from .observability import bind
from .references import character_reference

LOGGER = logging.getLogger('rpg.hub')


class GameSession(SQLModel, table=True):
    id: str = Field(default_factory=lambda: 'session/'+str(uuid4()), primary_key=True)
    campaign_id: str = Field(foreign_key='campaign.id', index=True)
    names: dict = Field(sa_column=Column(JSON, nullable=False))
    scheduled_at: datetime
    state: str = 'planned'
    voice_enabled: bool = False
    version: int = 1


class SessionParticipant(SQLModel, table=True):
    session_id: str = Field(foreign_key='gamesession.id', primary_key=True)
    user_id: str = Field(foreign_key='user.id', primary_key=True)
    character_ref: str | None = None
    last_seen: datetime
    active: bool = True


NEXT_STATE = {'planned': 'open', 'open': 'running', 'running': 'closed'}


class Sessions:
    def __init__(self, accounts, campaigns, providers=None):
        self.accounts = accounts
        self.campaigns = campaigns
        self.providers = providers
        # Une seule partie active par MJ humain (ART-10) : Games.single_active, branché par l'API des parties. Hors
        # transaction : il interroge la table.
        self.before_start = None
        # Après la clôture (YVE-544) : la table de la séance est terminée au nom du MJ (Games.end_table). Hors transaction ;
        # son échec ne rouvre rien, les écrans de la table lisent aussi l'état du hub.
        self.after_close = None

    def member(self, db, actor, ident, gm=False):
        game = db.get(GameSession, ident)
        if game is None:
            raise AccountError('not_found', 404)
        bind(session_id=game.id)
        campaign, role = self.campaigns.member(db, actor, game.campaign_id, gm)
        return game, campaign, role

    def get(self, actor, ident):
        with Session(self.accounts.engine) as db:
            return self.member(db, actor, ident)

    def plan(self, actor, campaign_id, names, scheduled_at):
        if actor['token_use'] != 'user':
            raise AccountError('forbidden', 403)
        if scheduled_at.tzinfo is None or scheduled_at.utcoffset() is None:
            raise AccountError('timezone_required', 422)
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            self.campaigns.member(db, actor, campaign_id, gm=True)
            game = GameSession(campaign_id=campaign_id, names=names, scheduled_at=utc(scheduled_at))
            db.add(game)
            db.commit()
            db.refresh(game)
        if self.providers is not None:
            self.providers.session_planned(game)
        return game

    def list(self, actor, campaign_id, limit=50, offset=0):
        with Session(self.accounts.engine) as db:
            self.campaigns.member(db, actor, campaign_id)
            statement = select(GameSession).where(GameSession.campaign_id == campaign_id)
            total = db.exec(select(func.count()).select_from(statement.subquery())).one()
            rows = db.exec(statement.order_by(GameSession.scheduled_at, GameSession.id).offset(offset).limit(limit)).all()
            return rows, total

    def update(self, actor, ident, version, *, state=None, names=None, scheduled_at=None, voice_enabled=None,
               request_id=None):
        if actor['token_use'] != 'user':
            raise AccountError('forbidden', 403)
        # Le jeton de présence de la table ne fait que clore SA séance (« Terminer la séance » du MJ, YVE-544).
        if actor.get('purpose') is not None and (state != 'closed' or actor.get('session_ref') != ident or names is not None
                                                 or scheduled_at is not None or voice_enabled is not None):
            raise AccountError('forbidden', 403)
        if state == 'running' and self.before_start is not None:
            with Session(self.accounts.engine) as db:  # transition invalide : son refus, sans appeler la table
                game, _, _ = self.member(db, actor, ident, gm=True)
                if game.version != version:
                    raise AccountError('conflict', 409)
                if NEXT_STATE.get(game.state) != state:
                    raise AccountError('invalid_transition', 409)
            self.before_start(actor, ident, request_id or str(uuid4()))
        if scheduled_at is not None and (scheduled_at.tzinfo is None or scheduled_at.utcoffset() is None):
            raise AccountError('timezone_required', 422)
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            game, _, _ = self.member(db, actor, ident, gm=True)
            if game.version != version:
                raise AccountError('conflict', 409)
            if game.state == 'closed' or state is not None and NEXT_STATE.get(game.state) != state:
                raise AccountError('invalid_transition', 409)
            if scheduled_at is not None and game.state != 'planned':
                raise AccountError('schedule_locked', 409)
            if state == 'running' and self.providers is not None:
                self.providers.guard_start(db, game, self.campaigns.member(db, actor, game.campaign_id, True)[0])
            if state is not None:
                game.state = state
            if state == 'running':  # rôle observateur : l'opposition est close, les observateurs acceptés sont admis
                from .observers import admit  # observers importe sessions
                admit(db, game.campaign_id)
            if names is not None:
                game.names = names
            if scheduled_at is not None:
                game.scheduled_at = utc(scheduled_at)
            if voice_enabled is not None:
                game.voice_enabled = voice_enabled
            game.version += 1
            db.add(game)
            db.commit()
            db.refresh(game)
        if state == 'closed' and self.after_close is not None:
            try:
                self.after_close(actor, ident, request_id or str(uuid4()))
            except AccountError as error:
                LOGGER.warning('table end failed after closing %s: %s', ident, error.code)
        return game

    def presence(self, actor, ident, character_ref):
        if character_ref is not None:
            character_reference(character_ref)
        if actor['token_use'] != 'user':
            raise AccountError('forbidden', 403)
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            game, campaign, role = self.member(db, actor, ident)
            if game.state not in ('open', 'running'):
                raise AccountError('lobby_closed', 409)
            member = db.get(Membership, (campaign.id, actor['sub']))
            if actor.get('purpose') is not None:
                browser=db.get(BrowserSession,actor['browser_ref'])
                if (actor['session_ref']!=ident or browser is None or browser.user_id!=actor['sub']
                        or browser.revoked or utc(browser.expires_at)<=now()):
                    raise AccountError('forbidden',403)
                if actor.get('character_ref')!=member.character_ref:
                    raise AccountError('character_assignment_required',422)
            if member.character_ref != character_ref or role == 'player' and character_ref is None:
                raise AccountError('character_assignment_required', 422)
            participant = db.get(SessionParticipant, (ident, actor['sub']))
            if participant is None:
                participant = SessionParticipant(session_id=ident, user_id=actor['sub'], last_seen=now())
            participant.active = True
            participant.character_ref = character_ref
            participant.last_seen = now()
            db.add(participant)
            db.commit()
            db.refresh(participant)
            return participant

    def attendance(self, actor, ident):
        """Fiches présentes au moins une fois à la séance (XP-6 : les absents sont les autres fiches de la
        campagne). MJ humain ou service alloué ; les lignes de présence restent après la clôture."""
        with Session(self.accounts.engine) as db:
            game, campaign, _ = self.member(db, actor, ident, gm=True)
            refs = db.exec(select(SessionParticipant.character_ref).where(
                SessionParticipant.session_id == ident, SessionParticipant.character_ref != None)).all()
            return {'session_ref': game.id, 'campaign_ref': campaign.id, 'state': game.state,
                    'character_refs': sorted(set(refs))}

    def context(self, actor, ident, limit=50, offset=0):
        with Session(self.accounts.engine) as db:
            game, campaign, role = self.member(db, actor, ident)
            # Filter active users, membership and presence in SQL before count/pagination.
            statement = (select(SessionParticipant, Membership.role)
                         .join(User, User.id == SessionParticipant.user_id)
                         .join(Membership, (Membership.user_id == SessionParticipant.user_id) &
                               (Membership.campaign_id == campaign.id))
                         .where(SessionParticipant.session_id == ident, SessionParticipant.active == True,
                                User.active == True, Membership.active == True,
                                SessionParticipant.last_seen > now()-timedelta(seconds=90)))
            if game.state == 'closed':
                statement = statement.where(False)
            total = db.exec(select(func.count()).select_from(statement.subquery())).one()
            participants = db.exec(statement.order_by(SessionParticipant.user_id).offset(offset).limit(limit)).all()
            from .games import GameLobby  # games importe sessions
            lobby = db.get(GameLobby, ident)
            if lobby is None:  # séance suivante d'une partie : même campagne, même scénario
                lobby = db.exec(select(GameLobby).where(GameLobby.campaign_id == campaign.id)
                                .order_by(GameLobby.created_at.desc())).first()
            from .demo import DEMO_HOST  # demo importe games, qui importe sessions
            owner = db.get(User, campaign.owner_id)
            demo = owner is not None and owner.username == DEMO_HOST  # partie de démo : faux fournisseur permis (PRS-7)
            # FIP-21 : le fournisseur du MJ IA, sans montant, pour le salon et les écrans de la table.
            provider = self.providers.public_view(db, game, campaign) if self.providers is not None else None
            # ME-15 : la table donne les boutons de l'hôte à son remplaçant quand il se déconnecte.
            host = {'user_id': lobby.host_id, 'substitute_id': lobby.substitute_id} if lobby else None
            return game, campaign, role, lobby.scenario_ref if lobby else None, demo, provider, host, participants, total
