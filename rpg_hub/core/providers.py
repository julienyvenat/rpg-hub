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
    """Accord d'un membre désigné : demandé, accepté (pour la partie ou toute la campagne), refusé ou retiré."""
    id: str = Field(default_factory=lambda: 'provider-consent/' + str(uuid4()), primary_key=True)
    user_id: str = Field(foreign_key='user.id', index=True)
    campaign_id: str = Field(foreign_key='campaign.id', index=True)
    session_id: str = Field(foreign_key='gamesession.id', index=True)
    scope: str = 'game'
    status: str = 'requested'
    requested_by: str = Field(foreign_key='user.id')
    requested_at: datetime
    responded_at: datetime | None = None


class GameAiConfig(SQLModel, table=True):
    """Configuration de la partie : façon de faire tourner le MJ IA, modèle, fournisseur principal, ordre de relève."""
    session_id: str = Field(foreign_key='gamesession.id', primary_key=True)
    campaign_id: str = Field(foreign_key='campaign.id', index=True)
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
                return 'no_credit' if isinstance(remaining, (int, float)) and remaining <= 0 else 'valid'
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
    @staticmethod
    def consented(db, user_id, session_id, campaign_id):
        rows = db.exec(select(ProviderConsent).where(ProviderConsent.user_id == user_id,
                                                     ProviderConsent.status == 'accepted',
                                                     ProviderConsent.campaign_id == campaign_id)).all()
        return any(row.session_id == session_id or row.scope == 'campaign' for row in rows)

    @staticmethod
    def has_provider(db, user_id, mode):
        row = db.get(ProviderCredential, (user_id, mode))
        return row is not None and (mode == 'claude_subscription' or bool(row.ciphertext))

    def configure(self, db, actor, game, campaign, *, mode, model, provider_id=None, fallback=()):
        """L'hôte choisit la façon, le modèle, le membre fournisseur (lui-même par défaut, FIP-11) et la relève."""
        if game.state != 'open':
            raise AccountError('ai_config_locked', 409)  # FIP-2 : en partie, seule la relève change le fournisseur
        provider_id = provider_id or actor['sub']
        chain = [{'user_id': provider_id, 'mode': mode, 'model': model}] + [dict(item) for item in fallback]
        if len(chain) > MAX_FALLBACK + 1:
            raise AccountError('invalid_ai_config', 422)
        seen = set()
        for item in chain:
            self.check_choice(item['mode'], item['model'])
            key = (item['user_id'], item['mode'])
            if key in seen:
                raise AccountError('invalid_ai_config', 422)
            seen.add(key)
            if item['user_id'] != actor['sub']:
                member = db.get(Membership, (campaign.id, item['user_id']))
                user = db.get(User, item['user_id'])
                if member is None or not member.active or user is None or not user.active:
                    raise AccountError('invalid_provider_member', 422)
        config = db.get(GameAiConfig, game.id) or GameAiConfig(session_id=game.id, campaign_id=campaign.id,
                                                               mode=mode, provider_id=provider_id, updated_at=now())
        config.mode, config.model, config.provider_id = mode, model, provider_id
        config.fallback, config.updated_at = chain[1:], now()
        db.add(config)
        # FIP-12 : une demande par membre désigné qui n'a pas déjà accepté (partie ou campagne) ni refusé cette partie.
        for user_id in dict.fromkeys(item['user_id'] for item in chain):
            if self.consented(db, user_id, game.id, campaign.id):
                continue
            row = db.exec(select(ProviderConsent).where(ProviderConsent.user_id == user_id,
                                                        ProviderConsent.session_id == game.id)).first()
            if row is None:
                db.add(ProviderConsent(user_id=user_id, campaign_id=campaign.id, session_id=game.id,
                                       requested_by=actor['sub'], requested_at=now()))
            elif row.status in ('refused', 'withdrawn'):
                # Une nouvelle désignation par l'hôte est une nouvelle demande ; le membre reste libre de refuser.
                row.status, row.scope, row.requested_at, row.responded_at = 'requested', 'game', now(), None
                db.add(row)
        return config

    @staticmethod
    def check_choice(mode, model):
        if mode not in KINDS:
            raise AccountError('invalid_ai_config', 422)
        if mode == 'claude_subscription':
            if model is not None:
                raise AccountError('invalid_ai_config', 422)
        elif model not in {item['id'] for item in MODELS[mode]}:
            raise AccountError('invalid_ai_config', 422)

    def status(self, db, user_id, game, campaign_id):
        if self.consented(db, user_id, game.id, campaign_id):
            return 'accepted'
        row = db.exec(select(ProviderConsent).where(ProviderConsent.user_id == user_id,
                                                    ProviderConsent.session_id == game.id)).first()
        return row.status if row else 'requested'

    def game_view(self, db, game):
        """Ce que voit l'hôte (FIP-1, FIP-23) : qui fournit, son accord, qui n'a pas répondu ; aucun montant."""
        config = db.get(GameAiConfig, game.id)
        if config is None:
            return None

        def entry(user_id, mode, model):
            user = db.get(User, user_id)
            return {'user_id': user_id, 'username': user.username if user else None, 'mode': mode, 'model': model,
                    'consent': self.status(db, user_id, game, config.campaign_id),
                    'ready': self.has_provider(db, user_id, mode)}
        provider = entry(config.provider_id, config.mode, config.model)
        fallback = [entry(item['user_id'], item['mode'], item.get('model')) for item in config.fallback]
        pending = list(dict.fromkeys(e['username'] for e in [provider] + fallback if e['consent'] == 'requested'))
        return {'mode': config.mode, 'model': config.model, 'provider': provider, 'fallback': fallback,
                'pending': pending, 'ready': provider['consent'] == 'accepted' and provider['ready']}

    def requests(self, user):
        from .sessions import GameSession
        with Session(self.accounts.engine) as db:
            rows = db.exec(select(ProviderConsent).where(ProviderConsent.user_id == user.id)
                           .order_by(ProviderConsent.requested_at.desc())).all()
            items = []
            for row in rows:
                game, host = db.get(GameSession, row.session_id), db.get(User, row.requested_by)
                config = db.get(GameAiConfig, row.session_id)
                modes = [] if config is None else [i['mode'] for i in
                                                   [{'user_id': config.provider_id, 'mode': config.mode}] + config.fallback
                                                   if i['user_id'] == user.id]
                items.append({'id': row.id, 'status': row.status, 'scope': row.scope, 'session_id': row.session_id,
                              'campaign_id': row.campaign_id, 'host': host.username if host else None,
                              'name': (game.names.get('fr') or game.names.get('en')) if game else None,
                              'modes': modes, 'missing': [m for m in modes if not self.has_provider(db, user.id, m)],
                              'requested_at': utc(row.requested_at),
                              'responded_at': utc(row.responded_at) if row.responded_at else None})
            return {'items': items, 'pending': sum(1 for item in items if item['status'] == 'requested')}

    def respond(self, user, ident, decision, scope='game'):
        """Accepter (partie ou campagne, FIP-13), refuser, ou retirer son accord à tout moment (FIP-14)."""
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
                config = db.get(GameAiConfig, row.session_id)
                modes = [] if config is None else [i['mode'] for i in
                                                   [{'user_id': config.provider_id, 'mode': config.mode}] + config.fallback
                                                   if i['user_id'] == user.id]
                if any(not self.has_provider(db, user.id, mode) for mode in modes):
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
                config = db.get(GameAiConfig, session_id) if session_id else None
                chain = [] if config is None else [{'user_id': config.provider_id, 'mode': config.mode}] + config.fallback
                if (caller != 'service/gm-agents' or game is None or game.state == 'closed'
                        or not any(i['user_id'] == user_id and i['mode'] == kind for i in chain)
                        or not self.consented(db, user_id, game.id, game.campaign_id)):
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
                    report['kept'] += 1  # une clé saisie dans le hub l'emporte
                    if item.get('media'):
                        row.media = True
                        db.add(row)
                    continue
                row = row or ProviderCredential(user_id=user.id, kind='openrouter', created_at=now(), updated_at=now())
                row.ciphertext, row.last4 = item['ciphertext'], key[-4:]
                row.media, row.updated_at = bool(item.get('media', True)), now()
                db.add(row)
                report['imported'] += 1
            db.commit()
        return report
