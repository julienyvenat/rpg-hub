"""Fixed-origin authenticated reads; never forward a hub audience token."""
import os
from urllib.parse import urlsplit
import re

import httpx
from sqlmodel import Session
from .accounts import AccountError,User
from .platform import MECHANICS_EDITIONS,universe_editions
from .references import character_reference


class Dependencies:
    def __init__(self,issuer,settings,*,transport=None):
        self.issuer,self.settings=issuer,settings
        self.transport=transport
        self.origins={name:os.environ.get('HUB_'+name.upper().replace('-','_')+'_ORIGIN','https://'+name+'.jdr.yvenat.eu') for name in ('rules','codex','characters','gm-agents','media')}
        for origin in self.origins.values():
            p=urlsplit(origin)
            if not p.hostname or p.path or p.query or p.fragment or p.username or p.password or (p.scheme!='https' and not(settings.development and p.scheme=='http' and p.hostname in ('localhost','127.0.0.1','::1'))):
                raise ValueError('Invalid dependency origin')

    def read(self,service,path,actor,request_id,*,refused=()):
        """``refused`` : statuts que le service oppose à cet acteur, rendus en 422 comme une référence absente."""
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
                    if response.status_code in refused:
                        raise AccountError('invalid_character',422)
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

    def _user_token(self,actor,service,scopes):
        """Fresh token of the current human for one service; the hub audience token is never forwarded."""
        with Session(self.issuer.accounts.engine) as session:
            self.issuer.accounts.transaction(session)
            user=session.get(User,actor['sub'])
            if actor['token_use']!='user' or user is None or not user.active:
                raise AccountError('forbidden',403)
            return self.issuer.sign(session,subject=user.id,use='user',audience='rpg-'+service,scopes=scopes,
                roles=[user.global_role],campaigns=self.issuer.membership(session,user))['access_token']

    def journal_texts(self,campaign_id,body,actor,request_id):
        """Exports PDF, lot 2 : textes du journal de campagne rédigés par gm-agents au nom du membre qui exporte (jeton
        frais `gm-agents:journal`, que /auth/token n'émet jamais). Contrat : rpg-gm-agents docs/campaign-journal.md."""
        token=self._user_token(actor,'gm-agents',['gm-agents:journal'])
        try:
            # Le modèle de mémoire écrit les liaisons en 40 s au plus ; au-delà, le journal sort sans elles.
            with httpx.Client(timeout=50,follow_redirects=False,trust_env=False,transport=self.transport) as client:
                response=client.post(self.origins['gm-agents']+'/api/v1/campaigns/'+campaign_id.removeprefix('campaign/')+'/journal-texts',
                    headers={'Authorization':'Bearer '+token,'X-Request-ID':request_id,'Accept':'application/json'},json=body)
                if response.status_code==403:
                    raise AccountError('forbidden',403)
                response.raise_for_status()
                if len(response.content)>2*1024*1024:raise ValueError()
                return response.json()
        except AccountError:
            raise
        except Exception:
            raise AccountError('dependency_unavailable',503) from None

    def players_recap(self,campaign_id,user_id,request_id):
        """Rôle observateur, lot 3 : dernier résumé joueurs de la campagne (gm-agents `GET /campaigns/{id}/recap`, celui
        que la table montre aux joueurs), lu au nom de l'hôte qui l'a ouvert à un observateur. None s'il n'y en a pas."""
        token=self._user_token({'sub':user_id,'token_use':'user'},'gm-agents',['gm-agents:turn'])
        try:
            with httpx.Client(timeout=5,follow_redirects=False,trust_env=False,transport=self.transport) as client:
                response=client.get(self.origins['gm-agents']+'/api/v1/campaigns/'+campaign_id.removeprefix('campaign/')+'/recap',
                    headers={'Authorization':'Bearer '+token,'X-Request-ID':request_id,'Accept':'application/json'})
                if response.status_code==404:
                    return None
                response.raise_for_status()
                if len(response.content)>256*1024:raise ValueError()
                return response.json()
        except Exception:
            raise AccountError('dependency_unavailable',503) from None

    def media_assets(self,campaign_id,asset_type,actor,request_id,*,revealed_only):
        """Illustrations de la campagne visibles par le membre qui exporte ; `revealed_only` : version joueurs, même
        demandée par le MJ (rpg-media docs/rest.md, filtre `revealed`)."""
        token=self._user_token(actor,'media',['media:read'])
        query={'campaign_ref':campaign_id,'type':asset_type,'limit':200}
        if revealed_only:
            query['revealed']='true'
        try:
            with httpx.Client(timeout=10,follow_redirects=False,trust_env=False,transport=self.transport) as client:
                response=client.get(self.origins['media']+'/api/v1/assets',params=query,
                    headers={'Authorization':'Bearer '+token,'X-Request-ID':request_id,'Accept':'application/json'})
                response.raise_for_status()
                if len(response.content)>1024*1024:raise ValueError()
                items=response.json()['items']
                return [item for item in items if isinstance(item,dict) and (item.get('revealed') is True or not revealed_only)]
        except Exception:
            raise AccountError('dependency_unavailable',503) from None

    def media_file(self,url,actor,request_id,*,limit=12*1024*1024):
        """Fichier d'un asset listé par `media_assets` : seulement l'URL relative attendue, sur l'origine fixe."""
        if not isinstance(url,str) or not re.fullmatch(r'/api/v1/assets/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/file',url):
            raise AccountError('invalid_reference',422)
        token=self._user_token(actor,'media',['media:read'])
        try:
            with httpx.Client(timeout=10,follow_redirects=False,trust_env=False,transport=self.transport) as client:
                with client.stream('GET',self.origins['media']+url,headers={'Authorization':'Bearer '+token,'X-Request-ID':request_id}) as response:
                    response.raise_for_status()
                    raw=bytearray()
                    for chunk in response.iter_bytes():
                        raw.extend(chunk)
                        if len(raw)>limit:raise ValueError()
                    return bytes(raw)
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
        # SR-7 : la campagne choisit son système parmi ceux de l'univers ; il est ensuite fixé (aucune route ne le change).
        if not isinstance(edition,dict) or edition.get('id')!=edition_id or not isinstance(universe,dict) or universe.get('id')!=universe_ref.removeprefix('codex:') or edition_id not in universe_editions(universe):
            raise AccountError('invalid_reference',422)

    def character(self,character_ref,campaign,actor,request_id):
        character_reference(character_ref)
        # Métadonnées d'autorisation seules (YVE-512) : la fiche calculée coûtait plus de 100 ms à chaque présence.
        # La fiche d'un autre joueur y est refusée (403) : même 422 qu'un propriétaire différent.
        character=self.read('characters','/api/v1/characters/'+character_ref.split('/')[-1]+'/authority',actor,request_id,
                            refused=(403,))
        if not isinstance(character,dict) or character.get('id')!=character_ref.removeprefix('characters:') or character.get('owner_sub')!=actor['sub'] or character.get('campaign_ref')!=campaign.id or character.get('edition_id')!=campaign.edition_id or character.get('universe_ref')!=campaign.universe_ref:
            raise AccountError('invalid_character',422)
