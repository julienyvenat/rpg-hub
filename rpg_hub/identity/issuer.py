"""Production issuer. Keys are provisioned explicitly, never on server startup."""
from __future__ import annotations

import base64
from datetime import timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
from time import time
from uuid import UUID, uuid4

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
import jwt
from rpg_kit.secrets import read_private_file
import sqlalchemy as sa
from sqlalchemy import Column, JSON
from sqlmodel import Field, Session, SQLModel, select

from rpg_hub.core.accounts import AccountError, BrowserSession, User, digest, now, utc
from rpg_hub.core.observability import LOGGER
from .claims import validate_claims

SCOPES = {
 'rules': {'read','write'}, 'media': {'read','generate','prepare'}, 'characters': {'read','write','state','grant'},
 'codex': {'read','write','reveal','prepare'}, 'gm-agents': {'read','write','run','launch_check','journal'},
 'hub': {'read','write','state','append','membership','admin'}, 'table': {'read','write','state'},
}
SERVICE_NAMES = frozenset(SCOPES)
# Autorités d'opérateur de confiance, jamais émises à un humain ni à un client d'interface : codex:prepare (agent de
# préparation du scénario de rpg-gm-agents, toute la file du Studio) et media:prepare (médias de cette préparation,
# hors campagne : génération par rpg-gm-agents, lecture et remplacement par le Studio du codex) ne s'accordent qu'à un
# compte de service. gm-agents:launch_check (garde-fous GF-6) n'est signé que par le hub lui-même, pour le contrôle des
# limites du salon (verdict gardé par groupe) : un hôte qui l'appelait directement désignerait le dernier arrivé.
# gm-agents:journal (exports PDF, lot 2) aussi : le hub seul demande les textes du journal, une exportation à la fois.
SERVICE_ONLY = frozenset({'prepare', 'launch_check', 'journal'})


def human_scopes(service, requested, campaigns):
    """The grant scope is issued only to current human campaign GMs; service-only scopes never."""
    requested = [scope for scope in requested if scope.split(':', 1)[1] not in SERVICE_ONLY]
    if service == 'characters' and 'gm' not in campaigns.values():
        return [scope for scope in requested if scope != 'characters:grant']
    return list(requested)


class SigningKey(SQLModel, table=True):
    kid: str = Field(primary_key=True)
    public_jwk: dict = Field(sa_column=Column(JSON, nullable=False))
    active: bool = True
    retired_at: float | None = None


class ServiceClient(SQLModel, table=True):
    service: str = Field(primary_key=True)
    secret_hash: str
    active: bool = True
    grants: dict = Field(sa_column=Column(JSON, nullable=False))
    campaigns: dict = Field(default_factory=dict, sa_column=Column(JSON, nullable=False))
    global_membership: bool = False
    # Operator opt-in: treated as allocated gm on every campaign, existing or future. Never widens
    # grants/audiences, never grants any user right (see core.campaigns.service_allocated).
    all_campaigns: bool = Field(default=False, sa_column_kwargs={'server_default': sa.false()})


class UIClient(SQLModel, table=True):
    client_id: str = Field(primary_key=True)
    redirect_uri: str
    audience: str
    scopes: list = Field(sa_column=Column(JSON, nullable=False))
    active: bool = True


class SSOCode(SQLModel, table=True):
    code_hash: str = Field(primary_key=True)
    browser_hash: str
    client_id: str
    redirect_uri: str
    challenge: str
    expires: float
    used: bool = False
    session_ref: str | None = None


def private_bytes(path):
    """Signing key PEM, read strictly by rpg-kit (regular file 600/400 owned by the process user,
    in a directory it owns that others cannot write). Raises rpg_kit.secrets.PrivateFileError."""
    return read_private_file(path, 16384)


def validate_grants(grants):
    if not isinstance(grants, dict) or not grants:
        raise AccountError('invalid_grants',422)
    for audience, scopes in grants.items():
        service = audience.removeprefix('rpg-')
        allowed = {service+':'+s for s in SCOPES.get(service,set())}
        if audience != 'rpg-'+service or not isinstance(scopes,list) or not scopes or len(scopes)!=len(set(scopes)) or any(s not in allowed for s in scopes):
            raise AccountError('invalid_grants',422)


class Issuer:
    def __init__(self, accounts, settings, membership=None):
        self.accounts,self.settings = accounts,settings
        self.key_dir = settings.data_dir / 'identity-private'
        self.membership = membership or (lambda session, user: {})
        # Univers co-créés (core.universes), ajoutés aux seuls jetons du codex : le codex revérifie le rôle courant.
        self.universes = lambda session, user: {}
        # Clé de signature analysée, par empreinte du PEM : l'analyser coûte ~60 ms, signer ~1 ms (YVE-512). Le fichier
        # reste relu et contrôlé à chaque signature.
        self.parsed = {}

    def codex_claims(self, session, user, audience):
        if audience != 'rpg-codex':
            return None
        # Nom affiché du membre : le Studio montre qui modifie quoi et l'auteur de chaque modification (PU-18, PU-19).
        universes = self.universes(session, user)
        return {'name': user.username, **({'universes': universes} if universes else {})}

    def rotate(self):
        self.key_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        info=self.key_dir.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077:
            raise ValueError('Invalid key directory')
        key = rsa.generate_private_key(public_exponent=65537,key_size=2048)
        kid = 'key-'+str(uuid4())
        data = key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption())
        path = self.key_dir/(kid+'.pem')
        fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        try:
            with os.fdopen(fd,'wb',closefd=False) as stream:
                stream.write(data);stream.flush();os.fsync(fd)
        finally:
            os.close(fd)
        jwk=json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
        jwk.update(kid=kid,alg='RS256',use='sig')
        try:
            with Session(self.accounts.engine) as session:
                self.accounts.transaction(session)
                keys=session.exec(select(SigningKey)).all()
                retained=[k for k in keys if k.active or k.retired_at is not None and k.retired_at>time()-1200]
                if len(retained)>=8:
                    raise AccountError('rotation_limit',409)
                for old in keys:
                    if old.active:
                        old.active=False;old.retired_at=time();session.add(old)
                session.add(SigningKey(kid=kid,public_jwk=jwk));session.commit()
        except Exception:
            path.unlink()
            raise
        return kid

    def jwks(self, session=None):
        if session is None:
            with Session(self.accounts.engine) as session:
                return self.jwks(session)
        keys=session.exec(select(SigningKey).order_by(SigningKey.kid)).all()
        return {'keys':[k.public_jwk for k in keys if k.active or k.retired_at is not None and k.retired_at>time()-1200]}

    def sign(self, session, *, subject, use, audience, scopes, roles, campaigns, presence=None, extra=None, ttl=None):
        keys=session.exec(select(SigningKey).where(SigningKey.active==True)).all()
        if len(keys)!=1:
            self.parsed={}  # plus de clé active : la clé analysée ne reste pas en mémoire
            raise AccountError('issuer_unavailable',503)
        record=keys[0]
        try:
            pem=private_bytes(self.key_dir/(record.kid+'.pem'))
            fingerprint=hashlib.sha256(pem).digest()
            key=self.parsed.get(fingerprint)
            if key is None:
                key=serialization.load_pem_private_key(pem,password=None)
                if not isinstance(key,rsa.RSAPrivateKey) or key.key_size<2048:
                    raise ValueError()
                self.parsed={fingerprint:key}
            public=json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
            if public['n']!=record.public_jwk['n'] or public['e']!=record.public_jwk['e']:
                raise ValueError()
        except Exception:
            raise AccountError('issuer_unavailable',503) from None
        timestamp=int(time())
        claims={'iss':self.settings.origin,'aud':audience,'sub':subject,'token_use':use,'scope':scopes,
                'roles':roles,'campaigns':campaigns,'iat':timestamp,'nbf':timestamp,
                'exp':timestamp+min(ttl or 900, 900 if use=='user' else 300),'jti':str(uuid4())}
        if presence is not None:
            claims.update(presence)
        if extra is not None:
            claims.update(extra)
        validate_claims(claims)
        return {'access_token':jwt.encode(claims,key,algorithm='RS256',headers={'typ':'at+jwt','kid':record.kid}),
                'token_type':'Bearer','expires_in':claims['exp']-timestamp}

    def browser(self, session, cookie):
        record=session.get(BrowserSession,digest(cookie or ''))
        if record is None or record.revoked or utc(record.expires_at)<=now():
            raise AccountError('unauthorized',401)
        user=session.get(User,record.user_id)
        if user is None or not user.active:
            raise AccountError('unauthorized',401)
        return user,record

    def user_token(self, cookie, audience):
        service=audience.removeprefix('rpg-')
        if audience!='rpg-'+service or service not in SCOPES:
            raise AccountError('invalid_audience',422)
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            user,_=self.browser(session,cookie)
            # Admin authority is never delegated to a service token by this browser flow.
            campaigns=self.membership(session,user)
            scopes=human_scopes(service,
                [service+':'+s for s in sorted(SCOPES[service]-{'admin','membership'})], campaigns)
            return self.sign(session,subject=user.id,use='user',audience=audience,scopes=scopes,
                             roles=[user.global_role],campaigns=campaigns,
                             extra=self.codex_claims(session,user,audience))

    def register_service(self, admin, cookie, service, grants, campaigns, global_membership=False, all_campaigns=False):
        return self.provision_service(service,grants,campaigns,global_membership,all_campaigns,via='admin',
                                      authorize=lambda session:self.accounts.require_admin(session,admin,cookie))

    def service_state(self, service):
        """None when the client does not exist, else {'active': bool} (never exposes the secret)."""
        with Session(self.accounts.engine) as session:
            record=session.get(ServiceClient,service)
            return None if record is None else {'active':record.active}

    def provision_service(self, service, grants, campaigns, global_membership=False, all_campaigns=False, *,
                          authorize=None, secret=None, keep_secret=False, via='admin'):
        """Single validation and persistence path for machine clients. The admin route passes an
        `authorize(session)` check; the operator CLI (container access is the authority) passes none.
        Returns the new random secret (generated here unless the caller pre-wrote it to a file).
        With keep_secret the existing client's definition is updated and its secret is left untouched
        (returns None); it refuses an unknown or revoked client, which can only be (re)created with a secret."""
        validate_grants(grants)
        if 'characters:grant' in grants.get('rpg-characters', []) and service != 'gm-agents':
            raise AccountError('invalid_grants',422)
        if service not in SERVICE_NAMES or not isinstance(campaigns,dict) or any(not re.fullmatch(r'campaign/[a-z0-9]+(?:[_-][a-z0-9]+)*',k) or v!='gm' for k,v in campaigns.items()):
            raise AccountError('invalid_service',422)
        if not isinstance(all_campaigns,bool) or not isinstance(global_membership,bool):
            raise AccountError('invalid_service',422)
        secret=None if keep_secret else secret or secrets.token_urlsafe(32)
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            if authorize is not None:
                authorize(session)
            existing=session.get(ServiceClient,service)
            if keep_secret and (existing is None or not existing.active):
                raise AccountError('secret_required',422)
            record=existing or ServiceClient(service=service,secret_hash='',grants={})
            if secret is not None:
                record.secret_hash=digest(secret)
            record.grants=grants;record.campaigns=campaigns
            record.global_membership=global_membership;record.all_campaigns=all_campaigns;record.active=True
            created=existing is None
            session.add(record);session.commit()
        LOGGER.info('service client registered',extra={'event':'service_client_registered','client':service,
            'via':via,'client_created':created,'secret_rotated':secret is not None,
            'all_campaigns':all_campaigns,'global_membership':global_membership,'campaign_count':len(campaigns)})
        return secret

    def revoke_service(self, admin, cookie, service):
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            self.accounts.require_admin(session,admin,cookie)
            record=session.get(ServiceClient,service)
            if record is None:
                raise AccountError('not_found',404)
            record.active=False;session.add(record);session.commit()

    def service_token(self, service, secret, audience, scopes, *, ip="internal"):
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            client=session.get(ServiceClient,service)
            known=client.secret_hash if client else digest('dummy-service-secret')
            valid=secrets.compare_digest(known,digest(secret))
            if not valid or client is None or not client.active:
                self.accounts.service_token_budget(session,service,ip,authenticated=False)
                session.commit()
                raise AccountError('unauthorized',401)
            permitted=client.grants.get(audience,[])
            if not scopes or len(scopes)!=len(set(scopes)) or any(s not in permitted for s in scopes):
                self.accounts.service_token_budget(session,service,ip,authenticated=False)
                session.commit()
                raise AccountError('forbidden',403)
            self.accounts.service_token_budget(session,service,ip,authenticated=True)
            campaigns=dict(client.campaigns)
            if client.all_campaigns is True:
                from rpg_hub.core.campaigns import Campaign
                campaigns.update({ident:'gm' for ident in session.exec(select(Campaign.id))})
            result=self.sign(session,subject='service/'+service,use='service',audience=audience,
                             scopes=scopes,roles=['service'],campaigns=campaigns)
            # Downstream verifiers reject tokens above this shared wire limit. Never return
            # a truncated allocation or a token that every service will reject.
            if len(result['access_token'])>16384:
                raise AccountError('token_too_large',503)
            session.commit()
            return result

    def register_ui(self, admin, cookie, client_id, redirect_uri):
        self.provision_ui(client_id,redirect_uri,
                          authorize=lambda session:self.accounts.require_admin(session,admin,cookie))

    def provision_ui(self, client_id, redirect_uri, *, authorize=None):
        """Single validation and upsert path for UI clients (idempotent: updates URI, re-activates).
        The admin route passes an `authorize(session)` check; the operator CLI passes none."""
        from urllib.parse import urlsplit
        if client_id not in ('characters','codex','rules','table','table-presence'):
            raise AccountError('invalid_client',422)
        try:
            parsed=urlsplit(redirect_uri)
            parsed.port
        except ValueError:
            raise AccountError('invalid_redirect',422) from None
        if (not parsed.hostname or not re.fullmatch(r'[a-zA-Z0-9.:-]+',parsed.hostname)
                or any(c.isspace() for c in redirect_uri) or parsed.username or parsed.password
                or parsed.query or parsed.fragment or '*' in redirect_uri or not parsed.path
                or (parsed.scheme!='https' and not(self.settings.development and parsed.scheme=='http'
                    and parsed.hostname in ('localhost','127.0.0.1','::1')))):
            raise AccountError('invalid_redirect',422)
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            if authorize is not None:
                authorize(session)
            if client_id == 'table-presence':
                table = session.get(UIClient, 'table')
                if table is None or not table.active or urlsplit(table.redirect_uri)[:2] != parsed[:2]:
                    raise AccountError('invalid_redirect',422)
            record=UIClient(client_id=client_id,redirect_uri=redirect_uri,
                            audience='rpg-hub' if client_id=='table-presence' else 'rpg-'+client_id,
                            scopes=['hub:state'] if client_id=='table-presence' else [client_id+':'+s for s in sorted(SCOPES[client_id]-SERVICE_ONLY)])
            session.merge(record);session.commit()

    def presence_binding(self, session, user, session_ref, browser_hash):
        from rpg_hub.core.sessions import GameSession
        from rpg_hub.core.campaigns import Membership
        from urllib.parse import urlsplit
        if user is None or not user.active:
            raise AccountError('unauthorized',401)
        client=session.get(UIClient,'table-presence')
        table=session.get(UIClient,'table')
        if (client is None or not client.active or table is None or not table.active
                or client.audience!='rpg-hub' or client.scopes!=['hub:state']
                or urlsplit(client.redirect_uri)[:2]!=urlsplit(table.redirect_uri)[:2]):
            raise AccountError('invalid_client',403)
        try:
            if session_ref != 'session/'+str(UUID(session_ref.removeprefix('session/'))):
                raise ValueError()
        except (ValueError, AttributeError):
            raise AccountError('invalid_session',422) from None
        game=session.get(GameSession,session_ref)
        member=session.get(Membership,(game.campaign_id,user.id)) if game else None
        if game is None or member is None or not member.active:
            raise AccountError('not_found',404)
        if game.state not in ('open','running'):
            raise AccountError('lobby_closed',409)
        if member.role=='player' and member.character_ref is None:
            raise AccountError('character_assignment_required',422)
        return {'purpose':'table_presence','session_ref':session_ref,
                'browser_ref':browser_hash,'character_ref':member.character_ref}

    def authorize(self, cookie, client_id, redirect_uri, challenge, session_ref=None):
        if not re.fullmatch(r'[A-Za-z0-9_-]{43}',challenge):
            raise AccountError('invalid_pkce',422)
        code=secrets.token_urlsafe(32)
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            user,_=self.browser(session,cookie)
            client=session.get(UIClient,client_id)
            if client is None or not client.active or client.redirect_uri!=redirect_uri:
                raise AccountError('invalid_client',403)
            if client_id=='table-presence':
                self.presence_binding(session,user,session_ref,digest(cookie))
            elif session_ref is not None:
                raise AccountError('invalid_session',422)
            session.add(SSOCode(code_hash=digest(code),browser_hash=digest(cookie),client_id=client_id,
                                redirect_uri=redirect_uri,challenge=challenge,expires=time()+60,session_ref=session_ref));session.commit()
        return code

    def exchange(self, code, client_id, redirect_uri, verifier, session_ref=None):
        if not re.fullmatch(r'[A-Za-z0-9._~-]{43,128}',verifier):
            raise AccountError('invalid_grant',403)
        challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            record=session.get(SSOCode,digest(code))
            client=session.get(UIClient,client_id)
            if record is None or record.used or record.expires<=time() or client is None or not client.active or record.client_id!=client_id or record.redirect_uri!=redirect_uri or client.redirect_uri!=redirect_uri or not secrets.compare_digest(record.challenge,challenge):
                raise AccountError('invalid_grant',403)
            browser=session.get(BrowserSession,record.browser_hash)
            if browser is None or browser.revoked or utc(browser.expires_at)<=now():
                raise AccountError('invalid_grant',403)
            user=session.get(User,browser.user_id)
            if user is None or not user.active:
                raise AccountError('invalid_grant',403)
            if record.session_ref != session_ref:
                raise AccountError('invalid_grant',403)
            presence = self.presence_binding(session,user,session_ref,record.browser_hash) if client_id=='table-presence' else None
            campaigns=self.membership(session,user)
            result=self.sign(session,subject=user.id,use='user',audience=client.audience,
                             scopes=human_scopes(client_id,client.scopes,campaigns),
                             roles=[user.global_role],campaigns=campaigns,presence=presence,
                             extra=self.codex_claims(session,user,client.audience))
            record.used=True;session.add(record);session.commit()
            return result
