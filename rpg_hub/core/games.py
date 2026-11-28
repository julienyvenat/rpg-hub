"""« Lancer une partie » (P-1 à P-5) et « Rejoindre » (R-1 à R-5).

Une partie = une campagne + une session + un salon. Le hub crée tout lui-même (P-2) puis orchestre la table par son
point unique « prépare-toi » (OT-1) : à la création (salle, avant le démarrage), au démarrage et sur « Réessayer ».
Chaque étape est idempotente et peut donc être rejouée sans effet de bord. La télé affiche son code et l'hôte la
rattache depuis le salon (P-5) ; le hub ne fait que relayer, avec le jeton de l'hôte, l'appariement tenu par la table.
"""
from urllib.parse import urlencode
from datetime import datetime, timedelta
import secrets

from sqlalchemy import Column, JSON
from sqlmodel import Field, Session, SQLModel, select

from .accounts import AccountError, User, now, utc
from .campaigns import Campaign, Membership
from .sessions import GameSession, SessionParticipant

PRESENCE = timedelta(seconds=90)


class GameLobby(SQLModel, table=True):
    session_id: str = Field(foreign_key='gamesession.id', primary_key=True)
    campaign_id: str = Field(foreign_key='campaign.id', index=True)
    host_id: str = Field(foreign_key='user.id')
    scenario_ref: str | None = None
    scenario_name: str | None = None
    expected_players: int = 4
    # Lien d'invitation multi-usage (QR du salon). Conservé en clair : l'hôte doit pouvoir le réafficher ; il ne
    # donne qu'un siège de joueur dans CETTE partie et cesse de fonctionner quand la session est close.
    join_token: str = Field(unique=True, index=True)
    lang: str = 'fr'
    table: dict = Field(default_factory=dict, sa_column=Column(JSON, nullable=False))
    created_at: datetime


class LobbySeat(SQLModel, table=True):
    session_id: str = Field(foreign_key='gamesession.id', primary_key=True)
    user_id: str = Field(foreign_key='user.id', primary_key=True)
    private_audio: bool = False
    joined_at: datetime


def player_status(member, participant, current):
    """prêt : perso choisi et présent ; en cours : pas encore de perso ; absent : perso choisi mais plus vu."""
    if not member.character_ref:
        return 'joining'
    if participant is not None and participant.active and participant.character_ref == member.character_ref \
            and utc(participant.last_seen) > current - PRESENCE:
        return 'ready'
    return 'absent'


def compatible(sheets, actor, campaign, hide_continued=True):
    """« Existant compatible » : fiche du joueur, non archivée, même édition, univers libre ou celui de la campagne ;
    liée à une autre campagne ou détachée d'une autre, elle continuera dans celle-ci (suite, voir `seat`). Une fiche
    déjà continuée ici n'est plus proposée : sa suite l'est."""
    sheets = [c for c in sheets if isinstance(c, dict) and isinstance(c.get('id'), str)
              and c.get('owner_sub') == actor['sub'] and c.get('edition_id') == campaign.edition_id
              and c.get('universe_ref') in (None, campaign.universe_ref)
              and not c.get('archived_at') and not c.get('archived')]
    continued = {c.get('continued_from') for c in sheets if c.get('campaign_ref') == campaign.id} if hide_continued else set()
    return [c for c in sheets if 'characters:' + c['id'] not in continued]


class Games:
    def __init__(self, accounts, campaigns, sessions, platform, dependencies, origin=''):
        self.accounts, self.campaigns, self.sessions = accounts, campaigns, sessions
        self.platform, self.dependencies, self.origin = platform, dependencies, origin

    # ---- hôte ----
    def create(self, actor, *, universe_ref, edition_id, scenario, gm_type, names, expected_players, lang, request_id,
               universe_version='base'):
        if actor['token_use'] != 'user':
            raise AccountError('forbidden', 403)
        self.dependencies.universe(universe_ref, edition_id, actor, request_id)
        campaign = self.campaigns.create(actor, names, universe_ref, edition_id, gm_type, universe_version)
        game = self.sessions.plan(actor, campaign.id, names, now())
        game = self.sessions.update(actor, game.id, game.version, state='open')
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            db.add(GameLobby(session_id=game.id, campaign_id=campaign.id, host_id=actor['sub'],
                             scenario_ref=scenario['id'] if scenario else None,
                             scenario_name=scenario['name'] if scenario else None,
                             expected_players=expected_players, join_token=secrets.token_urlsafe(24), lang=lang,
                             created_at=now()))
            db.commit()
        # Salle et adresse de la télé dès le salon ; un échec ici est affiché, l'hôte réessaie.
        self.prepare(actor, game.id, request_id)
        return game.id

    def host(self, db, actor, session_id):
        game, campaign, role = self.sessions.member(db, actor, session_id, gm=True)
        lobby = db.get(GameLobby, session_id)
        if lobby is None:
            raise AccountError('not_found', 404)
        return game, campaign, lobby

    def prepare(self, actor, session_id, request_id):
        """Tout ce qui manque, dans l'ordre : services autorisés, univers rattaché, puis « prépare-toi » de la table."""
        with Session(self.accounts.engine) as db:
            game, campaign, lobby = self.host(db, actor, session_id)
        step = 'services'
        try:
            self.platform.grant_services(campaign.id)
            step = 'universe'
            # Une campagne d'avant les versions reçoit la sienne, copiée de la base, à sa prochaine préparation.
            self.platform.bind_universe(actor['sub'], campaign.universe_ref, campaign.id, request_id,
                                        campaign.universe_version or 'base')
            step = 'table'
            table = self.platform.prepare(actor['sub'], session_id, lobby.lang, request_id)
            result = {key: table.get(key) for key in ('status', 'table_ready', 'ai_gm', 'error_code', 'tv_url',
                                                       'roster')}
        except AccountError as error:
            result = {**(lobby.table or {}), 'status': 'failed', 'step': step,
                      'error_code': error.code if error.code != 'dependency_refused' else 'refused'}
            if step != 'table':
                result['table_ready'] = False
        self.save_table(session_id, result)
        return result

    def save_table(self, session_id, result):
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            lobby = db.get(GameLobby, session_id)
            lobby.table = result
            db.add(lobby)
            db.commit()

    def refresh(self, actor, session_id, request_id):
        """Le salon relit l'état de la table, qui peut avoir fini seule (OT-3) ; sans table joignable, garde le dernier."""
        with Session(self.accounts.engine) as db:
            _, _, lobby = self.host(db, actor, session_id)
            if not lobby.table or lobby.table.get('step') in ('services', 'universe'):
                return
        try:
            table = self.platform.preparation(actor['sub'], session_id, request_id)
        except AccountError:
            return
        self.save_table(session_id, {key: table.get(key) for key in ('status', 'table_ready', 'ai_gm', 'error_code',
                                                                      'tv_url', 'roster')})

    def start(self, actor, session_id, request_id):
        """« Démarrer la partie » : dès qu'un joueur est prêt (P-4), session en cours puis « prépare-toi » (OT-1)."""
        with Session(self.accounts.engine) as db:
            game, campaign, lobby = self.host(db, actor, session_id)
            if game.state == 'closed':
                raise AccountError('invalid_transition', 409)
            if not any(p['status'] == 'ready' for p in self.players(db, campaign, lobby)):
                raise AccountError('no_ready_player', 409)
        if game.state == 'open':
            self.sessions.update(actor, session_id, game.version, state='running')
        return self.prepare(actor, session_id, request_id)

    def players(self, db, campaign, lobby):
        current = now()
        seats = {s.user_id: s for s in db.exec(select(LobbySeat).where(LobbySeat.session_id == lobby.session_id))}
        members = db.exec(select(Membership, User).join(User, User.id == Membership.user_id).where(
            Membership.campaign_id == campaign.id, Membership.active == True, User.active == True,
            Membership.role == 'player')).all()
        values = []
        for member, user in members:
            participant = db.get(SessionParticipant, (lobby.session_id, member.user_id))
            seat = seats.get(member.user_id)
            values.append({'user_id': member.user_id, 'username': user.username,
                           'status': player_status(member, participant, current),
                           'character_ref': member.character_ref,
                           'private_audio': bool(seat and seat.private_audio),
                           'joined_at': utc(seat.joined_at) if seat else None})
        return sorted(values, key=lambda p: (p['joined_at'] or current, p['username']))

    def lobby(self, actor, session_id):
        with Session(self.accounts.engine) as db:
            game, campaign, lobby = self.host(db, actor, session_id)
            players = self.players(db, campaign, lobby)
            table = lobby.table or {}
            return {'session_id': game.id, 'campaign_id': campaign.id, 'name': game.names.get(lobby.lang) or
                    game.names.get('en') or game.names.get('fr'), 'state': game.state, 'version': game.version,
                    'gm_type': campaign.gm_type, 'universe_ref': campaign.universe_ref,
                    'scenario': {'id': lobby.scenario_ref, 'name': lobby.scenario_name} if lobby.scenario_ref else None,
                    'expected_players': lobby.expected_players, 'join_token': lobby.join_token,
                    'players': players, 'table': table,
                    'can_start': game.state in ('open', 'running') and any(p['status'] == 'ready' for p in players)}

    def hosted(self, actor):
        """Les parties pas encore finies que l'on anime encore (page `/tv/:code` du QR de la télé)."""
        with Session(self.accounts.engine) as db:
            rows = db.exec(select(GameLobby, GameSession).join(GameSession, GameSession.id == GameLobby.session_id)
                           .join(Membership, (Membership.campaign_id == GameLobby.campaign_id)
                                 & (Membership.user_id == GameLobby.host_id))
                           .where(GameLobby.host_id == actor['sub'], GameSession.state.in_(('open', 'running')),
                                  Membership.active == True, Membership.role == 'gm')
                           .order_by(GameLobby.created_at.desc())).all()
            return [{'session_id': game.id, 'name': game.names.get(lobby.lang) or game.names.get('en') or
                     game.names.get('fr'), 'state': game.state} for lobby, game in rows]

    # ---- télé (P-5) ----
    def tvs(self, actor, session_id, request_id):
        with Session(self.accounts.engine) as db:
            self.host(db, actor, session_id)
        try:
            return {'tvs': self.platform.tvs(actor['sub'], session_id, request_id), 'tvs_unavailable': False}
        except AccountError:
            return {'tvs': [], 'tvs_unavailable': True}

    def tv(self, actor, session_id, request_id, *, code=None, tv_id=None):
        """Rattacher (`code`) ou détacher (`tv_id`) une télé : l'hôte seulement, partie pas finie."""
        with Session(self.accounts.engine) as db:
            game, _, _ = self.host(db, actor, session_id)
            if game.state == 'closed':
                raise AccountError('invalid_transition', 409)
        if code is not None:
            self.platform.tv_pair(actor['sub'], session_id, code, request_id)
        else:
            self.platform.tv_detach(actor['sub'], session_id, tv_id, request_id)

    # ---- joueur ----
    def join(self, actor, token):
        """Le lien du salon fait du compte connecté un joueur de la partie (retardataires compris, P-4)."""
        if actor['token_use'] != 'user':
            raise AccountError('forbidden', 403)
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            lobby = db.exec(select(GameLobby).where(GameLobby.join_token == token)).first()
            game = db.get(GameSession, lobby.session_id) if lobby else None
            user = db.get(User, actor['sub'])
            if lobby is None or game is None or game.state not in ('open', 'running') or user is None or not user.active:
                raise AccountError('invitation_invalid', 403)
            host = db.get(Membership, (lobby.campaign_id, lobby.host_id))
            if host is None or not host.active or host.role != 'gm':
                raise AccountError('invitation_invalid', 403)
            member = db.get(Membership, (lobby.campaign_id, user.id))
            if member is None:
                member = Membership(campaign_id=lobby.campaign_id, user_id=user.id, role='player')
            # Un MJ qui suit le lien garde son autorité (même règle que les invitations de campagne).
            member.active = True
            db.add(member)
            if db.get(LobbySeat, (lobby.session_id, user.id)) is None:
                db.add(LobbySeat(session_id=lobby.session_id, user_id=user.id, joined_at=now()))
            db.commit()
            return lobby.session_id

    def seat_context(self, actor, session_id):
        with Session(self.accounts.engine) as db:
            game, campaign, role = self.sessions.member(db, actor, session_id)
            lobby = db.get(GameLobby, session_id)
            seat = db.get(LobbySeat, (session_id, actor['sub']))
            member = db.get(Membership, (campaign.id, actor['sub']))
            if lobby is None or seat is None:
                raise AccountError('not_found', 404)
            participant = db.get(SessionParticipant, (session_id, actor['sub']))
            return game, campaign, lobby, seat, member, player_status(member, participant, now())

    def pregens(self, campaign, lobby, mode, request_id):
        """R-5 : les prêts-à-jouer du scénario (lu avec le jeton de l'hôte), sinon la liste fixe."""
        from .pregens import fallback, from_scenario, usable
        values = {}
        if lobby.scenario_ref:
            try:
                values = usable(from_scenario(self.platform.scenario(lobby.host_id, campaign, lobby.scenario_ref,
                                                                     request_id, lobby.lang)), mode)
            except AccountError:
                values = {}
        return values or usable(fallback(), mode)

    def seat_url(self, game):
        return self.origin + '/games/' + game.id.removeprefix('session/') + '/seat'

    def create_links(self, game, campaign):
        """R-1/R-2 : créer un personnage chez rpg-characters puis revenir sur ce siège (`return_to`)."""
        query = urlencode({'campaign_ref': campaign.id, 'universe_ref': campaign.universe_ref,
                           'edition_id': campaign.edition_id, 'return_to': self.seat_url(game)})
        base = self.platform.origins['characters'] + '/characters/'
        return {'step_by_step_url': base + 'new?' + query, 'describe_url': base + 'describe?' + query}

    def player_view(self, actor, session_id, request_id):
        from .pregens import catalogue
        game, campaign, lobby, seat, member, status = self.seat_context(actor, session_id)
        try:
            characters = [{'ref': 'characters:' + c['id'], 'name': c.get('name'),
                           'in_campaign': c.get('campaign_ref') == campaign.id,
                           'continuation': c.get('campaign_ref') not in (None, campaign.id)}
                          for c in compatible(self.platform.characters(actor['sub'], request_id), actor, campaign)]
            unavailable = False
        except AccountError:
            characters, unavailable = [], True
        try:
            mode = self.platform.sheet_mode(campaign, request_id)
        except AccountError:
            mode = 'rules'
        return {'session_id': game.id, 'name': game.names.get(lobby.lang) or game.names.get('en') or game.names.get('fr'),
                'state': game.state, 'gm_type': campaign.gm_type, 'universe_ref': campaign.universe_ref,
                'scenario': {'id': lobby.scenario_ref, 'name': lobby.scenario_name} if lobby.scenario_ref else None,
                'status': status, 'character_ref': member.character_ref, 'private_audio': seat.private_audio,
                'characters': characters, 'characters_unavailable': unavailable, 'sheet_mode': mode,
                'pregens': catalogue(self.pregens(campaign, lobby, mode, request_id)),
                'create': self.create_links(game, campaign)}

    def seat(self, actor, session_id, *, character_ref=None, pregen=None, private_audio=False, request_id):
        """R-1 : un seul envoi — perso (existant compatible ou prêt-à-jouer) et audio privé (COM-5).

        Fiche libre : rattachée à la campagne. Fiche d'une autre campagne (ou détachée d'une autre, rattachement refusé) :
        rpg-characters en crée la suite ici et c'est la suite qui prend le siège. Pas de portrait pour une suite : le
        portrait d'origine reste à la fiche source (rpg-media le lie à sa campagne), le joueur en génère un au besoin.
        """
        game, campaign, lobby, seat, member, _ = self.seat_context(actor, session_id)
        if member.role != 'player':
            raise AccountError('forbidden', 403)
        prompt = None
        if pregen is not None:
            mode = self.platform.sheet_mode(campaign, request_id)
            pregens = self.pregens(campaign, lobby, mode, request_id)
            if pregen not in pregens:
                raise AccountError('invalid_character', 422)
            character_ref = self.platform.create_pregen(actor['sub'], campaign, pregens[pregen], request_id, mode)
            prompt = pregens[pregen].get('portrait_prompt')
        elif character_ref is None:
            raise AccountError('invalid_character', 422)
        elif member.character_ref != character_ref:
            sheet = self.platform.character(actor['sub'], character_ref, request_id)
            if not compatible([sheet], actor, campaign, hide_continued=False):
                raise AccountError('invalid_character', 422)
            if sheet.get('campaign_ref') is None:
                try:
                    self.platform.attach(actor['sub'], sheet, campaign.id, request_id)
                except AccountError as error:
                    # Détachée d'une autre campagne : rpg-characters refuse de la rattacher, on en ouvre la suite.
                    if error.code != 'dependency_refused':
                        raise
                    character_ref = self.platform.continuation(actor['sub'], sheet, campaign.id, request_id)
            elif sheet['campaign_ref'] != campaign.id:
                character_ref = self.platform.continuation(actor['sub'], sheet, campaign.id, request_id)
        self.dependencies.character(character_ref, campaign, actor, request_id)
        self.campaigns.assign(actor, campaign.id, character_ref)
        self.sessions.presence(actor, session_id, character_ref)
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            row = db.get(LobbySeat, (session_id, actor['sub']))
            row.private_audio = private_audio
            db.add(row)
            db.commit()
        view = self.player_view(actor, session_id, request_id)
        # R-5 : un prêt-à-jouer avec consigne de portrait passe par l'étape portrait de rpg-characters (R-3), consigne
        # préremplie ; le joueur lance la génération, l'image est associée à sa fiche, puis il revient sur ce siège.
        view['portrait_step_url'] = (self.platform.origins['characters'] + '/characters/'
                                     + character_ref.split('/')[-1] + '/portrait-step?' + urlencode(
                                         {'lang': 'fr', 'prompt': prompt, 'return_to': self.seat_url(game)})
                                     if prompt else None)
        return view
