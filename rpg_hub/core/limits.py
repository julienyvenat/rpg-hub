"""« Mes limites » (CDC garde-fous de table, GF-1 à GF-4) : lignes et voiles de chaque joueur, privés.

Une ligne : le thème n'est jamais présent dans l'histoire ; un voile : il peut exister, mais rien n'est décrit.
Chaque joueur garde des limites par défaut dans son profil, reprises dans chaque campagne tant qu'il n'en fixe pas
d'autres pour elle. Seul le joueur relit ses limites, l'hôte compris ne les voit jamais ; le MJ IA (service gm-agents
alloué MJ à la campagne) reçoit celles de la table regroupées, sans nom ni compte, dans un ordre qui ne dit rien de
leur auteur. Les journaux ne portent ni thème, ni texte, ni joueur.

Liste de thèmes partagée avec rpg-codex (thèmes sensibles d'un scénario, GF-5) : les identifiants doivent rester
identiques dans les deux dépôts (`rpg_codex/domain/schemas.py`, `SENSITIVE_THEMES`)."""
from datetime import datetime

from sqlalchemy import Column, JSON
from sqlmodel import Field, Session, SQLModel, select

from .accounts import AccountError, User, now
from .campaigns import Membership

THEMES = {
    'sexual-content': {'en': 'Sexual content', 'fr': 'Contenu sexuel'},
    'sexual-violence': {'en': 'Sexual violence', 'fr': 'Violences sexuelles'},
    'torture': {'en': 'Torture', 'fr': 'Torture'},
    'gore': {'en': 'Gore and mutilation', 'fr': 'Gore et mutilations'},
    'harm-to-children': {'en': 'Harm to children', 'fr': 'Violence envers des enfants'},
    'animal-cruelty': {'en': 'Animal cruelty', 'fr': 'Cruauté envers les animaux'},
    'self-harm': {'en': 'Suicide and self-harm', 'fr': 'Suicide et automutilation'},
    'domestic-abuse': {'en': 'Domestic abuse', 'fr': 'Violences conjugales et familiales'},
    'slavery': {'en': 'Slavery', 'fr': 'Esclavage'},
    'discrimination': {'en': 'Racism and discrimination', 'fr': 'Racisme et discriminations'},
    'addiction': {'en': 'Drugs and addiction', 'fr': 'Drogues et addictions'},
    'body-horror': {'en': 'Body horror', 'fr': 'Horreur corporelle'},
    'spiders-insects': {'en': 'Spiders and insects', 'fr': 'Araignées et insectes'},
    'confinement': {'en': 'Confinement and suffocation', 'fr': 'Enfermement et étouffement'},
}
TYPES = ('line', 'veil')
PROFILE = 'profile'
AI_SERVICE = 'service/gm-agents'
# Services qui tirent les tables aléatoires (tables aléatoires, lot 5, TA-9) : identifiants des thèmes de ligne seuls.
LINE_SERVICES = (AI_SERVICE, 'service/table')
MAX_ITEMS = 50
MAX_TEXT = 200


class PlayerLimits(SQLModel, table=True):
    """Limites d'un joueur pour une portée : `profile` (défaut du profil) ou l'identifiant d'une campagne."""
    user_id: str = Field(foreign_key='user.id', primary_key=True)
    scope: str = Field(primary_key=True)
    items: list = Field(default_factory=list, sa_column=Column(JSON, nullable=False))
    updated_at: datetime


def themes(lang):
    return [{'id': ident, 'label': names[lang]} for ident, names in THEMES.items()]


def validate(items):
    """Chaque limite : un type (ligne ou voile) et soit un thème de la liste, soit un texte libre court."""
    if not isinstance(items, list) or len(items) > MAX_ITEMS:
        raise AccountError('invalid_limits', 422)
    out, seen = [], set()
    for item in items:
        if not isinstance(item, dict) or set(item) - {'type', 'theme', 'text'} or item.get('type') not in TYPES:
            raise AccountError('invalid_limits', 422)
        theme, text = item.get('theme'), item.get('text')
        if (theme is None) == (text is None):
            raise AccountError('invalid_limits', 422)
        if theme is not None and theme not in THEMES:
            raise AccountError('invalid_limits', 422)
        if text is not None:
            if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
                raise AccountError('invalid_limits', 422)
            text = ' '.join(text.split())
        key = ('theme', theme) if theme is not None else ('text', text.casefold())
        if key in seen:
            raise AccountError('invalid_limits', 422)
        seen.add(key)
        out.append({'type': item['type'], 'theme': theme, 'text': text})
    return out


class Limits:
    def __init__(self, accounts, campaigns):
        self.accounts, self.campaigns = accounts, campaigns

    def _user(self, db, actor, campaign_id):
        """Le joueur lui-même, jamais un service ; pour une campagne, membre actif (sinon 404 comme une inconnue)."""
        if actor['token_use'] != 'user':
            raise AccountError('forbidden', 403)
        user = db.get(User, actor['sub'])
        if user is None or not user.active:
            raise AccountError('unauthorized', 401)
        if campaign_id is not None:
            self.campaigns.member(db, actor, campaign_id)
        return campaign_id or PROFILE

    def mine(self, actor, campaign_id=None):
        with Session(self.accounts.engine) as db:
            scope = self._user(db, actor, campaign_id)
            row = db.get(PlayerLimits, (actor['sub'], scope))
            source = scope
            if row is None and scope != PROFILE:
                row, source = db.get(PlayerLimits, (actor['sub'], PROFILE)), PROFILE
            return {'scope': 'campaign' if campaign_id else PROFILE, 'source': 'campaign' if source != PROFILE else PROFILE,
                    'items': list(row.items) if row else []}

    def save(self, actor, items, campaign_id=None):
        items = validate(items)
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            scope = self._user(db, actor, campaign_id)
            row = db.get(PlayerLimits, (actor['sub'], scope)) or PlayerLimits(user_id=actor['sub'], scope=scope,
                                                                              updated_at=now())
            row.items, row.updated_at = items, now()
            db.add(row)
            db.commit()
        return self.mine(actor, campaign_id)

    def reset(self, actor, campaign_id):
        """Une campagne revient aux limites par défaut du profil."""
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            scope = self._user(db, actor, campaign_id)
            row = db.get(PlayerLimits, (actor['sub'], scope))
            if row is not None:
                db.delete(row)
                db.commit()
        return self.mine(actor, campaign_id)

    def lines(self, actor, campaign_id):
        """Thèmes sur la ligne d'au moins un membre actif, pour écarter les lignes d'une table aléatoire avant le tirage
        (tables aléatoires, TA-9). Identifiants seuls, dans l'ordre du catalogue : ni voile, ni texte libre, ni joueur."""
        if actor['token_use'] != 'service' or actor['sub'] not in LINE_SERVICES:
            raise AccountError('forbidden', 403)
        with Session(self.accounts.engine) as db:
            self.campaigns.member(db, actor, campaign_id, gm=True)
            items = self._members_items(db, campaign_id)
        themes = {i['theme'] for i in items if i['type'] == 'line' and i['theme']}
        return {'lines': [t for t in THEMES if t in themes]}

    def _members_items(self, db, campaign_id):
        members = db.exec(select(Membership.user_id).join(User, User.id == Membership.user_id).where(
            Membership.campaign_id == campaign_id, Membership.active == True, User.active == True)).all()
        items = []
        for user_id in members:
            row = db.get(PlayerLimits, (user_id, campaign_id)) or db.get(PlayerLimits, (user_id, PROFILE))
            items.extend(row.items if row else [])
        return items

    def table(self, actor, campaign_id, lang='en'):
        """Limites de la table pour le MJ IA : thèmes et textes de tous les membres actifs, sans nom ni compte.

        Une ligne l'emporte sur un voile du même thème ; les doublons sont fusionnés ; thèmes dans l'ordre de la
        liste et textes triés, pour que rien ne trahisse l'ordre des joueurs."""
        if actor['token_use'] != 'service' or actor['sub'] != AI_SERVICE:
            raise AccountError('forbidden', 403)
        with Session(self.accounts.engine) as db:
            self.campaigns.member(db, actor, campaign_id, gm=True)
            items = self._members_items(db, campaign_id)
        lines = {i['theme'] for i in items if i['type'] == 'line' and i['theme']}
        veils = {i['theme'] for i in items if i['type'] == 'veil' and i['theme']} - lines
        free = {kind: sorted({i['text'] for i in items if i['type'] == kind and i['text']}) for kind in TYPES}
        return {'lines': [{'id': t, 'label': THEMES[t][lang]} for t in THEMES if t in lines],
                'veils': [{'id': t, 'label': THEMES[t][lang]} for t in THEMES if t in veils],
                'free_lines': free['line'], 'free_veils': free['veil']}
