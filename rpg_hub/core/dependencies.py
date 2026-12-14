"""Fixed-origin authenticated reads; never forward a hub audience token."""
import os
from urllib.parse import urlsplit
import re

import httpx
from sqlmodel import Session
from .accounts import AccountError,User
from .platform import MECHANICS_EDITIONS
from .references import character_reference


class Dependencies:
    def __init__(self,issuer,settings,*,transport=None):
        self.issuer,self.settings=issuer,settings
        self.transport=transport
        self.origins={name:os.environ.get('HUB_'+name.upper().replace('-','_')+'_ORIGIN','https://'+name+'.jdr.yvenat.eu') for name in ('rules','codex','characters','gm-agents')}
        for origin in self.origins.values():
            p=urlsplit(origin)
            if not p.hostname or p.path or p.query or p.fragment or p.username or p.password or (p.scheme!='https' and not(settings.development and p.scheme=='http' and p.hostname in ('localhost','127.0.0.1','::1'))):
                raise ValueError('Invalid dependency origin')

    def read(self,service,path,actor,request_id):
        headers={'X-Request-ID':request_id,'Accept':'application/json'}
        if service!='rules':
            with Session(self.issuer.accounts.engine) as session:
                self.issuer.accounts.transaction(session)
                user=session.get(User,actor['sub'])
                if actor['token_use']!='user' or user is None or not user.active:
                    raise AccountError('forbidden',403)
                headers['Authorization']='Bearer '+self.issuer.sign(session,subject=user.id,use='user',audience='rpg-'+service,
                    scopes=[service+':read'],roles=[user.global_role],campaigns=self.issuer.membership(session,user))['access_token']
        try:
            with httpx.Client(timeout=5,follow_redirects=False,trust_env=False,transport=self.transport) as client:
                with client.stream('GET',self.origins[service]+path,headers=headers) as response:
                    if response.status_code==404:
                        raise AccountError('invalid_reference',422)
                    response.raise_for_status()
                    raw=bytearray()
                    for chunk in response.iter_bytes():
                        raw.extend(chunk)
                        if len(raw)>256*1024:raise ValueError()
                    import json
                    data=json.loads(raw)
                    # Only rules uses a transport envelope. Characters.data is
                    # domain content; its identity remains at the resource root.
                    return data.get('data',data) if service=='rules' else data
        except AccountError:
            raise
        except Exception:
            raise AccountError('dependency_unavailable',503) from None

    def campaign_model(self,ident,actor,request_id,*,body=None):
        """Exchange a current human identity for the GM audience; no browser secrets."""
        with Session(self.issuer.accounts.engine) as session:
            self.issuer.accounts.transaction(session)
            user=session.get(User,actor['sub'])
            if actor['token_use']!='user' or user is None or not user.active:
                raise AccountError('forbidden',403)
            token=self.issuer.sign(session,subject=user.id,use='user',audience='rpg-gm-agents',
                scopes=['gm-agents:write' if body is not None else 'gm-agents:read'],
                roles=[user.global_role],campaigns=self.issuer.membership(session,user))['access_token']
        headers={'Authorization':'Bearer '+token,'X-Request-ID':request_id,'Accept':'application/json'}
        try:
            with httpx.Client(timeout=5,follow_redirects=False,trust_env=False,transport=self.transport) as client:
                with client.stream('PUT' if body is not None else 'GET',
                        self.origins['gm-agents']+'/api/v1/campaigns/'+str(ident)+'/model',
                        headers=headers,**({'json':body} if body is not None else {})) as response:
                    if response.status_code in (403,404,409,422,429):
                        raise AccountError('model_selection_refused',response.status_code)
                    response.raise_for_status()
                    raw=bytearray()
                    for chunk in response.iter_bytes():
                        raw.extend(chunk)
                        if len(raw)>256*1024:raise ValueError()
                    import json
                    return json.loads(raw)
        except AccountError:
            raise
        except Exception:
            raise AccountError('dependency_unavailable',503) from None

    def launch_check(self,campaign_id,scenario_ref,lang,actor,request_id):
        """Garde-fous GF-6 : contrôle des limites de la table au lancement, demandé à gm-agents au nom de l'hôte (jeton frais
        `gm-agents:launch_check`, que /auth/token n'émet jamais : seul le hub, qui garde le verdict, peut le demander). Seuls les thèmes reviennent, jamais un joueur ni un texte libre."""
        with Session(self.issuer.accounts.engine) as session:
            self.issuer.accounts.transaction(session)
            user=session.get(User,actor['sub'])
            if actor['token_use']!='user' or user is None or not user.active:
                raise AccountError('forbidden',403)
            token=self.issuer.sign(session,subject=user.id,use='user',audience='rpg-gm-agents',scopes=['gm-agents:launch_check'],
                roles=[user.global_role],campaigns=self.issuer.membership(session,user))['access_token']
        try:
            # Le petit modèle oui/non peut prendre quelques secondes ; au-delà, le salon affiche « indisponible ».
            with httpx.Client(timeout=15,follow_redirects=False,trust_env=False,transport=self.transport) as client:
                response=client.post(self.origins['gm-agents']+'/api/v1/campaigns/'+campaign_id.removeprefix('campaign/')+'/launch-check',
                    headers={'Authorization':'Bearer '+token,'X-Request-ID':request_id,'Accept':'application/json'},
                    json={'scenario_ref':scenario_ref,'lang':lang})
                response.raise_for_status()
                if len(response.content)>64*1024:raise ValueError()
                return response.json()
        except Exception:
            raise AccountError('dependency_unavailable',503) from None

    def universe(self,universe_ref,edition_id,actor,request_id):
        if not re.fullmatch(r'codex:universe/[a-z0-9]+(?:[_-][a-z0-9]+)*',universe_ref) or not re.fullmatch(r'[a-z0-9]+(?:[_.-][a-z0-9]+)*',edition_id):
            raise AccountError('invalid_reference',422)
        try:
            edition=self.read('rules','/api/v1/editions/'+edition_id,actor,request_id)
        except AccountError as error:
            # R-4 : édition absente de rpg-rules (404) = univers sans système de règles, joué en fiche texte seule ;
            # l'univers doit tout de même exister avec cette édition. Toute autre erreur des règles reste bloquante, et
            # une édition à mécanique absente des règles est une panne, comme dans ``Platform.sheet_mode``.
            if error.code!='invalid_reference':
                raise
            if edition_id in MECHANICS_EDITIONS:
                raise AccountError('dependency_unavailable',503) from None
            edition={'id':edition_id}
        universe=self.read('codex','/api/v1/universes/'+universe_ref.split('/')[-1],actor,request_id)
        if not isinstance(edition,dict) or edition.get('id')!=edition_id or not isinstance(universe,dict) or universe.get('id')!=universe_ref.removeprefix('codex:') or universe.get('edition_id')!=edition_id:
            raise AccountError('invalid_reference',422)

    def character(self,character_ref,campaign,actor,request_id):
        character_reference(character_ref)
        character=self.read('characters','/api/v1/characters/'+character_ref.split('/')[-1],actor,request_id)
        if not isinstance(character,dict) or character.get('id')!=character_ref.removeprefix('characters:') or character.get('owner_sub')!=actor['sub'] or character.get('campaign_ref')!=campaign.id or character.get('edition_id')!=campaign.edition_id or character.get('universe_ref')!=campaign.universe_ref:
            raise AccountError('invalid_character',422)
