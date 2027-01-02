"""Current membership is authoritative; JWT campaign claims never grant access."""
from datetime import datetime,timedelta
import secrets
from uuid import uuid4

from sqlalchemy import Column,JSON,and_,case,func
from sqlmodel import Field,Session,SQLModel,select

from .accounts import AccountError,User,digest,now,utc
from .references import character_reference
from rpg_hub.identity.issuer import ServiceClient


class Campaign(SQLModel,table=True):
    id: str = Field(default_factory=lambda:'campaign/'+str(uuid4()),primary_key=True)
    owner_id: str = Field(foreign_key='user.id',index=True)
    names: dict = Field(sa_column=Column(JSON,nullable=False))
    universe_ref: str
    edition_id: str
    gm_type: str = 'human'
    version: int = 1
    # Point de départ de la version d'univers de la campagne (mémoire de campagne, MC-13) : 'base' ou la campagne
    # précédente du même univers dont elle reprend la version (mêmes joueurs). None : campagne d'avant les versions.
    universe_version: str|None = None
    # Progression (CDC XP et montée de niveau, XP-1, XP-6, XP-9) : XP ou jalons, XP des absents, points de vie
    # à la montée de niveau (moyenne ou lancer). Choisie à la création, modifiable entre deux séances.
    progression_mode: str = 'xp'
    absents_included: bool = True
    hit_points_mode: str = 'average'
    # Fin de la campagne (CDC Exports PDF, PDF-9) : posée une fois par le MJ, elle déclenche le journal souvenir.
    ended_at: datetime|None = None
    # Création (YVE-572) : ordre de « Vos campagnes », la plus récente d'abord. NULL pour une campagne d'avant la colonne.
    created_at: datetime|None = Field(default_factory=now,index=True)


PROGRESSION_DEFAULT={'mode':'xp','absents_included':True,'hit_points':'average'}


class Membership(SQLModel,table=True):
    campaign_id: str = Field(foreign_key='campaign.id',primary_key=True)
    user_id: str = Field(foreign_key='user.id',primary_key=True)
    role: str = 'player'
    active: bool = True
    character_ref: str|None = None


class CampaignInvitation(SQLModel,table=True):
    token_hash: str = Field(primary_key=True)
    campaign_id: str = Field(foreign_key='campaign.id')
    creator_id: str = Field(foreign_key='user.id')
    expires_at: datetime
    used: bool = False


def service_allocated(client,campaign_id):
    """Whether a service client acts as gm on this campaign: per-campaign allocation, or the operator's
    explicit all_campaigns opt-in. The CURRENT client row is authoritative (token claims may lag by
    5 min): a game launched after the token was issued (P-2) is already there, and a removal is
    immediate. Same role and same grants either way; no user right."""
    if client is None or not client.active:
        return False
    return client.all_campaigns is True or client.campaigns.get(campaign_id)=='gm'


class Campaigns:
    def __init__(self,accounts):
        self.accounts=accounts
        from .sessions import GameSession,SessionParticipant

    def claims(self,session,user):
        rows=session.exec(select(Membership).where(Membership.user_id==user.id,Membership.active==True)).all()
        return {row.campaign_id:row.role for row in rows}

    def member(self,session,actor,campaign_id,gm=False):
        campaign=session.get(Campaign,campaign_id)
        if campaign is None:
            raise AccountError('not_found',404)
        if actor['token_use']=='service':
            client=session.get(ServiceClient,actor['sub'].removeprefix('service/'))
            if not service_allocated(client,campaign_id):
                raise AccountError('not_found',404)
            return campaign,'gm'
        user=session.get(User,actor['sub'])
        member=session.get(Membership,(campaign_id,actor['sub']))
        if user is None or not user.active or member is None or not member.active or gm and member.role!='gm':
            raise AccountError('not_found',404)
        return campaign,member.role

    def version_sources(self,actor,universe_ref,edition_id=None):
        """Campagnes précédentes dont la version d'univers peut servir de point de départ (MC-13) : même univers
        (et même édition), l'acteur y est MJ actif. Lecture locale au hub, aucun appel sortant."""
        if actor['token_use']!='user':
            raise AccountError('forbidden',403)
        with Session(self.accounts.engine) as session:
            statement=select(Campaign).join(Membership).where(
                Membership.user_id==actor['sub'],Membership.active==True,Membership.role=='gm',
                Campaign.universe_ref==universe_ref)
            if edition_id is not None:
                statement=statement.where(Campaign.edition_id==edition_id)
            return session.exec(statement.order_by(Campaign.id)).all()

    def create(self,actor,names,universe_ref,edition_id,gm_type,universe_version='base',progression=None):
        progression={**PROGRESSION_DEFAULT,**(progression or {})}
        if actor['token_use']!='user':
            raise AccountError('forbidden',403)
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            user=session.get(User,actor['sub'])
            if user is None or not user.active:
                raise AccountError('unauthorized',401)
            if universe_version!='base':
                source=session.get(Campaign,universe_version)
                member=session.get(Membership,(universe_version,user.id))
                if (source is None or member is None or not member.active or member.role!='gm'
                        or source.universe_ref!=universe_ref or source.edition_id!=edition_id):
                    raise AccountError('invalid_universe_version',422)
            campaign=Campaign(owner_id=user.id,names=names,universe_ref=universe_ref,edition_id=edition_id,gm_type=gm_type,
                              universe_version=universe_version,progression_mode=progression['mode'],
                              absents_included=progression['absents_included'],hit_points_mode=progression['hit_points'])
            session.add(campaign);session.flush()
            session.add(Membership(campaign_id=campaign.id,user_id=user.id,role='gm'))
            session.commit();session.refresh(campaign)
            return campaign

    def get(self,actor,campaign_id):
        with Session(self.accounts.engine) as session:
            return self.member(session,actor,campaign_id)[0]

    def list(self,actor,limit,offset):
        if actor['token_use']=='user':
            statement=select(Campaign).join(Membership).join(User,User.id==Membership.user_id).where(
                Membership.user_id==actor['sub'],Membership.active==True,User.active==True)
        else:
            with Session(self.accounts.engine) as session:
                client=session.get(ServiceClient,actor['sub'].removeprefix('service/'))
                everything=bool(client and client.active and client.all_campaigns is True)
                allocated=[ref for ref,role in client.campaigns.items() if role=='gm'] if client and client.active else []
            statement=select(Campaign) if everything else select(Campaign).where(Campaign.id.in_(allocated))
        with Session(self.accounts.engine) as session:
            total=session.exec(select(func.count()).select_from(statement.subquery())).one()
            # Les campagnes en cours ou à venir d'abord, les terminées ensuite ; chaque groupe de la plus récente à la plus ancienne.
            rows=session.exec(statement.order_by(self.finished_clause(),Campaign.created_at.desc(),Campaign.id)
                              .offset(offset).limit(limit)).all()
            return rows,total

    @staticmethod
    def finished_clause():
        """Campagne terminée : sa fin est posée, ou elle a des parties et toutes sont terminées."""
        from .sessions import GameSession
        has=select(GameSession.id).where(GameSession.campaign_id==Campaign.id).exists()
        unfinished=select(GameSession.id).where(GameSession.campaign_id==Campaign.id,GameSession.state!='closed').exists()
        return case((Campaign.ended_at.is_not(None),True),(and_(has,~unfinished),True),else_=False)

    def finished(self,actor,campaign_ids):
        """Parmi ces campagnes déjà lues par `list`, celles qui sont terminées."""
        with Session(self.accounts.engine) as session:
            return set(session.exec(select(Campaign.id).where(Campaign.id.in_(list(campaign_ids)),self.finished_clause())).all())

    def update(self,actor,campaign_id,names,gm_type,version):
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            campaign,_=self.member(session,actor,campaign_id,gm=True)
            if actor['token_use']!='user':
                raise AccountError('forbidden',403)
            if campaign.version!=version:
                raise AccountError('conflict',409)
            campaign.names=names;campaign.gm_type=gm_type;campaign.version+=1
            session.add(campaign);session.commit();session.refresh(campaign)
            return campaign

    def set_progression(self,actor,campaign_id,progression,version):
        """Réglage de progression par l'hôte ou un MJ humain, entre deux séances (XP-1) : refusé (409) tant qu'une
        séance de la campagne est ouverte ou en cours, même règle que le verrou de fiche d'`assign`."""
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            campaign,_=self.member(session,actor,campaign_id,gm=True)
            if actor['token_use']!='user':
                raise AccountError('forbidden',403)
            if campaign.version!=version:
                raise AccountError('conflict',409)
            from .sessions import GameSession
            if session.exec(select(GameSession.id).where(GameSession.campaign_id==campaign_id,
                                                         GameSession.state.in_(['open','running']))).first() is not None:
                raise AccountError('session_in_progress',409)
            campaign.progression_mode=progression['mode'];campaign.absents_included=progression['absents_included']
            campaign.hit_points_mode=progression['hit_points'];campaign.version+=1
            session.add(campaign);session.commit();session.refresh(campaign)
            return campaign

    def invite(self,actor,campaign_id):
        if actor['token_use']!='user':
            raise AccountError('forbidden',403)
        token=secrets.token_urlsafe(32)
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            self.member(session,actor,campaign_id,gm=True)
            session.add(CampaignInvitation(token_hash=digest(token),campaign_id=campaign_id,
                                          creator_id=actor['sub'],expires_at=now()+timedelta(days=7)))
            session.commit()
        return token

    def accept(self,actor,token):
        if actor['token_use']!='user':
            raise AccountError('forbidden',403)
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            invitation=session.get(CampaignInvitation,digest(token))
            user=session.get(User,actor['sub'])
            if invitation is None or invitation.used or utc(invitation.expires_at)<=now() or user is None or not user.active:
                raise AccountError('invitation_invalid',403)
            campaign=session.get(Campaign,invitation.campaign_id)
            creator=session.get(Membership,(invitation.campaign_id,invitation.creator_id))
            creator_user=session.get(User,invitation.creator_id)
            if creator_user is None or not creator_user.active or campaign is None or creator is None or not creator.active or creator.role!='gm':
                raise AccountError('invitation_invalid',403)
            membership=session.get(Membership,(campaign.id,user.id))
            if membership is None:
                membership=Membership(campaign_id=campaign.id,user_id=user.id)
            # An existing GM never loses authority through a player invitation.
            membership.active=True
            invitation.used=True
            from .observers import leave_for_seat  # observers importe campaigns
            leave_for_seat(session,campaign.id,user.id)  # devenu membre, il n'est plus observateur
            session.add(membership);session.add(invitation);session.commit()
            return campaign.id

    def members(self,actor,campaign_id,limit=50,offset=0):
        with Session(self.accounts.engine) as session:
            self.member(session,actor,campaign_id)
            statement=select(Membership).join(User,User.id==Membership.user_id).where(
                Membership.campaign_id==campaign_id,Membership.active==True,User.active==True)
            total=session.exec(select(func.count()).select_from(statement.subquery())).one()
            return session.exec(statement.order_by(Membership.user_id).offset(offset).limit(limit)).all(),total

    def remove(self,actor,campaign_id,user_id):
        if actor['token_use']!='user':
            raise AccountError('forbidden',403)
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            campaign,role=self.member(session,actor,campaign_id)
            if user_id==campaign.owner_id or role!='gm' and user_id!=actor['sub']:
                raise AccountError('forbidden',403)
            record=session.get(Membership,(campaign_id,user_id))
            if record is None or not record.active:
                raise AccountError('not_found',404)
            record.active=False;record.character_ref=None;session.add(record)
            from .sessions import SessionParticipant,GameSession
            participants=session.exec(select(SessionParticipant).join(GameSession).where(
                GameSession.campaign_id==campaign_id,SessionParticipant.user_id==user_id,
                SessionParticipant.active==True)).all()
            for participant in participants:
                participant.active=False;session.add(participant)
            session.commit()

    def assign(self,actor,campaign_id,character_ref):
        character_reference(character_ref)
        if actor['token_use']!='user':
            raise AccountError('forbidden',403)
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            self.member(session,actor,campaign_id)
            from .sessions import GameSession,SessionParticipant
            locked=session.exec(select(SessionParticipant).join(GameSession).where(
                GameSession.campaign_id==campaign_id,GameSession.state.in_(['open','running']),
                SessionParticipant.user_id==actor['sub'],SessionParticipant.active==True)).first()
            record=session.get(Membership,(campaign_id,actor['sub']))
            if locked is not None and record.character_ref!=character_ref:
                raise AccountError('character_locked',409)
            record.character_ref=character_ref;session.add(record);session.commit()

    def engagement(self,actor,campaign_id,character_ref):
        """Is the sheet held by an active participant of an open/running session of this campaign?

        Same rule as the `assign` lock: presence expiry (90 s) is deliberately ignored.
        Machine callers only, allocated gm on the campaign (404 otherwise)."""
        character_reference(character_ref)
        if actor['token_use']!='service':
            raise AccountError('forbidden',403)
        with Session(self.accounts.engine) as session:
            self.member(session,actor,campaign_id,gm=True)
            from .sessions import GameSession,SessionParticipant
            held=session.exec(select(SessionParticipant.user_id).join(GameSession,GameSession.id==SessionParticipant.session_id)
                .join(Membership,(Membership.user_id==SessionParticipant.user_id)&(Membership.campaign_id==GameSession.campaign_id))
                .where(GameSession.campaign_id==campaign_id,GameSession.state.in_(['open','running']),
                       SessionParticipant.active==True,Membership.active==True,
                       SessionParticipant.character_ref==character_ref).limit(1)).first()
            return {'campaign_ref':campaign_id,'character_ref':character_ref,'engaged':held is not None}

    def check(self,caller,subject,campaign_ref):
        if caller['token_use']!='service' or 'hub:membership' not in caller['scope']:
            raise AccountError('forbidden',403)
        with Session(self.accounts.engine) as session:
            client=session.get(ServiceClient,caller['sub'].removeprefix('service/'))
            if client is None or not client.active or 'hub:membership' not in client.grants.get('rpg-hub',[]):
                raise AccountError('forbidden',403)
            if campaign_ref and not service_allocated(client,campaign_ref) or not campaign_ref and not client.global_membership:
                raise AccountError('forbidden',403)
            role=None;active=False
            if subject.startswith('user/'):
                user=session.get(User,subject)
                if user is not None and user.active:
                    if campaign_ref:
                        membership=session.get(Membership,(campaign_ref,subject))
                        if membership is not None and membership.active:
                            role=membership.role;active=True
                    else:active=True
            elif subject.startswith('service/'):
                target=session.get(ServiceClient,subject.removeprefix('service/'))
                if target is not None and target.active:
                    if campaign_ref and (target.campaigns.get(campaign_ref)=='gm' or target.all_campaigns is True and session.get(Campaign,campaign_ref) is not None):
                        role='gm';active=True
                    elif not campaign_ref:active=True
            return {'subject':subject,'campaign_ref':campaign_ref,'active':active,'role':role}
