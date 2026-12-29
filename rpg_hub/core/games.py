"""« Lancer une partie » (P-1 à P-5) et « Rejoindre » (R-1 à R-5).

Une partie = une campagne + une session + un salon. Le hub crée tout lui-même (P-2) puis orchestre la table par son
point unique « prépare-toi » (OT-1) : à la création (salle, avant le démarrage), au démarrage et sur « Réessayer ».
Chaque étape est idempotente et peut donc être rejouée sans effet de bord. La télé affiche son code et l'hôte la
rattache depuis le salon (P-5) ; le hub ne fait que relayer, avec le jeton de l'hôte, l'appariement tenu par la table.
"""
from datetime import datetime, timedelta
import hashlib
import re
import secrets
from urllib.parse import urlencode

from sqlalchemy import Column, JSON
from sqlmodel import Field, Session, SQLModel, select

from .accounts import AccountError, User, now, utc
from .campaigns import Campaign, Membership, service_allocated
from .limits import THEMES
from .observers import leave_for_seat
from .observability import bind
from .onboarding import game_progress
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
    # Réglages choisis au lancement (H-7) : délai de retour au scénario (PS-17), aide du joueur pour tous (CM-24).
    # Transmis à la table par « prépare-toi » ; la table les applique une fois, puis l'hôte les modifie dans sa console.
    settings: dict | None = Field(default=None, sa_column=Column(JSON, nullable=True))
    # Garde-fous (GF-6) : dernier verdict du contrôle des limites et empreinte du groupe contrôlé (voir run_limits_check).
    limits_check: dict | None = Field(default=None, sa_column=Column(JSON, nullable=True))
    created_at: datetime
    # Remplaçant de l'hôte (messages d'erreur guidés, ME-15) : un joueur de la partie, désigné à l'avance par l'hôte.
    # Sans lui, la table donne les boutons de l'hôte au premier joueur arrivé.
    substitute_id: str | None = None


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


def creation_urls(characters, campaign, session_id):
    """rpg-characters préremplit la campagne (univers et édition : fiche texte seul hors règles, R-4), passe par l'étape
    portrait (R-3) et revient sur /games/<uuid>/seat?character=<ref> après la création (PRS-10)."""
    back = urlencode({'campaign_ref': campaign.id, 'universe_ref': campaign.universe_ref, 'edition_id': campaign.edition_id,
                      'return_to': seat_path(session_id)})
    return {'create_url': characters + '/characters/new?' + back, 'describe_url': characters + '/characters/describe?' + back}


def seat_path(session_id):
    return '/games/' + session_id.split('/')[-1] + '/seat'


class Games:
    def __init__(self, accounts, campaigns, sessions, platform, dependencies, providers=None):
        self.accounts, self.campaigns, self.sessions = accounts, campaigns, sessions
        self.platform, self.dependencies, self.providers = platform, dependencies, providers

    # ---- hôte ----
    def create(self, actor, *, universe_ref, edition_id, scenario, gm_type, names, expected_players, lang, request_id,
               universe_version='base', settings=None, ai=None, progression=None):
        if actor['token_use'] != 'user':
            raise AccountError('forbidden', 403)
        self.dependencies.universe(universe_ref, edition_id, actor, request_id)
        campaign = self.campaigns.create(actor, names, universe_ref, edition_id, gm_type, universe_version, progression)
        game = self.sessions.plan(actor, campaign.id, names, now())
        game = self.sessions.update(actor, game.id, game.version, state='open')
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            db.add(GameLobby(session_id=game.id, campaign_id=campaign.id, host_id=actor['sub'],
                             scenario_ref=scenario['id'] if scenario else None,
                             scenario_name=scenario['name'] if scenario else None,
                             expected_players=expected_players, join_token=secrets.token_urlsafe(24), lang=lang,
                             settings=settings, created_at=now()))
            db.flush()
            if gm_type == 'ai' and ai is not None:
                # FIP-1, FIP-11 : façon et modèle choisis par l'hôte, fournisseur par défaut l'hôte lui-même ; son accord
                # est demandé comme pour tout membre désigné (FIP-12).
                self.providers.configure(db, actor, db.get(Campaign, campaign.id), mode=ai['mode'], model=ai.get('model'))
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
        # ART-10 : « Réessayer » d'une partie déjà en cours crée une table qui n'existait pas encore ; elle ne doit pas
        # en faire une deuxième partie active du même MJ humain. Préparer une partie pas encore lancée reste libre.
        if game.state == 'running':
            self.single_active(actor, session_id, request_id)
        step = 'services'
        try:
            self.platform.grant_services(campaign.id)
            step = 'universe'
            # Une campagne d'avant les versions reçoit la sienne, copiée de la base, à sa prochaine préparation.
            self.platform.bind_universe(actor['sub'], campaign.universe_ref, campaign.id, request_id,
                                        campaign.universe_version or 'base')
            step = 'table'
            table = self.platform.prepare(actor['sub'], session_id, lobby.lang, request_id, settings=lobby.settings)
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
        # Sans accord du fournisseur principal, la séance refuse de passer en cours (Providers.guard_start).
        if game.state == 'open':
            self.sessions.update(actor, session_id, game.version, state='running', request_id=request_id)
        return self.prepare(actor, session_id, request_id)

    def limits_check(self, actor, session_id):
        """Garde-fous GF-6 : dernier verdict du contrôle des limites pour l'hôte (`waiting` tant qu'il n'a pas été fait),
        et `stale` quand le groupe a changé depuis. Ne relance jamais le contrôle."""
        if actor['token_use'] != 'user':
            raise AccountError('forbidden', 403)
        with Session(self.accounts.engine) as db:
            _, campaign, lobby = self.host(db, actor, session_id)
            group = self.limits_group(db, campaign)
        if not lobby.scenario_ref:
            return {'status': 'no_scenario', 'warnings': [], 'complete': True}
        return self.limits_view(lobby.limits_check, group)

    def run_limits_check(self, actor, session_id, request_id):
        """L'hôte apprend quels thèmes du scénario heurtent la ligne d'un joueur, sans savoir de qui (GF-6). Le contrôle,
        fait par gm-agents, porte sur tout le groupe ; il n'est refait que si le groupe n'a pas changé (après une
        adaptation du scénario) : refait après une arrivée ou un départ, il désignerait ce joueur. Un contrôle en panne
        (rien de vérifié) peut toujours être refait. En panne, le salon le dit et la partie continue."""
        if actor['token_use'] != 'user':
            raise AccountError('forbidden', 403)
        with Session(self.accounts.engine) as db:
            _, campaign, lobby = self.host(db, actor, session_id)
            group = self.limits_group(db, campaign)
            if not self.players(db, campaign, lobby):
                raise AccountError('no_player', 409)
        if not lobby.scenario_ref:
            return {'status': 'no_scenario', 'warnings': [], 'complete': True}
        previous = lobby.limits_check
        if previous and previous['status'] == 'checked' and previous['group'] != group:
            return self.limits_view(previous, group)
        try:
            data = self.dependencies.launch_check(campaign.id, lobby.scenario_ref, lobby.lang, actor, request_id)
            warnings = [w['theme'] for w in data['warnings'] if isinstance(w, dict)]
            status, free_text = data['status'], data.get('free_text')
        except Exception:
            status, warnings, free_text = 'unavailable', [], None
        lang = lobby.lang if lobby.lang in ('en', 'fr') else 'en'
        result = {'status': status if status in ('checked', 'unavailable') else 'unavailable',
                  'warnings': [{'theme': t, 'label': THEMES[t][lang]} for t in THEMES if t in warnings],
                  # Le contrôle a pu tout vérifier (faux aussi quand le petit modèle de gm-agents est en panne).
                  'complete': status == 'checked' and free_text in ('none', 'checked'), 'group': group}
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            stored = db.get(GameLobby, session_id)
            stored.limits_check = result
            db.add(stored)
            db.commit()
        return self.limits_view(result, group)

    @staticmethod
    def limits_group(db, campaign):
        """Empreinte des membres actifs dont les limites sont comparées (mêmes membres que Limits.table)."""
        members = db.exec(select(Membership.user_id).join(User, User.id == Membership.user_id).where(
            Membership.campaign_id == campaign.id, Membership.active == True, User.active == True)).all()
        return hashlib.sha256('\n'.join(sorted(members)).encode()).hexdigest()

    @staticmethod
    def limits_view(stored, group):
        if not stored:
            return {'status': 'waiting', 'warnings': [], 'complete': False}
        return {key: stored[key] for key in ('status', 'warnings', 'complete')} | {'stale': stored['group'] != group}

    def configure_ai(self, actor, session_id, **choice):
        """FIP-2 : l'hôte change la façon, le modèle, le fournisseur ou la relève entre deux séances, depuis le salon ;
        la configuration vaut pour toutes les séances de la campagne."""
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            _, campaign, _ = self.host(db, actor, session_id)
            if campaign.gm_type != 'ai':
                raise AccountError('invalid_ai_config', 422)
            self.providers.configure(db, actor, campaign, **choice)
            db.commit()

    def set_substitute(self, actor, session_id, user_id):
        """ME-15 : l'hôte désigne (ou retire) son remplaçant, un joueur actif de la partie autre que lui."""
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            _, campaign, lobby = self.host(db, actor, session_id)
            if user_id is not None:
                member, user = db.get(Membership, (campaign.id, user_id)), db.get(User, user_id)
                if user_id == lobby.host_id or member is None or not member.active or member.role != 'player' \
                        or user is None or not user.active:
                    raise AccountError('invalid_substitute', 422)
            lobby.substitute_id = user_id
            db.add(lobby)
            db.commit()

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
            # Sans configuration (parties d'avant les fournisseurs, préprod), le fournisseur reste celui de gm-agents.
            ai = self.providers.game_view(db, game, campaign) if self.providers is not None and campaign.gm_type == 'ai' else None
            can_start = game.state in ('open', 'running') and any(p['status'] == 'ready' for p in players) \
                and (game.state == 'running' or ai is None or ai['ready'])
            return {'session_id': game.id, 'campaign_id': campaign.id, 'name': game.names.get(lobby.lang) or
                    game.names.get('en') or game.names.get('fr'), 'state': game.state, 'version': game.version,
                    'gm_type': campaign.gm_type, 'universe_ref': campaign.universe_ref,
                    'scenario': {'id': lobby.scenario_ref, 'name': lobby.scenario_name} if lobby.scenario_ref else None,
                    'expected_players': lobby.expected_players, 'join_token': lobby.join_token,
                    'settings': lobby.settings or None, 'substitute_id': lobby.substitute_id,
                    'players': players, 'table': table, 'ai': ai, 'can_start': can_start,
                    # Barre de progression de l'assistant de l'hôte (parcours, PRS-5).
                    'progress': game_progress(players, lobby.expected_players, ai, can_start)}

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

    def current(self, actor, table_origin, *, subject=None, request_id=None):
        """ART-2, ART-3 : les parties ouvertes ou en cours dont on est membre actif, les plus récentes d'abord.

        `resume_url` mène à sa place : la table quand la partie tourne (c'est aussi le lien direct), sinon le salon de
        l'hôte, la place du joueur sur le hub (aussi quand il n'a pas encore de personnage) ou, pour un MJ qui n'est pas
        l'hôte, le lobby de la séance. Aucune partie d'une campagne dont on n'est pas membre actif.

        Sélecteur de parties (ART-7) : la table lit la liste du compte connecté chez elle (`subject`) avec son jeton
        machine, limitée aux campagnes qui lui sont allouées, sans `paused` (ce serait un appel en retour vers elle).
        Le MJ d'une partie à MJ humain en pause (ART-10) « reprend » depuis son salon, pas depuis la table figée."""
        if actor['token_use'] == 'service':
            if actor['sub'] != 'service/table':  # la liste d'un autre compte : réservée au sélecteur de la table
                raise AccountError('forbidden', 403)
            if not isinstance(subject, str) or not re.fullmatch(r'user/[0-9a-f-]{36}', subject):
                raise AccountError('invalid_subject', 422)
            user_id = subject
        elif actor['token_use'] != 'user' or subject is not None:
            raise AccountError('forbidden', 403)
        else:
            user_id = actor['sub']
        with Session(self.accounts.engine) as db:
            rows = db.exec(select(GameSession, Campaign, Membership, GameLobby, SessionParticipant)
                           .join(Campaign, Campaign.id == GameSession.campaign_id)
                           .join(Membership, (Membership.campaign_id == Campaign.id) & (Membership.user_id == user_id))
                           .join(User, User.id == Membership.user_id)
                           .join(GameLobby, GameLobby.session_id == GameSession.id, isouter=True)
                           .join(SessionParticipant, (SessionParticipant.session_id == GameSession.id)
                                 & (SessionParticipant.user_id == user_id), isouter=True)
                           .where(Membership.active == True, User.active == True,
                                  GameSession.state.in_(('open', 'running')))).all()
            if actor['token_use'] == 'service':
                from rpg_hub.identity.issuer import ServiceClient
                client = db.get(ServiceClient, actor['sub'].removeprefix('service/'))
                rows = [row for row in rows if service_allocated(client, row[1].id)]
        items = []
        for game, campaign, member, lobby, seen in rows:
            ident = game.id.removeprefix('session/')
            table_url = table_origin + '/sessions/' + ident if game.state == 'running' else None
            host = lobby is not None and lobby.host_id == user_id
            lang = lobby.lang if lobby else 'fr'
            paused = None if actor['token_use'] == 'service' else self.paused(actor, game, campaign, member.role,
                                                                                    request_id)
            items.append({'session_id': game.id, 'campaign_id': campaign.id,
                          'name': game.names.get(lang) or game.names.get('en') or game.names.get('fr'),
                          'state': game.state, 'gm_type': campaign.gm_type, 'role': member.role, 'host': host,
                          'character_ref': member.character_ref,
                          'last_seen': utc(seen.last_seen).isoformat().replace('+00:00', 'Z') if seen else None,
                          'table_url': table_url,
                          'resume_url': '/games/' + ident if lobby and host and (not table_url or paused)
                          else seat_path(game.id) if lobby and member.role == 'player' and not (
                              table_url and member.character_ref)
                          else table_url or '/sessions/' + ident + '/lobby'}
                         | ({} if actor['token_use'] == 'service' else {'paused': paused}))
        items.sort(key=lambda g: (g['state'] == 'running', g['last_seen'] or ''), reverse=True)
        return items

    # ---- une seule partie active par MJ humain (ART-10) ----
    def paused(self, actor, game, campaign, role, request_id):
        """Pause de la table, montrée au MJ d'une partie à MJ humain en cours ; None ailleurs ou si la table ne répond
        pas (l'accueil et le salon restent lisibles sans elle)."""
        if game.state != 'running' or campaign.gm_type != 'human' or role != 'gm':
            return None
        try:
            return self.platform.lifecycle(actor['sub'], game.id, request_id) == 'paused'
        except AccountError:
            return None

    def host_paused(self, actor, session_id, request_id):
        with Session(self.accounts.engine) as db:
            game, campaign, role = self.sessions.member(db, actor, session_id, gm=True)
        return self.paused(actor, game, campaign, role, request_id)

    def single_active(self, actor, session_id, request_id):
        """Avant de lancer ou de reprendre `session_id` : un MJ humain ne mène qu'une partie active. Une autre partie
        à MJ humain qu'il mène et dont la table tourne encore (ni en pause ni finie) refuse le passage (409
        `gm_game_active`, avec la partie à mettre en pause). Table injoignable : l'erreur remonte (503), jamais de passage
        silencieux. Une partie menée par le MJ IA n'est pas concernée."""
        with Session(self.accounts.engine) as db:
            game = db.get(GameSession, session_id)
            campaign = db.get(Campaign, game.campaign_id) if game is not None else None
            member = db.get(Membership, (campaign.id, actor['sub'])) if campaign is not None else None
            if campaign is None or campaign.gm_type != 'human' or member is None or not member.active \
                    or member.role != 'gm':
                return
            others = []
            for other in db.exec(select(GameSession).join(Campaign, Campaign.id == GameSession.campaign_id)
                                 .join(Membership, (Membership.campaign_id == Campaign.id)
                                       & (Membership.user_id == actor['sub']))
                                 .where(Campaign.gm_type == 'human', Membership.active == True, Membership.role == 'gm',
                                        GameSession.state == 'running', GameSession.id != session_id)
                                 .order_by(GameSession.id)).all():
                lobby = db.get(GameLobby, other.id)
                lang = lobby.lang if lobby else 'fr'
                others.append((other.id, other.names.get(lang) or other.names.get('en') or other.names.get('fr')))
        for other, name in others:
            if self.platform.lifecycle(actor['sub'], other, request_id) == 'running':
                raise AccountError('gm_game_active', 409, detail={'session_id': other, 'name': name})

    def pause(self, actor, session_id, request_id):
        """« Mettre en pause » proposé au refus : la table de cette partie passe en pause (état sauvegardé)."""
        with Session(self.accounts.engine) as db:
            game, _, _ = self.sessions.member(db, actor, session_id, gm=True)
        if actor['token_use'] != 'user':
            raise AccountError('forbidden', 403)
        if game.state != 'running':
            raise AccountError('invalid_transition', 409)
        self.platform.pause(actor['sub'], session_id, request_id)
        return {'session_id': session_id, 'paused': True}

    def resume(self, actor, session_id, request_id):
        """Reprendre une partie en pause, sous la même règle qu'un lancement."""
        with Session(self.accounts.engine) as db:
            game, _, _ = self.sessions.member(db, actor, session_id, gm=True)
        if actor['token_use'] != 'user':
            raise AccountError('forbidden', 403)
        if game.state != 'running':
            raise AccountError('invalid_transition', 409)
        self.single_active(actor, session_id, request_id)
        self.platform.resume(actor['sub'], session_id, request_id)
        return {'session_id': session_id, 'paused': False}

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
            leave_for_seat(db, lobby.campaign_id, user.id)
            if db.get(LobbySeat, (lobby.session_id, user.id)) is None:
                db.add(LobbySeat(session_id=lobby.session_id, user_id=user.id, joined_at=now()))
            db.commit()
            bind(session_id=lobby.session_id)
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

    def player_view(self, actor, session_id, request_id):
        from .pregens import catalogue
        game, campaign, lobby, seat, member, status = self.seat_context(actor, session_id)
        with Session(self.accounts.engine) as db:
            ai = self.providers.game_view(db, game, campaign) if self.providers is not None and campaign.gm_type == 'ai' else None
            progress = game_progress(self.players(db, campaign, lobby), lobby.expected_players, ai, False)
            provider = self.providers.public_view(db, game, campaign) if self.providers is not None else None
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
        return {'session_id': game.id, 'campaign_id': campaign.id, 'name': game.names.get(lobby.lang) or game.names.get('en') or game.names.get('fr'),
                'state': game.state, 'gm_type': campaign.gm_type, 'universe_ref': campaign.universe_ref,
                'scenario': {'id': lobby.scenario_ref, 'name': lobby.scenario_name} if lobby.scenario_ref else None,
                'status': status, 'character_ref': member.character_ref, 'private_audio': seat.private_audio,
                # « module » (fiche calculée par le module de règles, YVE-505) se joue comme une fiche à règles.
                'characters': characters, 'characters_unavailable': unavailable,
                'sheet_mode': 'rules' if mode == 'module' else mode,
                'pregens': catalogue(self.pregens(campaign, lobby, mode, request_id)),
                # PRS-5 : la part de chacun dans la barre de progression (le joueur n'a pas le pouvoir de lancer).
                'progress': {key: progress[key] for key in ('accounts', 'characters', 'provider', 'all_ready')},
                # FIP-21, FIP-22 : qui fait tourner le MJ IA et à qui partent les échanges, sans montant (FIP-23).
                'ai_provider': provider,
                # PRS-10 : création guidée ou en une phrase dans rpg-characters, qui revient sur cette place.
                **creation_urls(self.platform.origins['characters'], campaign, game.id)}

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
                                         {'lang': 'fr', 'prompt': prompt, 'return_to': seat_path(game.id)})
                                     if prompt else None)
        return view
