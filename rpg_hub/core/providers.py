"""Fournisseurs d'IA en production, lots 0 à 2 (FIP-1 à FIP-16).

Chaque membre enregistre une fois ses clés (Claude API, OpenRouter) ou déclare prêter son abonnement Claude. Une clé est
chiffrée (Fernet) avec la clé maître hors base (HUB_PROVIDER_KEY_FILE) et n'est jamais renvoyée en clair : le navigateur
n'en voit que les 4 derniers caractères, et seuls rpg-gm-agents et rpg-media, qui partagent la clé maître, reçoivent le
texte chiffré pour le déchiffrer au moment de l'appel (FIP-7). L'hôte désigne le membre fournisseur d'une partie et son
ordre de relève ; une clé ou un abonnement ne sert qu'après l'accord de son propriétaire, pour la partie ou la campagne.

Lot 2 : chaque membre fixe ses plafonds par séance et par mois (FIP-15), valables pour toutes les parties qui utilisent sa
clé. gm-agents réserve l'estimation de chaque appel avant de l'envoyer (refus si un plafond serait dépassé), puis la
remplace par le coût calculé sur l'usage renvoyé par le fournisseur ; à 80 % d'un plafond, une alerte va au seul membre
qui paie (FIP-16). Les montants ne sont visibles que par lui (FIP-23).
"""
from datetime import datetime
import logging
from uuid import uuid4

import httpx
from sqlalchemy import Column, JSON, UniqueConstraint, func
from sqlmodel import Field, Session, SQLModel, select

from .accounts import AccountError, User, now, utc
from .campaigns import Membership

logger = logging.getLogger('rpg.hub')

KEY_KINDS = ('claude_api', 'openrouter')
KINDS = KEY_KINDS + ('claude_subscription',)
TEST_RESULTS = ('valid', 'refused', 'no_credit', 'unavailable')
# Liste courte de l'hôte (FIP-5). Coût estimé d'une séance d'environ 3 h (une centaine de tours), d'après la recette
# Claude API du 02/12/2026 (12 tours : Haiku 0,024 $, Sonnet 0,46 $) : une estimation, jamais une facture.
MODELS = {
    'claude_api': [{'id': 'claude-haiku-5-5', 'name': 'Claude Haiku 5.5', 'session_usd': '0.25'},
                   {'id': 'claude-sonnet-5-5', 'name': 'Claude Sonnet 5.5', 'session_usd': '4.00'}],
    'openrouter': [{'id': 'anthropic/claude-haiku-5.5', 'name': 'Claude Haiku 5.5 (OpenRouter)', 'session_usd': '0.30'},
                   {'id': 'anthropic/claude-sonnet-5.5', 'name': 'Claude Sonnet 5.5 (OpenRouter)', 'session_usd': '4.50'}],
    'claude_subscription': [],
}
TEST_MODEL = 'claude-haiku-5-5'
MAX_FALLBACK = 4
# FIP-15 : plafonds proposés par défaut, en dollars (la monnaie des factures Claude API et OpenRouter).
DEFAULT_LIMITS = {'session_usd': 5.0, 'month_usd': 20.0}
ALERT_THRESHOLD = 80  # FIP-16 : alerte à 80 % de chaque plafond
BLOCKED_THRESHOLD = 100  # plafond atteint : un appel du MJ IA a été refusé
# Saisie vocale, lot 3 (SV-5) : un appel de transcription de secours, réservé et rapproché par rpg-media seul.
TRANSCRIPTION = 'transcription'


class ProviderCredential(SQLModel, table=True):
    """Fournisseur d'un membre : une clé chiffrée par type, ou la déclaration de prêt de l'abonnement Claude."""
    user_id: str = Field(foreign_key='user.id', primary_key=True)
    kind: str = Field(primary_key=True)
    ciphertext: str | None = None
    last4: str | None = None
    # FIP-24 : la clé OpenRouter ne sert aux images et voix de rpg-media que si le membre l'a choisie pour cela.
    media: bool = False
    created_at: datetime
    updated_at: datetime
    tested_at: datetime | None = None
    test_result: str | None = None


class ProviderConsent(SQLModel, table=True):
    """Accord d'un membre désigné : demandé, accepté (pour la séance ou toute la campagne), refusé ou retiré ; il porte
    sur des termes précis, la liste des [façon, modèle] pour lesquels ce membre est désigné."""
    id: str = Field(default_factory=lambda: 'provider-consent/' + str(uuid4()), primary_key=True)
    user_id: str = Field(foreign_key='user.id', index=True)
    campaign_id: str = Field(foreign_key='campaign.id', index=True)
    session_id: str | None = Field(default=None, foreign_key='gamesession.id', index=True)
    terms: list = Field(default_factory=list, sa_column=Column(JSON, nullable=False))
    scope: str = 'game'
    status: str = 'requested'
    requested_by: str = Field(foreign_key='user.id')
    requested_at: datetime
    responded_at: datetime | None = None


class CampaignAiConfig(SQLModel, table=True):
    """Configuration de la partie (toutes les séances de la campagne) : façon de faire tourner le MJ IA, modèle,
    fournisseur principal, ordre de relève ; modifiable tant qu'aucune séance n'est en cours."""
    campaign_id: str = Field(foreign_key='campaign.id', primary_key=True)
    mode: str
    model: str | None = None
    provider_id: str = Field(foreign_key='user.id')
    # [{"user_id", "mode", "model"}] dans l'ordre de relève choisi par l'hôte.
    fallback: list = Field(default_factory=list, sa_column=Column(JSON, nullable=False))
    updated_at: datetime


class ProviderLimit(SQLModel, table=True):
    """Plafonds personnels d'un membre (FIP-15) ; sans ligne, les valeurs par défaut."""
    user_id: str = Field(foreign_key='user.id', primary_key=True)
    session_usd: float
    month_usd: float
    updated_at: datetime


class ProviderUse(SQLModel, table=True):
    """Consommation : un appel du MJ IA avec la clé d'un membre, ou une transcription de secours (`kind` =
    « transcription », saisie vocale lot 3), qui compte pour les mêmes plafonds. Réservé à son estimation avant l'appel, puis rapproché
    du coût calculé sur l'usage renvoyé par le fournisseur. Un appel jamais rapproché reste compté à son estimation."""
    id: str = Field(default_factory=lambda: 'provider-use/' + str(uuid4()), primary_key=True)
    user_id: str = Field(foreign_key='user.id', index=True)
    campaign_id: str = Field(foreign_key='campaign.id', index=True)
    session_id: str = Field(foreign_key='gamesession.id', index=True)
    kind: str
    model: str | None = None
    status: str = 'reserved'  # reserved | settled
    estimate_usd: float
    amount_usd: float  # ce qui compte pour les plafonds : l'estimation, puis le coût rapproché
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    created_at: datetime = Field(index=True)
    settled_at: datetime | None = None


class ProviderAlert(SQLModel, table=True):
    """Alerte à 80 % d'un plafond (FIP-16), une par plafond et par période (séance ou mois), pour le seul membre qui paie."""
    __table_args__ = (UniqueConstraint('user_id', 'scope', 'period', 'threshold'),)
    id: str = Field(default_factory=lambda: 'provider-alert/' + str(uuid4()), primary_key=True)
    user_id: str = Field(foreign_key='user.id', index=True)
    scope: str  # session | month
    period: str  # identifiant de la séance, ou AAAA-MM
    threshold: int
    spent_usd: float
    cap_usd: float
    created_at: datetime
    seen_at: datetime | None = None


def month_start(moment):
    return moment.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def load_cipher(path):
    """Clé maître Fernet lue dans un fichier privé (0600, sans lien) ; None : l'enregistrement des clés est désactivé."""
    if not path:
        return None
    from cryptography.fernet import Fernet
    from rpg_kit.secrets import PrivateFileError, read_private_file
    try:
        key = read_private_file(path, 129).strip()
        if len(key) != 44:
            raise ValueError('invalid length')
        return Fernet(key)
    except PrivateFileError as error:
        if error.reason == 'missing':
            logger.info('AI provider keys disabled: master key file not found')
        else:
            logger.warning('AI provider keys disabled: master key file refused (%s)', error.reason)
    except Exception as error:  # jamais le contenu de la clé, seulement le type d'erreur
        logger.warning('AI provider keys disabled: master key unusable (%s)', type(error).__name__)
    return None


def check_key(kind, key, transport=None):
    """« Tester » (FIP-8) : un appel minimal, résultat en clair. Jamais la clé ni le corps de réponse dans un journal."""
    try:
        with httpx.Client(timeout=15, follow_redirects=False, trust_env=False, transport=transport) as client:
            if kind == 'openrouter':
                # Lecture gratuite des limites de la clé : ni jeton ni coût.
                response = client.get('https://openrouter.ai/api/v1/key', headers={'Authorization': 'Bearer ' + key})
                if response.status_code in (401, 403):
                    return 'refused'
                if response.status_code == 402:
                    return 'no_credit'
                if response.status_code != 200:
                    return 'unavailable'
                data = response.json().get('data') or {}
                remaining = data.get('limit_remaining')
                if isinstance(remaining, (int, float)) and remaining <= 0:
                    return 'no_credit'
                # Une clé sans limite propre dépend du solde du compte ; réponse illisible : on ne conclut pas.
                credits = client.get('https://openrouter.ai/api/v1/credits', headers={'Authorization': 'Bearer ' + key})
                if credits.status_code == 200:
                    data = credits.json().get('data') or {}
                    total, used = data.get('total_credits'), data.get('total_usage')
                    if isinstance(total, (int, float)) and isinstance(used, (int, float)) and total - used <= 0:
                        return 'no_credit'
                return 'valid'
            # Claude API : un seul jeton de sortie sur le plus petit modèle (une fraction de centime).
            response = client.post('https://api.anthropic.com/v1/messages', headers={
                'x-api-key': key, 'anthropic-version': '2023-06-01', 'content-type': 'application/json'},
                json={'model': TEST_MODEL, 'max_tokens': 1, 'messages': [{'role': 'user', 'content': 'ok'}]})
            if response.status_code in (401, 403):
                return 'refused'
            if response.status_code == 402:
                return 'no_credit'
            if response.status_code == 400:
                message = str(((response.json() or {}).get('error') or {}).get('message', '')).lower()
                return 'no_credit' if 'credit' in message or 'billing' in message else 'unavailable'
            return 'valid' if response.status_code == 200 else 'unavailable'
    except Exception:
        return 'unavailable'


class Providers:
    def __init__(self, accounts, cipher, *, transport=None):
        self.accounts, self.cipher, self.transport = accounts, cipher, transport

    # ---- « Mes fournisseurs d'IA » (lot 0) ----
    def overview(self, user):
        with Session(self.accounts.engine) as db:
            rows = db.exec(select(ProviderCredential).where(ProviderCredential.user_id == user.id)).all()
            return {'items': [self.view(row) for row in sorted(rows, key=lambda r: KINDS.index(r.kind))],
                    'keys_enabled': self.cipher is not None, 'models': MODELS}

    @staticmethod
    def view(row):
        return {'kind': row.kind, 'last4': row.last4, 'media': row.media, 'updated_at': utc(row.updated_at),
                'tested_at': utc(row.tested_at) if row.tested_at else None, 'test_result': row.test_result}

    def save(self, user, kind, api_key=None, media=None):
        if kind not in KINDS:
            raise AccountError('not_found', 404)
        if kind in KEY_KINDS and api_key is not None and self.cipher is None:
            raise AccountError('provider_keys_disabled', 503)
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            row = db.get(ProviderCredential, (user.id, kind))
            if kind in KEY_KINDS and api_key is None and row is None:
                raise AccountError('api_key_required', 422)
            if row is None:
                row = ProviderCredential(user_id=user.id, kind=kind, created_at=now(), updated_at=now())
            if api_key is not None:
                row.ciphertext = self.cipher.encrypt(api_key.encode()).decode()
                row.last4, row.tested_at, row.test_result = api_key[-4:], None, None
            if media is not None:
                if kind != 'openrouter':
                    raise AccountError('media_openrouter_only', 422)
                row.media = media
            row.updated_at = now()
            db.add(row)
            db.commit()
            return self.view(row)

    def delete(self, user, kind):
        """« Supprimer » : effacement immédiat et définitif de la ligne, donc du texte chiffré."""
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            row = db.get(ProviderCredential, (user.id, kind))
            if row is None:
                raise AccountError('not_found', 404)
            db.delete(row)
            db.commit()

    def test(self, user, kind):
        if kind not in KEY_KINDS:
            raise AccountError('not_found', 404)
        with Session(self.accounts.engine) as db:
            row = db.get(ProviderCredential, (user.id, kind))
            if row is None or not row.ciphertext:
                raise AccountError('not_found', 404)
            ciphertext = row.ciphertext
        if self.cipher is None:
            raise AccountError('provider_keys_disabled', 503)
        try:
            key = self.cipher.decrypt(ciphertext.encode()).decode()
        except Exception:
            raise AccountError('provider_key_unreadable', 409) from None
        result = check_key(kind, key, self.transport)
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            row = db.get(ProviderCredential, (user.id, kind))
            if row is None or row.ciphertext != ciphertext:
                raise AccountError('conflict', 409)  # supprimée ou remplacée pendant le test
            row.tested_at, row.test_result = now(), result
            db.add(row)
            db.commit()
            return self.view(row)

    # ---- Désignation et accords (lot 1) ----
    # La configuration vaut pour la campagne (toutes ses séances) ; un accord porte sur une séance ou sur toute la
    # campagne, et toujours sur la façon et le modèle acceptés (« termes ») : les changer redemande l'accord.
    @staticmethod
    def chain(config):
        return [{'user_id': config.provider_id, 'mode': config.mode, 'model': config.model}] + [
            {'user_id': i['user_id'], 'mode': i['mode'], 'model': i.get('model')} for i in config.fallback]

    def terms(self, config, user_id):
        return sorted({(i['mode'], i['model'] or '') for i in self.chain(config) if i['user_id'] == user_id})

    @staticmethod
    def same_terms(row, terms):
        return sorted(tuple(t) for t in (row.terms or [])) == terms

    def consented(self, db, user_id, session_id, config):
        terms = self.terms(config, user_id)
        rows = db.exec(select(ProviderConsent).where(ProviderConsent.user_id == user_id,
                                                     ProviderConsent.status == 'accepted',
                                                     ProviderConsent.campaign_id == config.campaign_id)).all()
        return bool(terms) and any((row.scope == 'campaign' or row.session_id is not None and row.session_id == session_id)
                                   and self.same_terms(row, terms) for row in rows)

    @staticmethod
    def has_provider(db, user_id, mode):
        row = db.get(ProviderCredential, (user_id, mode))
        return row is not None and (mode == 'claude_subscription' or bool(row.ciphertext))

    @staticmethod
    def active_member(db, campaign_id, user_id):
        member, user = db.get(Membership, (campaign_id, user_id)), db.get(User, user_id)
        return member is not None and member.active and user is not None and user.active

    @staticmethod
    def upcoming(db, campaign_id):
        """Les séances à venir (ouvertes, puis planifiées par date)."""
        from .sessions import GameSession
        rows = db.exec(select(GameSession).where(GameSession.campaign_id == campaign_id,
                                                 GameSession.state.in_(['open', 'planned']))).all()
        return sorted(rows, key=lambda g: (g.state != 'open', g.scheduled_at))

    def next_session(self, db, campaign_id):
        """La séance pour laquelle on demande l'accord : la prochaine non close (ouverte ou planifiée)."""
        return next(iter(self.upcoming(db, campaign_id)), None)

    def configure(self, db, actor, campaign, *, mode, model, provider_id=None, fallback=()):
        """L'hôte choisit la façon, le modèle, le membre fournisseur (lui-même par défaut, FIP-11) et la relève ;
        entre deux séances seulement (FIP-2) : en partie, seule la relève change le fournisseur."""
        from .sessions import GameSession
        if actor['token_use'] != 'user':
            raise AccountError('forbidden', 403)
        if db.exec(select(GameSession).where(GameSession.campaign_id == campaign.id,
                                             GameSession.state == 'running')).first() is not None:
            raise AccountError('ai_config_locked', 409)
        provider_id = provider_id or actor['sub']
        chain = [{'user_id': provider_id, 'mode': mode, 'model': model}] + [dict(item) for item in fallback]
        if len(chain) > MAX_FALLBACK + 1:
            raise AccountError('invalid_ai_config', 422)
        seen = set()
        for item in chain:
            self.check_choice(item['mode'], item['model'])
            if (item['user_id'], item['mode']) in seen or not self.active_member(db, campaign.id, item['user_id']):
                raise AccountError('invalid_ai_config' if (item['user_id'], item['mode']) in seen
                                   else 'invalid_provider_member', 422)
            seen.add((item['user_id'], item['mode']))
        config = db.get(CampaignAiConfig, campaign.id) or CampaignAiConfig(
            campaign_id=campaign.id, mode=mode, provider_id=provider_id, updated_at=now())
        config.mode, config.model, config.provider_id = mode, model, provider_id
        config.fallback, config.updated_at = chain[1:], now()
        db.add(config)
        db.flush()
        # De nouveaux termes valent pour toutes les séances à venir ; sans séance à venir, une demande sans séance.
        for game in self.upcoming(db, campaign.id) or [None]:
            self.ensure_requests(db, config, game, actor['sub'])
        return config

    def ensure_requests(self, db, config, game, requested_by):
        """FIP-12 : une demande à chaque membre désigné qui n'a pas d'accord valable pour cette séance et ces termes.
        Un refus sur les mêmes termes reste un refus ; de nouveaux termes sont une nouvelle demande."""
        session_id = game.id if game is not None else None
        for user_id in dict.fromkeys(item['user_id'] for item in self.chain(config)):
            terms = self.terms(config, user_id)
            if self.consented(db, user_id, session_id, config):
                continue
            row = db.exec(select(ProviderConsent).where(ProviderConsent.user_id == user_id,
                                                        ProviderConsent.campaign_id == config.campaign_id,
                                                        ProviderConsent.session_id == session_id)).first()
            if row is None:
                db.add(ProviderConsent(user_id=user_id, campaign_id=config.campaign_id, session_id=session_id,
                                       terms=[list(t) for t in terms], requested_by=requested_by, requested_at=now()))
            elif not self.same_terms(row, terms):
                row.status, row.scope, row.terms = 'requested', 'game', [list(t) for t in terms]
                row.requested_by, row.requested_at, row.responded_at = requested_by, now(), None
                db.add(row)

    def guard_start(self, db, game, campaign):
        """Pas de démarrage en MJ IA tant que le fournisseur principal n'a pas accepté (FIP-12), par toute voie."""
        if campaign.gm_type != 'ai':
            return
        config = db.get(CampaignAiConfig, campaign.id)
        if config is None or self.ready(db, game, config):
            return
        self.ensure_requests(db, config, game, campaign.owner_id)
        db.commit()  # les demandes restent, même si le démarrage est refusé
        raise AccountError('ai_provider_pending', 409)

    def session_planned(self, game):
        """Nouvelle séance d'une campagne MJ IA : les accords limités à une séance sont redemandés tout de suite."""
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            config = db.get(CampaignAiConfig, game.campaign_id)
            if config is not None:
                from .campaigns import Campaign
                self.ensure_requests(db, config, game, db.get(Campaign, game.campaign_id).owner_id)
                db.commit()

    def ready(self, db, game, config):
        return (self.consented(db, config.provider_id, game.id, config)
                and self.has_provider(db, config.provider_id, config.mode)
                and self.active_member(db, config.campaign_id, config.provider_id))

    @staticmethod
    def check_choice(mode, model):
        if mode not in KINDS:
            raise AccountError('invalid_ai_config', 422)
        if mode == 'claude_subscription':
            if model is not None:
                raise AccountError('invalid_ai_config', 422)
        elif model not in {item['id'] for item in MODELS[mode]}:
            raise AccountError('invalid_ai_config', 422)

    def status(self, db, user_id, session_id, config):
        if self.consented(db, user_id, session_id, config):
            return 'accepted'
        row = db.exec(select(ProviderConsent).where(ProviderConsent.user_id == user_id,
                                                    ProviderConsent.campaign_id == config.campaign_id,
                                                    ProviderConsent.session_id == session_id)).first()
        return row.status if row and row.status != 'accepted' else 'requested'

    def campaign_view(self, db, campaign, game=None):
        """Ce que voit l'hôte (FIP-1, FIP-23) pour une séance (par défaut la prochaine) : qui fournit, son accord, qui
        n'a pas répondu, les membres désignables ; aucun montant."""
        from .sessions import GameSession
        config = db.get(CampaignAiConfig, campaign.id)
        if config is None:
            return None
        game = game or self.next_session(db, campaign.id)
        session_id = game.id if game is not None else None

        def entry(item):
            user = db.get(User, item['user_id'])
            return {'user_id': item['user_id'], 'username': user.username if user else None, 'mode': item['mode'],
                    'model': item['model'], 'consent': self.status(db, item['user_id'], session_id, config),
                    'ready': self.has_provider(db, item['user_id'], item['mode'])
                             and self.active_member(db, campaign.id, item['user_id'])}
        provider, *fallback = [entry(item) for item in self.chain(config)]
        pending = list(dict.fromkeys(e['username'] for e in [provider] + fallback if e['consent'] == 'requested'))
        members = db.exec(select(Membership, User).join(User, User.id == Membership.user_id).where(
            Membership.campaign_id == campaign.id, Membership.active == True, User.active == True)).all()  # noqa: E712
        running = db.exec(select(GameSession).where(GameSession.campaign_id == campaign.id,
                                                    GameSession.state == 'running')).first()
        return {'mode': config.mode, 'model': config.model, 'provider': provider, 'fallback': fallback,
                'pending': pending, 'session_id': session_id, 'editable': running is None,
                'ready': game is not None and provider['consent'] == 'accepted' and provider['ready'],
                'members': [{'user_id': u.id, 'username': u.username} for _, u in members]}

    def game_view(self, db, game, campaign):
        """Le salon d'une séance close montre la prochaine séance de la campagne."""
        return self.campaign_view(db, campaign, game if game.state != 'closed' else None)

    @staticmethod
    def model_name(mode, model):
        return next((m['name'] for m in MODELS.get(mode, []) if m['id'] == model), None)

    def public_view(self, db, game, campaign):
        """Lot 5 (FIP-21 à FIP-23) : ce que voit chaque joueur de la partie, à la création comme dans le salon : la façon,
        le modèle et le membre dont la clé ou l'abonnement fait tourner le MJ IA, et à qui partent les échanges ; jamais
        un montant. Le fournisseur principal ; la table annonce ensuite les relèves (lot 4)."""
        config = db.get(CampaignAiConfig, campaign.id) if campaign.gm_type == 'ai' else None
        if config is None:
            return None
        user = db.get(User, config.provider_id)
        return {'mode': config.mode, 'model': config.model, 'model_name': self.model_name(config.mode, config.model),
                'member': user.username if user else None, 'user_id': config.provider_id,
                'recipient': 'openrouter' if config.mode == 'openrouter' else 'anthropic',
                'accepted': self.consented(db, config.provider_id, game.id, config)}

    def requests(self, user):
        from .sessions import GameSession
        from .campaigns import Campaign
        with Session(self.accounts.engine) as db:
            rows = db.exec(select(ProviderConsent).where(ProviderConsent.user_id == user.id)
                           .order_by(ProviderConsent.requested_at.desc())).all()
            items = []
            for row in rows:
                game = db.get(GameSession, row.session_id) if row.session_id else None
                campaign, host = db.get(Campaign, row.campaign_id), db.get(User, row.requested_by)
                modes = [t[0] for t in row.terms or []]
                names = (game or campaign).names if (game or campaign) else {}
                items.append({'id': row.id, 'status': row.status, 'scope': row.scope, 'session_id': row.session_id,
                              'campaign_id': row.campaign_id, 'host': host.username if host else None,
                              'name': names.get('fr') or names.get('en'),
                              'terms': [{'mode': t[0], 'model': t[1] or None} for t in row.terms or []],
                              'modes': modes, 'missing': [m for m in modes if not self.has_provider(db, user.id, m)],
                              # Périmée : séance close, termes remplacés, ou demande sans séance alors qu'une existe.
                              'closed': (game is not None and game.state == 'closed') or row.status == 'requested' and (
                                  (config := db.get(CampaignAiConfig, row.campaign_id)) is None
                                  or not self.same_terms(row, self.terms(config, user.id))
                                  or game is None and self.next_session(db, row.campaign_id) is not None),
                              'requested_at': utc(row.requested_at),
                              'responded_at': utc(row.responded_at) if row.responded_at else None})
            return {'items': items,
                    'pending': sum(1 for item in items if item['status'] == 'requested' and not item['closed']),
                    'alerts': self.unseen_alerts(db, user.id)}

    def respond(self, user, ident, decision, scope='game'):
        """Accepter (séance ou campagne, FIP-13), refuser, ou retirer son accord à tout moment (FIP-14)."""
        from .sessions import GameSession
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            row = db.get(ProviderConsent, ident)
            if row is None or row.user_id != user.id:
                raise AccountError('not_found', 404)
            allowed = {'accept': ('requested', 'refused', 'withdrawn'), 'refuse': ('requested',),
                       'withdraw': ('accepted',)}[decision]
            if row.status not in allowed:
                raise AccountError('invalid_transition', 409)
            if decision == 'accept':
                game = db.get(GameSession, row.session_id) if row.session_id else None
                if scope == 'game' and game is None or game is not None and game.state == 'closed':
                    raise AccountError('invalid_transition', 409)  # demande périmée ou sans séance
                config = db.get(CampaignAiConfig, row.campaign_id)
                if config is None or not self.same_terms(row, self.terms(config, user.id)):
                    raise AccountError('invalid_transition', 409)  # termes remplacés depuis
                if any(not self.has_provider(db, user.id, t[0]) for t in row.terms or []):
                    raise AccountError('provider_missing', 409)  # enregistrer d'abord la clé ou l'abonnement
                row.status, row.scope = 'accepted', scope
            else:
                row.status = 'refused' if decision == 'refuse' else 'withdrawn'
            row.responded_at = now()
            db.add(row)
            db.commit()
        return self.requests(user)

    # ---- Services (rpg-media, rpg-gm-agents) ----
    def credential(self, caller, user_id, kind, purpose, session_id=None, *, model=None, estimate_usd=None,
                   campaign_id=None):
        """Le texte chiffré d'une clé, pour le seul service qui en a l'usage et le droit ; jamais la clé en clair.
        Pour une partie, l'estimation de l'appel est réservée sous les plafonds du membre (FIP-15) avant tout envoi."""
        from .sessions import GameSession
        if kind not in KEY_KINDS:
            raise AccountError('not_found', 404)
        if purpose in ('game', TRANSCRIPTION) and estimate_usd is None:
            raise AccountError('validation_error', 422)  # pas d'appel sans vérification des plafonds
        if purpose == TRANSCRIPTION and campaign_id is None:
            raise AccountError('validation_error', 422)
        with Session(self.accounts.engine) as db:
            if purpose != 'media':
                self.accounts.transaction(db)  # réservations sérialisées : deux appels ne dépassent pas ensemble
            if purpose in ('media', TRANSCRIPTION) and (caller != 'service/media' or kind != 'openrouter'):
                raise AccountError('forbidden', 403)  # avant tout : un autre service n'apprend pas qui a une clé
            owner = db.get(User, user_id)
            row = db.get(ProviderCredential, (user_id, kind))
            if owner is None or not owner.active or row is None or not row.ciphertext:
                raise AccountError('not_found', 404)
            if purpose in ('media', TRANSCRIPTION) and not row.media:
                raise AccountError('forbidden', 403)
            if purpose == 'media':
                return {'user_id': user_id, 'kind': kind, 'ciphertext': row.ciphertext, 'last4': row.last4}
            if purpose == TRANSCRIPTION:
                # SV-5, FIP-24 : la clé du joueur qui parle, membre actif de la campagne, pendant une séance ouverte ou en
                # cours (ses plafonds sont ceux de cette séance) ; aucune séance, aucun secours payant.
                sessions = (db.exec(select(GameSession).where(GameSession.campaign_id == campaign_id,
                                                              GameSession.state.in_(['running', 'open']))).all()
                            if self.active_member(db, campaign_id, user_id) else [])
                # La séance en cours d'abord, sinon la prochaine ouverte : ce sont ses plafonds qui comptent.
                game = min(sessions, key=lambda g: (g.state != 'running', g.scheduled_at, g.id), default=None)
                if game is None:
                    raise AccountError('forbidden', 403)
                kind = TRANSCRIPTION
            else:
                game = db.get(GameSession, session_id) if session_id else None
                config = db.get(CampaignAiConfig, game.campaign_id) if game else None
                if (caller != 'service/gm-agents' or config is None or game.state not in ('open', 'running')
                        or not any(i['user_id'] == user_id and i['mode'] == kind for i in self.chain(config))
                        or not self.active_member(db, game.campaign_id, user_id)
                        or not self.consented(db, user_id, game.id, config)):
                    raise AccountError('forbidden', 403)  # FIP-12 : jamais sans accord accepté
            use = self.reserve(db, user_id, kind, game, model, estimate_usd)
            result = {'user_id': user_id, 'kind': row.kind, 'ciphertext': row.ciphertext, 'last4': row.last4,
                      'reservation': use.id}
            db.commit()
            return result

    # ---- Plafonds et consommation (lot 2) ----
    @staticmethod
    def limits_of(db, user_id):
        row = db.get(ProviderLimit, user_id)
        if row is None:
            return {**DEFAULT_LIMITS, 'default': True}
        return {'session_usd': row.session_usd, 'month_usd': row.month_usd, 'default': False}

    @staticmethod
    def spent(db, user_id, *, session_id=None, since=None):
        query = select(func.coalesce(func.sum(ProviderUse.amount_usd), 0.0)).where(ProviderUse.user_id == user_id)
        if session_id is not None:
            query = query.where(ProviderUse.session_id == session_id)
        if since is not None:
            query = query.where(ProviderUse.created_at >= since)
        return float(db.exec(query).one())

    def reserve(self, db, user_id, kind, game, model, estimate):
        """FIP-15 : l'appel n'est envoyé que si son estimation tient sous le plafond de la séance et sous celui du mois."""
        limits, moment = self.limits_of(db, user_id), now()
        start = month_start(moment)
        for scope, period, spent, cap in (
                ('session', game.id, self.spent(db, user_id, session_id=game.id), limits['session_usd']),
                ('month', start.strftime('%Y-%m'), self.spent(db, user_id, since=start), limits['month_usd'])):
            if spent + estimate > cap:
                # Le membre est bloqué : alerte « plafond atteint » (100), distincte de celle des 80 %.
                self.ensure_alert(db, user_id, scope, period, spent, cap, BLOCKED_THRESHOLD)
                db.commit()
                logger.info('AI provider call refused: %s cap reached', scope)
                raise AccountError(f'provider_{scope}_cap', 409)
        use = ProviderUse(user_id=user_id, campaign_id=game.campaign_id, session_id=game.id, kind=kind, model=model,
                          estimate_usd=estimate, amount_usd=estimate, created_at=moment)
        db.add(use)
        return use

    def settle(self, caller, ident, usage):
        """Rapprochement après l'appel : le coût calculé sur l'usage renvoyé par le fournisseur remplace l'estimation,
        puis l'alerte à 80 % de chaque plafond est posée pour le seul membre qui paie (FIP-16)."""
        if caller not in ('service/gm-agents', 'service/media'):
            raise AccountError('forbidden', 403)
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            use = db.get(ProviderUse, ident)
            if use is None:
                raise AccountError('not_found', 404)
            # Chaque service ne rapproche que ses appels : rpg-media ses transcriptions, gm-agents ceux du MJ IA.
            if (use.kind == TRANSCRIPTION) != (caller == 'service/media'):
                raise AccountError('forbidden', 403)
            if use.status != 'reserved':
                raise AccountError('invalid_transition', 409)
            use.status, use.settled_at, use.amount_usd = 'settled', now(), usage['cost_usd']
            for name in ('input_tokens', 'output_tokens', 'cache_read_tokens', 'cache_write_tokens'):
                setattr(use, name, usage[name])
            db.add(use)
            db.flush()
            limits = self.limits_of(db, use.user_id)
            start = month_start(utc(use.created_at))
            for scope, period, spent, cap in (
                    ('session', use.session_id, self.spent(db, use.user_id, session_id=use.session_id),
                     limits['session_usd']),
                    ('month', start.strftime('%Y-%m'), self.spent(db, use.user_id, since=start), limits['month_usd'])):
                if spent >= cap * ALERT_THRESHOLD / 100:
                    self.ensure_alert(db, use.user_id, scope, period, spent, cap)
            db.commit()
        return {'ok': True}

    @staticmethod
    def ensure_alert(db, user_id, scope, period, spent, cap, threshold=ALERT_THRESHOLD):
        """Une alerte par plafond, par période et par seuil, pour le seul membre qui paie (FIP-16)."""
        if db.exec(select(ProviderAlert).where(ProviderAlert.user_id == user_id, ProviderAlert.scope == scope,
                                               ProviderAlert.period == period,
                                               ProviderAlert.threshold == threshold)).first() is None:
            db.add(ProviderAlert(user_id=user_id, scope=scope, period=period, threshold=threshold,
                                 spent_usd=spent, cap_usd=cap, created_at=now()))

    def set_limits(self, user, session_usd, month_usd):
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            row = db.get(ProviderLimit, user.id) or ProviderLimit(user_id=user.id, session_usd=session_usd,
                                                                  month_usd=month_usd, updated_at=now())
            row.session_usd, row.month_usd, row.updated_at = session_usd, month_usd, now()
            db.add(row)
            db.commit()
        return self.usage(user)

    def alerts_seen(self, user):
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            for row in db.exec(select(ProviderAlert).where(ProviderAlert.user_id == user.id,
                                                           ProviderAlert.seen_at == None)).all():  # noqa: E711
                row.seen_at = now()
                db.add(row)
            db.commit()
        return self.usage(user)

    @staticmethod
    def unseen_alerts(db, user_id):
        return int(db.exec(select(func.count()).select_from(ProviderAlert).where(
            ProviderAlert.user_id == user_id, ProviderAlert.seen_at == None)).one())  # noqa: E711

    def usage(self, user):
        """FIP-16 : le suivi des coûts du membre qui paie, par partie et par séance (jetons, coût estimé) ; à lui seul."""
        from .campaigns import Campaign
        from .sessions import GameSession
        tokens = ('input_tokens', 'output_tokens', 'cache_read_tokens', 'cache_write_tokens')
        with Session(self.accounts.engine) as db:
            limits, start = self.limits_of(db, user.id), month_start(now())
            rows = db.exec(select(ProviderUse.campaign_id, ProviderUse.session_id, func.count(),
                                  func.sum(ProviderUse.amount_usd), func.min(ProviderUse.created_at),
                                  *(func.sum(getattr(ProviderUse, t)) for t in tokens))
                           .where(ProviderUse.user_id == user.id)
                           .group_by(ProviderUse.campaign_id, ProviderUse.session_id)).all()
            games = {}
            for campaign_id, session_id, calls, amount, first, *counts in rows:
                campaign, game = db.get(Campaign, campaign_id), db.get(GameSession, session_id)
                entry = games.setdefault(campaign_id, {
                    'campaign_id': campaign_id, 'name': self.name(campaign), 'spent_usd': 0.0, 'sessions': [],
                    **dict.fromkeys(tokens, 0)})
                spent = float(amount or 0.0)
                sitting = {'session_id': session_id, 'name': self.name(game), 'state': game.state if game else None,
                           'first_call_at': utc(first), 'calls': calls, 'spent_usd': spent,
                           'percent': 100 * spent / limits['session_usd'],
                           **{t: int(c or 0) for t, c in zip(tokens, counts)}}
                entry['sessions'].append(sitting)
                entry['spent_usd'] += spent
                for t in tokens:
                    entry[t] += sitting[t]
            for entry in games.values():
                entry['sessions'].sort(key=lambda g: g['first_call_at'], reverse=True)
            alerts = db.exec(select(ProviderAlert).where(ProviderAlert.user_id == user.id)
                             .order_by(ProviderAlert.created_at.desc())).all()
            month = self.spent(db, user.id, since=start)
            return {'currency': 'USD', 'limits': limits, 'defaults': DEFAULT_LIMITS,
                    'month': {'period': start.strftime('%Y-%m'), 'spent_usd': month,
                              'percent': 100 * month / limits['month_usd']},
                    'games': sorted(games.values(), key=lambda g: max(s['first_call_at'] for s in g['sessions']),
                                    reverse=True),
                    'alerts': [{'id': a.id, 'scope': a.scope, 'period': a.period, 'threshold': a.threshold,
                                'name': self.name(db.get(GameSession, a.period)) if a.scope == 'session' else None,
                                'spent_usd': a.spent_usd, 'cap_usd': a.cap_usd, 'created_at': utc(a.created_at),
                                'seen': a.seen_at is not None} for a in alerts],
                    'unseen': sum(1 for a in alerts if a.seen_at is None)}

    @staticmethod
    def name(row):
        names = row.names if row is not None else {}
        return names.get('fr') or names.get('en')

    def selection(self, caller, session_id):
        """Lot 3 : la façon, le modèle et la chaîne de fournisseurs d'une séance pour gm-agents, avec ce qui est
        utilisable maintenant (membre actif, clé ou abonnement présent, accord accepté) ; ni clé ni montant. Lot 4 : le
        nom de chaque membre, pour annoncer la relève à la table (« Le MJ IA continue avec la clé de Léa »)."""
        from .sessions import GameSession
        if caller != 'service/gm-agents':
            raise AccountError('forbidden', 403)
        with Session(self.accounts.engine) as db:
            game = db.get(GameSession, session_id)
            if game is None:
                raise AccountError('not_found', 404)
            config = db.get(CampaignAiConfig, game.campaign_id)
            out = {'session_id': game.id, 'campaign_id': game.campaign_id, 'configured': config is not None}
            if config is None:
                return out
            return {**out, 'state': game.state, 'mode': config.mode, 'model': config.model,
                    'chain': [{**item, 'username': getattr(db.get(User, item['user_id']), 'username', None),
                               'model_name': self.model_name(item['mode'], item['model']),
                               'usable': game.state in ('open', 'running')
                               and self.active_member(db, game.campaign_id, item['user_id'])
                               and self.has_provider(db, item['user_id'], item['mode'])
                               and self.consented(db, item['user_id'], game.id, config)}
                              for item in self.chain(config)]}

    def import_keys(self, items):
        """Migration de rpg-media (FIP-9) : clés OpenRouter déjà rechiffrées avec la clé maître du hub."""
        if self.cipher is None:
            raise AccountError('provider_keys_disabled', 503)
        report = {'imported': 0, 'kept': 0, 'unknown_user': 0}
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            for item in items:
                key = self.cipher.decrypt(item['ciphertext'].encode()).decode()  # refuse un texte d'une autre clé
                user = db.get(User, item['user_id'])
                if user is None:
                    report['unknown_user'] += 1
                    continue
                row = db.get(ProviderCredential, (user.id, 'openrouter'))
                if row is not None and row.ciphertext:
                    report['kept'] += 1  # une clé saisie dans le hub l'emporte, sans changer son usage pour les médias
                    continue
                row = row or ProviderCredential(user_id=user.id, kind='openrouter', created_at=now(), updated_at=now())
                row.ciphertext, row.last4 = item['ciphertext'], key[-4:]
                row.media, row.updated_at = bool(item.get('media', True)), now()
                db.add(row)
                report['imported'] += 1
            db.commit()
        return report
