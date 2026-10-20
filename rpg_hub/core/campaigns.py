"""Current membership is authoritative; JWT campaign claims never grant access."""
from datetime import datetime,timedelta
import secrets
from uuid import uuid4

from sqlalchemy import Column,JSON,func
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


def service_allocated(client,claims,campaign_id):
    """Whether a service client acts as gm on this campaign: per-campaign allocation (client row AND
    token claim agree), or the operator's explicit all_campaigns opt-in (current client row only, so
    campaigns created later qualify). Same role and same grants either way; no user right."""
    if client is None or not client.active:
        return False
    return client.all_campaigns is True or (client.campaigns.get(campaign_id)=='gm' and claims.get(campaign_id)=='gm')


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
            if not service_allocated(client,actor.get('campaigns',{}),campaign_id):
                raise AccountError('not_found',404)
            return campaign,'gm'
        user=session.get(User,actor['sub'])
        member=session.get(Membership,(campaign_id,actor['sub']))
        if user is None or not user.active or member is None or not member.active or gm and member.role!='gm':
            raise AccountError('not_found',404)
        return campaign,member.role

    def create(self,actor,names,universe_ref,edition_id,gm_type):
        if actor['token_use']!='user':
            raise AccountError('forbidden',403)
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            user=session.get(User,actor['sub'])
            if user is None or not user.active:
                raise AccountError('unauthorized',401)
            campaign=Campaign(owner_id=user.id,names=names,universe_ref=universe_ref,edition_id=edition_id,gm_type=gm_type)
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
                allocated=[ref for ref,role in client.campaigns.items() if role=='gm' and actor.get('campaigns',{}).get(ref)=='gm'] if client and client.active else []
            statement=select(Campaign) if everything else select(Campaign).where(Campaign.id.in_(allocated))
        with Session(self.accounts.engine) as session:
            total=session.exec(select(func.count()).select_from(statement.subquery())).one()
            rows=session.exec(statement.order_by(Campaign.id).offset(offset).limit(limit)).all()
            return rows,total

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
            if campaign_ref and not service_allocated(client,caller['campaigns'],campaign_ref) or not campaign_ref and not client.global_membership:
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
