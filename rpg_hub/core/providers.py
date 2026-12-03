"""Fournisseurs d'IA en production, lots 0 et 1 (FIP-1 à FIP-14).

Chaque membre enregistre une fois ses clés (Claude API, OpenRouter) ou déclare prêter son abonnement Claude. Une clé est
chiffrée (Fernet) avec la clé maître hors base (HUB_PROVIDER_KEY_FILE) et n'est jamais renvoyée en clair : le navigateur
n'en voit que les 4 derniers caractères, et seuls rpg-gm-agents et rpg-media, qui partagent la clé maître, reçoivent le
texte chiffré pour le déchiffrer au moment de l'appel (FIP-7). L'hôte désigne le membre fournisseur d'une partie et son
ordre de relève ; une clé ou un abonnement ne sert qu'après l'accord de son propriétaire, pour la partie ou la campagne.
"""
from datetime import datetime
import logging
from uuid import uuid4

import httpx
from sqlalchemy import Column, JSON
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
                    'pending': sum(1 for item in items if item['status'] == 'requested' and not item['closed'])}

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
    def credential(self, caller, user_id, kind, purpose, session_id=None):
        """Le texte chiffré d'une clé, pour le seul service qui en a l'usage et le droit ; jamais la clé en clair."""
        from .sessions import GameSession
        if kind not in KEY_KINDS:
            raise AccountError('not_found', 404)
        with Session(self.accounts.engine) as db:
            owner = db.get(User, user_id)
            row = db.get(ProviderCredential, (user_id, kind))
            if owner is None or not owner.active or row is None or not row.ciphertext:
                raise AccountError('not_found', 404)
            if purpose == 'media':
                if caller != 'service/media' or kind != 'openrouter' or not row.media:
                    raise AccountError('forbidden', 403)
            else:
                game = db.get(GameSession, session_id) if session_id else None
                config = db.get(CampaignAiConfig, game.campaign_id) if game else None
                if (caller != 'service/gm-agents' or config is None or game.state not in ('open', 'running')
                        or not any(i['user_id'] == user_id and i['mode'] == kind for i in self.chain(config))
                        or not self.active_member(db, game.campaign_id, user_id)
                        or not self.consented(db, user_id, game.id, config)):
                    raise AccountError('forbidden', 403)  # FIP-12 : jamais sans accord accepté
            return {'user_id': user_id, 'kind': kind, 'ciphertext': row.ciphertext, 'last4': row.last4}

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
