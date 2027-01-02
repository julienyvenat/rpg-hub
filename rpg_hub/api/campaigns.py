from typing import Literal
from .views import CampaignView,CampaignPage,MemberPage,IdentityCheck,CharacterEngagement
from uuid import UUID

from fastapi import Depends,Query,Request,Response
from fastapi.security import HTTPAuthorizationCredentials,HTTPBearer
from pydantic import BaseModel, Field, StrictBool, StrictInt, StrictStr, ValidationError
from sqlmodel import Session

from rpg_hub.core.accounts import AccountError
from rpg_hub.core.campaigns import Campaigns
from rpg_hub.core.dependencies import Dependencies
from rpg_hub.core.references import CHARACTER_PATTERN
from rpg_hub.identity.auth import HubIdentity
from .projections import campaign_view

# Point de départ de la version d'univers d'une campagne (MC-13) : la base, ou une campagne précédente.
UNIVERSE_VERSION=r'^(base|campaign/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$'


def register_campaigns(app,accounts,settings,Input,dependencies=None):
    campaigns=Campaigns(accounts)
    issuer=app.state.issuer
    issuer.membership=campaigns.claims
    dependencies=dependencies or Dependencies(issuer,settings)
    app.state.campaigns=campaigns
    app.state.dependencies=dependencies
    identity=HubIdentity(accounts,issuer,settings)
    app.state.hub_identity=identity
    bearer=HTTPBearer(auto_error=False)

    def principal(request:Request,credentials:HTTPAuthorizationCredentials|None=Depends(bearer)):
        if request.headers.get('Authorization') is not None:
            if credentials is None:
                raise AccountError('unauthorized',401)
            actor=identity.bearer(credentials.credentials,allow_presence=True)
            own='/api/v1/sessions/'+actor['session_ref'].removeprefix('session/') if actor.get('purpose') is not None else ''
            # Jeton de présence (rpg-table) : sa présence, et la clôture de SA séance par le MJ (YVE-544, voir Sessions.update).
            if actor.get('purpose') is not None and (request.method,request.url.path) not in (('PUT',own+'/presence'),('PATCH',own)):
                raise AccountError('forbidden',403)
            return actor
        else:
            user,_=accounts.authenticate(request.cookies.get(settings.cookie_name))
            actor={'sub':user.id,'token_use':'user','roles':[user.global_role],
                   'scope':['hub:read','hub:write','hub:state','hub:append'],'campaigns':{}}
        return identity.current(actor)
    app.state.hub_principal=principal

    def scoped(scope,mutation=False):
        def dependency(request:Request,actor=Depends(principal)):
            if scope not in actor['scope']:
                raise AccountError('forbidden',403)
            if mutation and request.headers.get('Authorization') is None:
                if request.headers.get('Origin')!=settings.origin:
                    raise AccountError('origin_invalid',403)
                accounts.mutation(request.cookies.get(settings.cookie_name),request.headers.get('X-CSRF-Token'))
            return actor
        return dependency
    app.state.hub_scoped=scoped

    class Names(Input):
        en: str|None = Field(default=None,max_length=200)
        fr: str|None = Field(default=None,max_length=200)

    class ProgressionInput(Input):
        mode: Literal['xp','milestones']='xp'
        absents_included: StrictBool=True
        hit_points: Literal['average','roll']='average'

    class ProgressionUpdate(ProgressionInput):
        expected_version: StrictInt = Field(ge=1)

    class Create(Input):
        names: Names
        universe_ref: str = Field(max_length=128)
        edition_id: str = Field(max_length=128)
        gm_type: Literal['human','ai']='human'
        universe_version: str = Field(default='base',pattern=UNIVERSE_VERSION,max_length=128)
        progression: ProgressionInput|None = None

    class Update(Input):
        names: Names
        gm_type: Literal['human','ai']
        expected_version: StrictInt = Field(ge=1)

    class Invitation(Input):
        token: str = Field(min_length=32,max_length=128)

    class Character(Input):
        character_ref: str = Field(pattern=CHARACTER_PATTERN,max_length=128)

    class ModelUpdate(Input):
        model_id: StrictStr|None = Field(max_length=200)
        expected_version: StrictInt = Field(ge=0)

    class ModelChoice(BaseModel):
        id: StrictStr = Field(max_length=200)
        label: StrictStr = Field(max_length=200)

    class ModelSelection(BaseModel):
        campaign_ref: StrictStr
        model_id: StrictStr|None
        effective_model_id: StrictStr
        choices: list[ModelChoice] = Field(max_length=100)
        version: StrictInt = Field(ge=0)
        server_default: StrictBool

    def model_selection(ident,actor,request,body=None):
        if actor['token_use']!='user':raise AccountError('forbidden',403)
        with Session(accounts.engine) as session:
            campaigns.member(session,actor,'campaign/'+str(ident),gm=True)
        data=dependencies.campaign_model(ident,actor,request.state.request_id,body=body)
        try:
            result=ModelSelection.model_validate(data)
            if result.campaign_ref!='campaign/'+str(ident):raise ValueError()
            return result
        except (ValidationError,ValueError):
            raise AccountError('dependency_unavailable',503) from None

    view=campaign_view

    @app.get('/api/v1/campaigns',response_model=CampaignPage)
    def listing(lang:Literal['en','fr']='en',limit:int=Query(50,ge=1,le=200),offset:int=Query(0,ge=0),actor=Depends(scoped('hub:read'))):
        rows,total=campaigns.list(actor,limit,offset)
        done=campaigns.finished(actor,[row.id for row in rows])
        return {'items':[{**view(row,lang),'finished':row.id in done} for row in rows],'total':total,'limit':limit,'offset':offset,'lang':lang}

    @app.post('/api/v1/campaigns',status_code=201,response_model=CampaignView)
    def create(body:Create,request:Request,actor=Depends(scoped('hub:write',True))):
        if actor['token_use']!='user':raise AccountError('forbidden',403)
        if not any(body.names.model_dump().values()):raise AccountError('invalid_names',422)
        dependencies.universe(body.universe_ref,body.edition_id,actor,request.state.request_id)
        return view(campaigns.create(actor,body.names.model_dump(),body.universe_ref,body.edition_id,body.gm_type,
                                     body.universe_version,body.progression.model_dump() if body.progression else None),'en')

    @app.get('/api/v1/campaigns/{ident}',response_model=CampaignView)
    def get(ident:UUID,lang:Literal['en','fr']='en',actor=Depends(scoped('hub:read'))):
        return view(campaigns.get(actor,'campaign/'+str(ident)),lang)

    @app.patch('/api/v1/campaigns/{ident}',response_model=CampaignView)
    def update(ident:UUID,body:Update,actor=Depends(scoped('hub:write',True))):
        if not any(body.names.model_dump().values()):raise AccountError('invalid_names',422)
        return view(campaigns.update(actor,'campaign/'+str(ident),body.names.model_dump(),body.gm_type,body.expected_version),'en')

    @app.put('/api/v1/campaigns/{ident}/progression',response_model=CampaignView)
    def progression(ident:UUID,body:ProgressionUpdate,actor=Depends(scoped('hub:write',True))):
        """Progression XP ou jalons (XP-1, XP-6) : hôte ou MJ humain, entre deux séances."""
        return view(campaigns.set_progression(actor,'campaign/'+str(ident),body.model_dump(exclude={'expected_version'}),
                                              body.expected_version),'en')

    @app.get('/api/v1/campaigns/{ident}/model',response_model=ModelSelection)
    def get_model(ident:UUID,request:Request,actor=Depends(scoped('hub:read'))):
        return model_selection(ident,actor,request)

    @app.put('/api/v1/campaigns/{ident}/model',response_model=ModelSelection)
    def update_model(ident:UUID,body:ModelUpdate,request:Request,actor=Depends(scoped('hub:write',True))):
        return model_selection(ident,actor,request,body.model_dump())

    @app.post('/api/v1/campaigns/{ident}/invitations',status_code=201)
    def invite(ident:UUID,actor=Depends(scoped('hub:write',True))):
        return {'token':campaigns.invite(actor,'campaign/'+str(ident))}

    @app.post('/api/v1/campaign-invitations/accept')
    def accept(body:Invitation,actor=Depends(scoped('hub:write',True))):
        return {'campaign_ref':campaigns.accept(actor,body.token)}

    @app.get('/api/v1/campaigns/{ident}/members',response_model=MemberPage)
    def members(ident:UUID,limit:int=Query(50,ge=1,le=200),offset:int=Query(0,ge=0),actor=Depends(scoped('hub:read'))):
        rows,total=campaigns.members(actor,'campaign/'+str(ident),limit,offset)
        return {'items':[{'user_id':row.user_id,'role':row.role,'character_ref':row.character_ref} for row in rows],
                'total':total,'limit':limit,'offset':offset}

    @app.delete('/api/v1/campaigns/{ident}/members/{user_id}')
    def remove(ident:UUID,user_id:UUID,actor=Depends(scoped('hub:write',True))):
        campaigns.remove(actor,'campaign/'+str(ident),'user/'+str(user_id))
        return {'status':'ok'}

    @app.put('/api/v1/campaigns/{ident}/character')
    def assign(ident:UUID,body:Character,request:Request,actor=Depends(scoped('hub:write',True))):
        campaign=campaigns.get(actor,'campaign/'+str(ident))
        dependencies.character(body.character_ref,campaign,actor,request.state.request_id)
        campaigns.assign(actor,campaign.id,body.character_ref)
        return {'status':'ok'}

    @app.get('/api/v1/campaigns/{ident}/character-engagement',response_model=CharacterEngagement)
    def engagement(ident:UUID,character_ref:str=Query(pattern=CHARACTER_PATTERN,max_length=128),actor=Depends(scoped('hub:read'))):
        return campaigns.engagement(actor,'campaign/'+str(ident),character_ref)

    @app.get('/api/v1/identity/check',response_model=IdentityCheck)
    def check(subject:str=Query(pattern=r'^(user|service)/[a-z0-9]+(?:[_-][a-z0-9]+)*$',max_length=128),
              campaign_ref:str=Query(default='',pattern=r'^(campaign/[a-z0-9]+(?:[_-][a-z0-9]+)*)?$',max_length=128),
              actor=Depends(scoped('hub:membership'))):
        return campaigns.check(actor,subject,campaign_ref)
