"""Assistant « Préparer ta première partie » (parcours jusqu'à la première séance, lot 3, PRS-1 à PRS-5).

Le hub garde la progression de l'hôte (étape, choix, partie créée) : on quitte l'assistant et on le reprend depuis un
autre navigateur. La partie elle-même est créée par `Games.create` (lot « Lancer une partie ») : l'assistant ne refait
rien, il collecte les choix puis appelle le même code, et lit l'avancement des invités dans le salon.
"""
from datetime import datetime

from sqlalchemy import Column, JSON
from sqlmodel import Field, Session, SQLModel

from .accounts import AccountError, now

STEPS = ('account', 'universe', 'gm', 'invites')


class HostOnboarding(SQLModel, table=True):
    user_id: str = Field(foreign_key='user.id', primary_key=True)
    status: str = 'active'  # active | dismissed | done
    step: str = 'universe'
    universe_source: str | None = None  # demo | existing
    universe_ref: str | None = None
    edition_id: str | None = None
    scenario: dict | None = Field(default=None, sa_column=Column(JSON, nullable=True))
    gm_type: str | None = None
    ai: dict | None = Field(default=None, sa_column=Column(JSON, nullable=True))
    expected_players: int = 4
    session_id: str | None = Field(default=None, foreign_key='gamesession.id')
    created_at: datetime
    updated_at: datetime


def game_progress(players, expected, ai, can_launch):
    """Barre de progression (PRS-5) : comptes créés, personnages prêts, fournisseur accepté.

    Un compte est créé quand l'invité a suivi le lien ; un personnage est prêt quand il l'a choisi ou créé."""
    accounts, characters = len(players), sum(1 for p in players if p['character_ref'])
    provider = {'required': ai is not None, 'accepted': ai is None or bool(ai['ready'])}
    return {'accounts': {'done': accounts, 'expected': expected}, 'characters': {'done': characters, 'expected': expected},
            'present': sum(1 for p in players if p['status'] == 'ready'), 'provider': provider,
            'all_ready': accounts >= expected and characters >= expected and provider['accepted'],
            'can_launch': can_launch}


class Onboarding:
    def __init__(self, accounts, games, platform, settings):
        self.accounts, self.games, self.platform, self.settings = accounts, games, platform, settings

    def row(self, db, actor):
        if actor['token_use'] != 'user':
            raise AccountError('forbidden', 403)
        return db.get(HostOnboarding, actor['sub'])

    def start(self, user_id):
        """Ouvre l'assistant d'un compte (inscription, ou « Préparer ma première partie ») ; reprend s'il existe."""
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            row = db.get(HostOnboarding, user_id)
            if row is None:
                current = now()
                row = HostOnboarding(user_id=user_id, created_at=current, updated_at=current)
            elif row.status == 'done':
                # Une nouvelle première partie : on repart de zéro, sans toucher à la partie précédente.
                for key in ('universe_source', 'universe_ref', 'edition_id', 'scenario', 'gm_type', 'ai', 'session_id'):
                    setattr(row, key, None)
                row.step, row.expected_players = 'universe', 4
            row.status, row.updated_at = 'active', now()
            db.add(row)
            db.commit()

    def demo(self, actor, request_id):
        """PRS-2 : la démo n'est proposée que si son univers et son scénario existent dans le codex."""
        universe_ref, scenario_ref = self.settings.demo_universe_ref, self.settings.demo_scenario_ref
        if not universe_ref or not scenario_ref:
            return None
        try:
            universe = next((u for u in self.platform.universes(actor['sub'], request_id) if u['id'] == universe_ref), None)
            scenario = next((s for s in self.platform.scenarios(actor['sub'], universe_ref, request_id)
                             if s['id'] == scenario_ref), None) if universe else None
        except AccountError:
            return None
        if scenario is None:
            return None
        return {'universe_ref': universe_ref, 'edition_id': universe.get('edition_id'),
                'scenario': {'id': scenario_ref, 'name': scenario.get('name') or scenario_ref}}

    def view(self, actor, request_id):
        with Session(self.accounts.engine) as db:
            row = self.row(db, actor)
            if row is None:
                return {'status': 'none', 'step': 'universe', 'universe_source': None, 'universe_ref': None,
                        'edition_id': None, 'scenario': None, 'gm_type': None, 'ai': None, 'expected_players': 4,
                        'session_id': None, 'demo': self.demo(actor, request_id), 'game': None}
            values = {key: getattr(row, key) for key in ('status', 'step', 'universe_source', 'universe_ref',
                      'edition_id', 'scenario', 'gm_type', 'ai', 'expected_players', 'session_id')}
        game = self.games.lobby(actor, values['session_id']) if values['session_id'] else None
        return {**values, 'demo': self.demo(actor, request_id), 'game': game}

    def save(self, actor, request_id, changes):
        """Enregistre l'étape et les choix ; une fois la partie créée, seule l'étape affichée peut changer."""
        choices = {key: value for key, value in changes.items() if key != 'step'}
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            row = self.row(db, actor)
            if row is None:
                raise AccountError('not_found', 404)
            if choices and row.session_id:
                raise AccountError('game_created', 409)
            source = choices.get('universe_source')
            if source == 'demo':
                demo = self.demo(actor, request_id)
                if demo is None:
                    raise AccountError('demo_unavailable', 409)
                choices.update(universe_ref=demo['universe_ref'], edition_id=demo['edition_id'],
                               scenario=demo['scenario'])
            elif source == 'existing' and 'universe_ref' not in choices:
                raise AccountError('invalid_reference', 422)
            step = changes.get('step')
            if step == 'invites' and not row.session_id:
                raise AccountError('game_missing', 409)
            for key, value in choices.items():
                setattr(row, key, value)
            if choices.get('gm_type') == 'human':
                row.ai = None
            if step:
                row.step = step
            row.status, row.updated_at = 'active', now()
            db.add(row)
            db.commit()
        return self.view(actor, request_id)

    def create_game(self, actor, request_id, lang):
        """Fin de l'étape « MJ » : la partie est créée une seule fois avec les choix enregistrés (lien d'invitation)."""
        with Session(self.accounts.engine) as db:
            row = self.row(db, actor)
            if row is None:
                raise AccountError('not_found', 404)
            if row.session_id is None:
                if not row.universe_ref or not row.edition_id or row.gm_type is None:
                    raise AccountError('choices_missing', 409)
                choices = dict(universe_ref=row.universe_ref, edition_id=row.edition_id, scenario=row.scenario,
                               gm_type=row.gm_type, expected_players=row.expected_players, ai=row.ai)
            else:
                choices = None
        if choices is not None:
            scenario = choices['scenario']
            name = scenario['name'] if scenario else 'Nouvelle partie'
            session_id = self.games.create(actor, names={lang: name}, lang=lang, request_id=request_id,
                                           settings={'return_delay_minutes': 15, 'assistance_all': True}, **choices)
            with Session(self.accounts.engine) as db:
                self.accounts.transaction(db)
                row = self.row(db, actor)
                row.session_id, row.step, row.updated_at = session_id, 'invites', now()
                db.add(row)
                db.commit()
        return self.view(actor, request_id)

    def launch(self, actor, request_id, anyway):
        """« Lancer la partie » : tout est prêt, ou « quand même » avec les présents (PRS-5)."""
        view = self.view(actor, request_id)
        if view['game'] is None:
            raise AccountError('game_missing', 409)
        if not view['game']['progress']['all_ready'] and not anyway:
            raise AccountError('not_ready', 409)
        self.games.start(actor, view['session_id'], request_id)
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            row = self.row(db, actor)
            row.status, row.updated_at = 'done', now()
            db.add(row)
            db.commit()
        return self.view(actor, request_id)

    def dismiss(self, actor):
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            row = self.row(db, actor)
            if row is None:
                raise AccountError('not_found', 404)
            row.status, row.updated_at = 'dismissed', now()
            db.add(row)
            db.commit()
