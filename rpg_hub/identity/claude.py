"""« Claude comme MJ » (CDC Claude comme MJ IA, lot 1 : CM-1 à CM-3, CM-24).

Un membre branche SON abonnement Claude sur la passerelle MCP de rpg-gm-agents. Le hub est le serveur d'autorisation :
- option par membre, désactivée par défaut (CM-1) ; la couper révoque toutes les connexions du membre ;
- OAuth 2.1 pour les connecteurs MCP (métadonnées RFC 8414, enregistrement dynamique RFC 7591, PKCE S256 obligatoire,
  jetons de rafraîchissement à usage unique) ou jeton personnel émis par le hub (CM-2) ;
- jetons OPAQUES, courts, révocables : la passerelle les fait vérifier par le hub à chaque appel (introspection, RFC 7662),
  donc une révocation, une expiration ou une exclusion de campagne prend effet immédiatement ;
- les campagnes autorisées sont lues au moment de l'introspection, jamais figées dans le jeton (CM-3) : seulement celles où
  le membre a un rôle actif, avec ce rôle ; l'aide du joueur coupée (CM-24) retire la campagne pour ce joueur.
- profil « créateur d'univers » (CDC « Créer un univers par chat », lot 1, UC-2 à UC-4) : la passerelle demande ici, pour
  chaque univers, un jeton du codex COURT (5 min au plus) et LIMITÉ à cet univers (claim `universe`), sans aucune autorité
  de campagne ; le codex n'y autorise l'écriture qu'au créateur de l'univers et à ses co-créateurs invités.

Seuls des condensats SHA-256 des jetons et des codes sont stockés ; aucun jeton n'est jamais journalisé.
"""
from __future__ import annotations

import base64
from datetime import datetime, timedelta
import hashlib
import re
import secrets
from urllib.parse import urlsplit
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy import Column, JSON, func
from sqlmodel import Field, Session, SQLModel, select

from rpg_hub.core.accounts import AccountError, BrowserSession, User, digest, now, utc
from rpg_hub.core.observability import LOGGER

ACCESS_SECONDS = 3600
CODE_SECONDS = 60
GRANT_DAYS = 30
PERSONAL_DAYS = (1, 30)
MAX_ACTIVE_GRANTS = 20
MAX_CLIENTS = 500
UNUSED_CLIENT_HOURS = 24
# Seule adresse de retour HTTPS admise sur les hôtes Claude : le rappel OAuth des connecteurs MCP.
CALLBACK_PATHS = ('/api/mcp/auth_callback',)
USED_TOUCH_SECONDS = 60
CODEX_TOKEN_SECONDS = 300
PREFIXES = {'access': 'rpgca_', 'refresh': 'rpgcr_', 'personal': 'rpgcp_'}
TOKEN = re.compile(r'rpgc[arp]_[A-Za-z0-9_-]{43}\Z')
CLIENT_ID = re.compile(r'claude-[0-9a-f]{32}\Z')
PROFILES = {'gm': 'gm', 'player': 'player'}


class ClaudePreference(SQLModel, table=True):
    user_id: str = Field(foreign_key='user.id', primary_key=True)
    enabled: bool = False
    updated_at: datetime = Field(default_factory=now)


class ClaudeClient(SQLModel, table=True):
    """Client OAuth public (sans secret) créé par enregistrement dynamique : l'application Claude, Claude Code…"""
    client_id: str = Field(primary_key=True)
    client_name: str
    redirect_uris: list = Field(sa_column=Column(JSON, nullable=False))
    created_at: datetime = Field(default_factory=now)


class ClaudeGrant(SQLModel, table=True):
    """Une connexion d'un Claude au compte d'un membre : consentement OAuth ou jeton personnel."""
    id: str = Field(default_factory=lambda: 'claude-grant/'+str(uuid4()), primary_key=True)
    user_id: str = Field(foreign_key='user.id', index=True)
    kind: str
    client_id: str | None = None
    label: str
    created_at: datetime = Field(default_factory=now)
    expires_at: datetime
    revoked_at: datetime | None = None
    last_used_at: datetime | None = None
    # Consentement au profil « créateur d'univers » (écriture dans le codex), donné avec la connexion : les connexions
    # autorisées avant ce profil (migration 0009) ne le reçoivent jamais en silence.
    creator: bool = Field(default=False, sa_column_kwargs={'server_default': sa.false()})


class ClaudeToken(SQLModel, table=True):
    token_hash: str = Field(primary_key=True)
    grant_id: str = Field(foreign_key='claudegrant.id', index=True)
    kind: str
    expires_at: datetime
    used: bool = False


class ClaudeCode(SQLModel, table=True):
    code_hash: str = Field(primary_key=True)
    client_id: str
    user_id: str
    browser_hash: str
    redirect_uri: str
    challenge: str
    expires: datetime
    used: bool = False
    grant_id: str | None = None  # connexion créée par ce code : coupée si le code est rejoué


class ClaudePlayerHelp(SQLModel, table=True):
    """CM-24 : aide du joueur ACTIVÉE par défaut ; une ligne n'existe que si quelqu'un l'a coupée.

    `user_id` vaut '*' pour la coupure de toute la campagne par le MJ ; sinon `by_gm` (le MJ coupe pour ce joueur)
    et `by_player` (le joueur coupe pour lui-même) sont indépendants : chacun ne lève que sa propre coupure."""
    campaign_id: str = Field(foreign_key='campaign.id', primary_key=True)
    user_id: str = Field(primary_key=True)
    by_gm: bool = False
    by_player: bool = False


def _secret(kind):
    return PREFIXES[kind]+secrets.token_urlsafe(32)


def _token_hash(value):
    return digest('claude-token:'+value)


def loopback(host):
    return host in ('localhost', '127.0.0.1', '::1')


def canonical_resource(value):
    """Adresse de ressource comparable : schéma et hôte en minuscules, sans barre finale (adresse collée à la main)."""
    if not isinstance(value, str) or len(value) > 500:
        return None
    parts = urlsplit(value.strip())
    if parts.query or parts.fragment:
        return None
    return f'{parts.scheme.lower()}://{parts.netloc.lower()}{parts.path.rstrip("/")}'


class ClaudeAccess:
    def __init__(self, accounts, settings):
        self.accounts, self.settings = accounts, settings

    # -- Option par membre (CM-1) -----------------------------------------------------------------------------------

    def preference(self, user):
        with Session(self.accounts.engine) as session:
            record = session.get(ClaudePreference, user.id)
            return bool(record and record.enabled)

    def set_preference(self, user, enabled):
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            record = session.get(ClaudePreference, user.id) or ClaudePreference(user_id=user.id)
            record.enabled = enabled
            record.updated_at = now()
            session.add(record)
            revoked = 0 if enabled else self._revoke_all(session, user.id)
            session.commit()
        LOGGER.info('claude gm preference', extra={'event': 'claude_preference', 'enabled': enabled,
                                                   'grants_revoked': revoked})
        return enabled

    def _enabled(self, session, user_id):
        record = session.get(ClaudePreference, user_id)
        return bool(record and record.enabled)

    def _revoke_all(self, session, user_id):
        grants = session.exec(select(ClaudeGrant).where(ClaudeGrant.user_id == user_id,
                                                         ClaudeGrant.revoked_at == None)).all()  # noqa: E711
        for grant in grants:
            grant.revoked_at = now()
            session.add(grant)
        return len(grants)

    # -- Connexions du membre ----------------------------------------------------------------------------------------

    def grants(self, user):
        with Session(self.accounts.engine) as session:
            rows = session.exec(select(ClaudeGrant).where(ClaudeGrant.user_id == user.id, ClaudeGrant.revoked_at == None)
                                .order_by(ClaudeGrant.created_at.desc())).all()  # noqa: E711
            moment = now()
            return [{'id': g.id, 'kind': g.kind, 'label': g.label, 'created_at': utc(g.created_at).isoformat(),
                     'expires_at': utc(g.expires_at).isoformat(),
                     'last_used_at': utc(g.last_used_at).isoformat() if g.last_used_at else None}
                    for g in rows if utc(g.expires_at) > moment]

    def revoke(self, user, grant_id):
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            grant = session.get(ClaudeGrant, grant_id)
            if grant is None or grant.user_id != user.id or grant.revoked_at is not None:
                raise AccountError('not_found', 404)
            grant.revoked_at = now()
            kind = grant.kind
            session.add(grant)
            session.commit()
        LOGGER.info('claude grant revoked', extra={'event': 'claude_grant_revoked', 'kind': kind})

    def revoke_all(self, user):
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            count = self._revoke_all(session, user.id)
            session.commit()
        return count

    def _new_grant(self, session, user_id, kind, label, expires_at, client_id=None):
        if not self._enabled(session, user_id):
            raise AccountError('claude_gm_disabled', 403)
        moment = now()
        active = session.exec(select(func.count(ClaudeGrant.id)).where(
            ClaudeGrant.user_id == user_id, ClaudeGrant.revoked_at == None,  # noqa: E711
            ClaudeGrant.expires_at > moment)).one()
        if active >= MAX_ACTIVE_GRANTS:
            raise AccountError('too_many_connections', 409)
        grant = ClaudeGrant(user_id=user_id, kind=kind, label=label, expires_at=expires_at, client_id=client_id,
                            creator=True)
        session.add(grant)
        session.flush()
        return grant

    def personal_token(self, user, label, days):
        if not isinstance(days, int) or not PERSONAL_DAYS[0] <= days <= PERSONAL_DAYS[1]:
            raise AccountError('invalid_duration', 422)
        token = _secret('personal')
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            grant = self._new_grant(session, user.id, 'personal', label, now()+timedelta(days=days))
            session.add(ClaudeToken(token_hash=_token_hash(token), grant_id=grant.id, kind='personal',
                                    expires_at=grant.expires_at))
            session.commit()
            view = {'id': grant.id, 'token': token, 'expires_at': utc(grant.expires_at).isoformat()}
        LOGGER.info('claude personal token', extra={'event': 'claude_personal_token', 'days': days})
        return view

    # -- OAuth : enregistrement dynamique (RFC 7591) -------------------------------------------------------------------

    def redirect_allowed(self, uri):
        """HTTPS vers un hôte Claude autorisé par l'opérateur, ou boucle locale (applications natives, RFC 8252)."""
        if not isinstance(uri, str) or len(uri) > 512 or any(c.isspace() for c in uri) or '*' in uri:
            return False
        try:
            parsed = urlsplit(uri)
            parsed.port
        except ValueError:
            return False
        if parsed.username or parsed.password or parsed.fragment or not parsed.hostname:
            return False
        host = parsed.hostname.lower()
        if parsed.scheme == 'http':
            return loopback(host)
        return (parsed.scheme == 'https' and host in self.settings.claude_redirect_hosts and parsed.port is None
                and parsed.path in CALLBACK_PATHS and not parsed.query)

    def register_client(self, metadata):
        uris = metadata.get('redirect_uris')
        name = metadata.get('client_name') or 'Claude'
        # RFC 7591 §3.2.1 : une méthode d'authentification confidentielle demandée est remplacée par `none` (client public,
        # PKCE obligatoire) ; la réponse annonce la méthode réellement enregistrée.
        method = metadata.get('token_endpoint_auth_method', 'none')
        grants = metadata.get('grant_types', ['authorization_code', 'refresh_token'])
        responses = metadata.get('response_types', ['code'])
        if (not isinstance(uris, list) or not 1 <= len(uris) <= 5 or not all(self.redirect_allowed(u) for u in uris)):
            raise AccountError('invalid_redirect_uri', 400)
        if (not isinstance(name, str) or not 1 <= len(name) <= 100 or method not in ('none', 'client_secret_post', 'client_secret_basic')
                or not isinstance(grants, list) or not set(grants) <= {'authorization_code', 'refresh_token'}
                or not isinstance(responses, list) or responses != ['code']):
            raise AccountError('invalid_client_metadata', 400)
        client = ClaudeClient(client_id='claude-'+secrets.token_hex(16), client_name=name.strip() or 'Claude',
                              redirect_uris=list(dict.fromkeys(uris)))
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            # Clients jamais utilisés pour une connexion : supprimés après 24 h (l'enregistrement est anonyme).
            used = select(ClaudeGrant.client_id).where(ClaudeGrant.client_id != None)  # noqa: E711
            unused = select(ClaudeClient).where(ClaudeClient.client_id.not_in(used),
                                                ClaudeClient.client_id.not_in(select(ClaudeCode.client_id)))
            for old in session.exec(unused.where(
                    ClaudeClient.created_at < now()-timedelta(hours=UNUSED_CLIENT_HOURS)).limit(200)).all():
                session.delete(old)
            session.flush()
            # Plafond atteint : le plus ancien client inutilisé laisse sa place, pour qu'une rafale d'enregistrements
            # anonymes ne bloque jamais les vraies connexions. Refus seulement si tous les clients servent.
            excess = session.exec(select(func.count(ClaudeClient.client_id))).one()-MAX_CLIENTS+1
            if excess > 0:
                for old in session.exec(unused.order_by(ClaudeClient.created_at).limit(excess)).all():
                    session.delete(old)
                    excess -= 1
            if excess > 0:
                raise AccountError('registration_closed', 503)
            session.add(client)
            session.commit()
            session.refresh(client)
        return {'client_id': client.client_id, 'client_name': client.client_name, 'redirect_uris': client.redirect_uris,
                'token_endpoint_auth_method': 'none', 'grant_types': ['authorization_code', 'refresh_token'],
                'response_types': ['code'], 'client_id_issued_at': int(utc(client.created_at).timestamp())}

    def known_client(self, client_id):
        if not isinstance(client_id, str) or not CLIENT_ID.match(client_id):
            return False
        with Session(self.accounts.engine) as session:
            return session.get(ClaudeClient, client_id) is not None

    def client(self, client_id, redirect_uri):
        if not isinstance(client_id, str) or not CLIENT_ID.match(client_id):
            raise AccountError('invalid_client', 400)
        with Session(self.accounts.engine) as session:
            record = session.get(ClaudeClient, client_id)
        if record is None or redirect_uri not in record.redirect_uris:
            raise AccountError('invalid_client', 400)
        return record

    # -- OAuth : autorisation et jetons --------------------------------------------------------------------------------

    def check_resource(self, resource):
        """RFC 8707 : une ressource absente vaut la passerelle ; toute autre ressource est refusée."""
        if resource not in (None, '') and canonical_resource(resource) != canonical_resource(self.settings.claude_resource):
            raise AccountError('invalid_target', 400)

    def authorize(self, cookie, client_id, redirect_uri, challenge):
        if not re.fullmatch(r'[A-Za-z0-9_-]{43}', challenge or ''):
            raise AccountError('invalid_pkce', 422)
        self.client(client_id, redirect_uri)
        code = secrets.token_urlsafe(32)
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            browser = session.get(BrowserSession, digest(cookie or ''))
            user = session.get(User, browser.user_id) if browser else None
            if browser is None or browser.revoked or utc(browser.expires_at) <= now() or user is None or not user.active:
                raise AccountError('unauthorized', 401)
            if not self._enabled(session, user.id):
                raise AccountError('claude_gm_disabled', 403)
            self._purge(session)
            session.add(ClaudeCode(code_hash=digest(code), client_id=client_id, user_id=user.id,
                                   browser_hash=browser.token_hash, redirect_uri=redirect_uri, challenge=challenge,
                                   expires=now()+timedelta(seconds=CODE_SECONDS)))
            session.commit()
        return code

    def _purge(self, session):
        """Ménage borné, dans la transaction d'écriture en cours : codes expirés, jetons expirés ou déjà échangés."""
        moment = now()
        for code in session.exec(select(ClaudeCode).where(ClaudeCode.expires < moment-timedelta(hours=1)).limit(200)).all():
            session.delete(code)
        for token in session.exec(select(ClaudeToken).where(ClaudeToken.expires_at < moment).limit(200)).all():
            session.delete(token)

    def _issue(self, session, grant, *, refresh=True):
        moment = now()
        access = _secret('access')
        session.add(ClaudeToken(token_hash=_token_hash(access), grant_id=grant.id, kind='access',
                                expires_at=min(moment+timedelta(seconds=ACCESS_SECONDS), utc(grant.expires_at))))
        result = {'access_token': access, 'token_type': 'Bearer', 'expires_in': ACCESS_SECONDS,
                  'scope': 'claude-gm'}
        if refresh:
            value = _secret('refresh')
            session.add(ClaudeToken(token_hash=_token_hash(value), grant_id=grant.id, kind='refresh',
                                    expires_at=grant.expires_at))
            result['refresh_token'] = value
        return result

    def exchange(self, code, client_id, redirect_uri, verifier):
        if not isinstance(verifier, str) or not re.fullmatch(r'[A-Za-z0-9._~-]{43,128}', verifier):
            raise AccountError('invalid_grant', 400)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            record = session.get(ClaudeCode, digest(code or ''))
            client = session.get(ClaudeClient, client_id) if isinstance(client_id, str) else None
            if record is not None and record.used:
                # Code rejoué (RFC 6749 §4.1.2) : la connexion qu'il a ouverte est coupée.
                grant = session.get(ClaudeGrant, record.grant_id) if record.grant_id else None
                if grant is not None and grant.revoked_at is None:
                    grant.revoked_at = now()
                    session.add(grant)
                    session.commit()
                    LOGGER.warning('claude code replay', extra={'event': 'claude_code_replay'})
                raise AccountError('invalid_grant', 400)
            if (record is None or utc(record.expires) <= now() or client is None
                    or record.client_id != client_id or record.redirect_uri != redirect_uri
                    or redirect_uri not in client.redirect_uris or not secrets.compare_digest(record.challenge, challenge)):
                raise AccountError('invalid_grant', 400)
            record.used = True
            session.add(record)
            browser = session.get(BrowserSession, record.browser_hash)
            user = session.get(User, record.user_id)
            if (browser is None or browser.revoked or utc(browser.expires_at) <= now() or browser.user_id != record.user_id
                    or user is None or not user.active):
                session.commit()
                raise AccountError('invalid_grant', 400)
            grant = self._new_grant(session, user.id, 'oauth', client.client_name,
                                    now()+timedelta(days=GRANT_DAYS), client_id=client_id)
            record.grant_id = grant.id
            session.add(record)
            result = self._issue(session, grant)
            session.commit()
        LOGGER.info('claude oauth grant', extra={'event': 'claude_oauth_grant'})
        return result

    def refresh(self, value, client_id):
        if not isinstance(value, str) or not TOKEN.match(value) or not value.startswith(PREFIXES['refresh']):
            raise AccountError('invalid_grant', 400)
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            record = session.get(ClaudeToken, _token_hash(value))
            grant = session.get(ClaudeGrant, record.grant_id) if record else None
            if record is None or record.kind != 'refresh' or grant is None or grant.client_id != client_id:
                raise AccountError('invalid_grant', 400)
            if record.used:
                # Jeton de rafraîchissement rejoué : il a fuité. Toute la connexion est coupée (RFC 9700 §4.14.2).
                if grant.revoked_at is None:
                    grant.revoked_at = now()
                    session.add(grant)
                    session.commit()
                    LOGGER.warning('claude refresh reuse', extra={'event': 'claude_refresh_reuse'})
                raise AccountError('invalid_grant', 400)
            user = session.get(User, grant.user_id)
            if (grant.revoked_at is not None or utc(grant.expires_at) <= now() or utc(record.expires_at) <= now()
                    or user is None or not user.active or not self._enabled(session, user.id)):
                raise AccountError('invalid_grant', 400)
            record.used = True
            session.add(record)
            result = self._issue(session, grant)
            session.commit()
            return result

    def revoke_token(self, value):
        """RFC 7009 : toujours 200 ; un jeton connu coupe toute sa connexion."""
        if not isinstance(value, str) or not TOKEN.match(value):
            return
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            record = session.get(ClaudeToken, _token_hash(value))
            grant = session.get(ClaudeGrant, record.grant_id) if record else None
            if grant is not None and grant.revoked_at is None:
                grant.revoked_at = now()
                session.add(grant)
                session.commit()

    # -- Introspection par la passerelle (RFC 7662) --------------------------------------------------------------------

    def _resolve(self, session, value, moment):
        """(jeton, connexion, membre) d'un jeton d'accès ou personnel valable ; None sinon."""
        if not isinstance(value, str) or not TOKEN.match(value) or value.startswith(PREFIXES['refresh']):
            return None
        record = session.get(ClaudeToken, _token_hash(value))
        grant = session.get(ClaudeGrant, record.grant_id) if record else None
        user = session.get(User, grant.user_id) if grant else None
        if (record is None or record.kind not in ('access', 'personal') or grant is None or grant.revoked_at is not None
                or utc(grant.expires_at) <= moment or utc(record.expires_at) <= moment
                or user is None or not user.active or not self._enabled(session, user.id)):
            return None
        return record, grant, user

    def introspect(self, value):
        inactive = {'active': False}
        from rpg_hub.core.campaigns import Campaign, Membership
        with Session(self.accounts.engine) as session:
            moment = now()
            resolved = self._resolve(session, value, moment)
            if resolved is None:
                return inactive
            record, grant, user = resolved
            rows = session.exec(select(Membership, Campaign).join(Campaign, Campaign.id == Membership.campaign_id).where(
                Membership.user_id == user.id, Membership.active == True)).all()  # noqa: E712
            campaigns = {}
            for row, campaign in rows:
                profile = PROFILES.get(row.role)
                if profile is None or profile == 'player' and not self._player_help(session, row.campaign_id, user.id):
                    continue
                if profile == 'gm':  # les fiches de la campagne : celles des membres actifs
                    characters = sorted(ref for ref in session.exec(select(Membership.character_ref)
                        .join(User, User.id == Membership.user_id).where(
                        Membership.campaign_id == row.campaign_id, Membership.active == True,  # noqa: E712
                        User.active == True, Membership.character_ref != None)) if ref)  # noqa: E711,E712
                else:  # la vue joueur : sa seule fiche
                    characters = [row.character_ref] if row.character_ref else []
                campaigns[row.campaign_id] = {'profile': profile, 'names': campaign.names,
                                              'universe_ref': campaign.universe_ref, 'edition_id': campaign.edition_id,
                                              'characters': characters[:100]}
            touch = grant.last_used_at is None or (moment-utc(grant.last_used_at)).total_seconds() > USED_TOUCH_SECONDS
            result = {'active': True, 'sub': user.id, 'username': user.username, 'grant_id': grant.id,
                      'token_kind': record.kind, 'exp': int(min(utc(record.expires_at), utc(grant.expires_at)).timestamp()),
                      'campaigns': campaigns, 'creator': grant.creator is True}
        if touch:  # « dernière utilisation » visible du membre, écrite au plus une fois par minute
            with Session(self.accounts.engine) as session:
                self.accounts.transaction(session)
                current = session.get(ClaudeGrant, result['grant_id'])
                current.last_used_at = moment
                session.add(current)
                session.commit()
        return result

    # -- Profil « créateur d'univers » : jeton du codex par univers (UC-2 à UC-4) ----------------------------------------

    def codex_token(self, value, universe, issuer):
        """Jeton utilisateur du codex pour la passerelle : 5 min au plus (jamais au-delà de la connexion Claude), sans
        campagne, limité à `universe` (lecture et écriture) ou, sans univers, en lecture seule pour lister les univers
        du membre. Les droits réels (créateur, co-créateur) sont décidés par le codex."""
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            moment = now()
            resolved = self._resolve(session, value, moment)
            if resolved is None:
                raise AccountError('invalid_token', 403)
            record, grant, user = resolved
            if grant.creator is not True:  # connexion antérieure au profil : aucun jeton d'écriture du codex
                raise AccountError('invalid_token', 403)
            remaining = int((min(utc(record.expires_at), utc(grant.expires_at)) - moment).total_seconds())
            if remaining < 1:
                raise AccountError('invalid_token', 403)
            extra = issuer.codex_claims(session, user, 'rpg-codex') or {}
            if universe is not None:
                extra['universe'] = universe
            return issuer.sign(session, subject=user.id, use='user', audience='rpg-codex',
                               scopes=['codex:read', 'codex:write'] if universe is not None else ['codex:read'],
                               roles=['user'], campaigns={}, extra=extra, ttl=min(CODEX_TOKEN_SECONDS, remaining))

    # -- Aide du joueur (CM-24) ----------------------------------------------------------------------------------------

    def _player_help(self, session, campaign_id, user_id):
        everyone = session.get(ClaudePlayerHelp, (campaign_id, '*'))
        mine = session.get(ClaudePlayerHelp, (campaign_id, user_id))
        return not (everyone and everyone.by_gm) and not (mine and (mine.by_gm or mine.by_player))

    def help_settings(self, actor, campaign_id, campaigns):
        from rpg_hub.core.campaigns import Membership
        if actor['token_use'] != 'user':  # réglage de membres : jamais lu par un service
            raise AccountError('forbidden', 403)
        with Session(self.accounts.engine) as session:
            _, role = campaigns.member(session, actor, campaign_id)
            everyone = session.get(ClaudePlayerHelp, (campaign_id, '*'))
            mine = session.get(ClaudePlayerHelp, (campaign_id, actor['sub']))
            view = {'campaign_ref': campaign_id, 'role': role, 'campaign_enabled': not (everyone and everyone.by_gm),
                    'self_enabled': not (mine and mine.by_player), 'gm_enabled_for_me': not (mine and mine.by_gm)}
            if role == 'gm':
                players = session.exec(select(Membership, User).join(User, User.id == Membership.user_id).where(
                                       Membership.campaign_id == campaign_id, Membership.active == True,  # noqa: E712
                                       User.active == True, Membership.role == 'player')  # noqa: E712
                                       .order_by(User.username)).all()
                view['players'] = []
                for player, member in players:
                    row = session.get(ClaudePlayerHelp, (campaign_id, player.user_id))
                    view['players'].append({'user_id': player.user_id, 'username': member.username, 'gm_enabled': not (row and row.by_gm),
                                            'self_enabled': not (row and row.by_player),
                                            'effective': self._player_help(session, campaign_id, player.user_id)})
            return view

    def set_help(self, actor, campaign_id, campaigns, *, enabled, target):
        """target : 'campaign' (MJ, tous les joueurs), 'me' (le membre pour lui-même) ou un user_id (MJ, ce joueur)."""
        from rpg_hub.core.campaigns import Membership
        if actor['token_use'] != 'user':
            raise AccountError('forbidden', 403)
        with Session(self.accounts.engine) as session:
            self.accounts.transaction(session)
            _, role = campaigns.member(session, actor, campaign_id)
            if target == 'me':
                key, attribute = actor['sub'], 'by_player'
            else:
                if role != 'gm':
                    raise AccountError('forbidden', 403)
                key, attribute = ('*', 'by_gm') if target == 'campaign' else (target, 'by_gm')
                if key != '*':
                    member = session.get(Membership, (campaign_id, key))
                    if member is None or not member.active or member.role != 'player':
                        raise AccountError('not_found', 404)
            row = session.get(ClaudePlayerHelp, (campaign_id, key)) or ClaudePlayerHelp(campaign_id=campaign_id, user_id=key)
            setattr(row, attribute, not enabled)
            if row.by_gm or row.by_player:
                session.add(row)
            elif session.get(ClaudePlayerHelp, (campaign_id, key)) is not None:
                session.delete(row)
            session.commit()
        return self.help_settings(actor, campaign_id, campaigns)
