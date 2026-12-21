"""Rôle observateur, lot 0 (OB-3 à OB-7, OB-12) : invitation par l'hôte, opposition anonyme d'un joueur, retrait, liste ;
lot 3 (OB-11) : résumé de la campagne ouvert par l'hôte.

Un observateur n'est jamais membre de la campagne : il n'a ni `Membership`, ni siège, ni présence, ni personnage. Toutes les
lectures réservées aux membres (salon, contexte, journal, mémoire, fiches, limites) lui restent donc fermées sans règle
de plus, et aucun jeton ne lui donne de rôle dans `campaigns`. Seule la table l'admet, en lisant `check` à chaque
autorisation (contrat : docs/observers.md).

Opposition : ouverte tant que la séance n'a pas commencé. Un observateur qui accepte pendant une séance en cours attend
la séance suivante ; il est admis quand une séance de la campagne passe en cours (`admit`, appelé par Sessions.update).
L'opposant n'est jamais enregistré : aucune réponse, aucun journal ne peut donc le désigner.

Résumé (lot 3) : seul le résumé joueurs de gm-agents (« Précédemment… », celui que lisent les joueurs) est ouvert, jamais
la mémoire du MJ ; l'hôte l'ouvre ou le ferme par observateur, et un observateur admis le lit tant qu'il est ouvert.
"""
from datetime import datetime
import re
import secrets
from uuid import uuid4

from sqlmodel import Field, Session, SQLModel, select

from .accounts import AccountError, User, now, utc
from .campaigns import Membership, service_allocated
from .sessions import GameSession

LIMIT = 5  # OB-12
ACTIVE = ('invited', 'admitted')
# Crockford base 32 : sans I, L, O, U ; 12 caractères = 60 bits, lisibles à voix haute (« code »).
ALPHABET = '0123456789ABCDEFGHJKMNPQRSTVWXYZ'


class Observer(SQLModel, table=True):  # type: ignore[call-arg]
    id: str = Field(default_factory=lambda: 'observer/' + str(uuid4()), primary_key=True)
    campaign_id: str = Field(foreign_key='campaign.id', index=True)
    # La partie (séance avec salon) depuis laquelle l'hôte a invité.
    session_id: str = Field(foreign_key='gamesession.id')
    # Code à usage unique, montré à l'hôte tant qu'il n'est pas accepté (comme le lien du salon, gardé en clair) ; il ne
    # donne que cette place d'observateur et cesse de valoir une fois accepté, retiré ou refusé.
    code: str = Field(unique=True, index=True)
    user_id: str | None = Field(default=None, foreign_key='user.id', index=True)
    # invited (en attente de l'acceptation ou du début de séance) | admitted | refused (opposition) | removed (hôte)
    status: str = 'invited'
    # Accès au résumé de la campagne (OB-11), ouvert par l'hôte au lot 3 ; fermé par défaut.
    summary_access: bool = False
    invited_at: datetime
    accepted_at: datetime | None = None
    admitted_at: datetime | None = None
    closed_at: datetime | None = None


def new_code():
    return ''.join(secrets.choice(ALPHABET) for _ in range(12))


def normalize(code):
    """Casse, espaces et tirets indifférents ; O lu 0, I et L lus 1 (Crockford)."""
    value = re.sub(r'[^A-Za-z0-9]', '', code or '').upper().translate(str.maketrans('OIL', '011'))
    return value if re.fullmatch('[' + ALPHABET + ']{12}', value) else None


def shown(code):
    return '-'.join(code[i:i + 4] for i in (0, 4, 8))


def stamp(value):
    return utc(value).isoformat().replace('+00:00', 'Z') if value else None


def admit(db, campaign_id):
    """Une séance de la campagne passe en cours : les observateurs qui ont accepté et qu'aucun joueur n'a refusés sont
    admis ; l'opposition est close pour eux (hypothèse du lot, docs/observers.md)."""
    for row in db.exec(select(Observer).where(Observer.campaign_id == campaign_id, Observer.status == 'invited',
                                              Observer.user_id != None)).all():
        row.status, row.admitted_at = 'admitted', now()
        db.add(row)


def leave_for_seat(db, campaign_id, user_id):
    """Un observateur qui prend un siège de joueur (lien du salon) cesse d'être observateur : il libère sa place."""
    for row in db.exec(select(Observer).where(Observer.campaign_id == campaign_id, Observer.user_id == user_id,
                                              Observer.status.in_(ACTIVE))).all():
        row.status, row.closed_at = 'removed', now()
        db.add(row)


class Observers:
    def __init__(self, accounts, sessions, origin, platform, dependencies):
        self.accounts, self.sessions, self.origin, self.platform = accounts, sessions, origin, platform
        self.dependencies = dependencies

    def lobby(self, db, actor, session_id):
        from .games import GameLobby  # games importe observers
        if actor['token_use'] != 'user':
            raise AccountError('forbidden', 403)
        game, campaign, role = self.sessions.member(db, actor, session_id)
        lobby = db.get(GameLobby, session_id)
        if lobby is None:
            raise AccountError('not_found', 404)
        return game, campaign, role, lobby.host_id == actor['sub'] and role == 'gm'

    def host(self, db, actor, session_id):
        try:
            game, campaign, _, host = self.lobby(db, actor, session_id)
        except AccountError as error:
            # Un observateur connaît la partie : refus explicite plutôt que « introuvable ».
            game = db.get(GameSession, session_id)
            if error.status == 404 and game is not None and db.exec(select(Observer).where(
                    Observer.campaign_id == game.campaign_id, Observer.user_id == actor['sub'],
                    Observer.status.in_(ACTIVE))).first() is not None:
                raise AccountError('forbidden', 403) from None
            raise
        if not host:
            raise AccountError('forbidden', 403)
        return game, campaign

    # ---- hôte ----
    def invite(self, actor, session_id):
        """OB-3 : l'hôte seul crée une invitation (lien et code) ; 5 observateurs au plus, invitations comprises."""
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            game, campaign = self.host(db, actor, session_id)
            if game.state == 'closed':
                raise AccountError('invalid_transition', 409)
            if len(self.active(db, campaign.id)) >= LIMIT:
                raise AccountError('observer_limit', 409)
            row = Observer(campaign_id=campaign.id, session_id=game.id, code=new_code(), invited_at=now())
            db.add(row)
            db.commit()
            db.refresh(row)
            return self.host_item(row, None)

    def remove(self, actor, session_id, observer_id):
        """OB-6 : retrait à tout moment ; la table le refuse à sa prochaine autorisation (check)."""
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            _, campaign = self.host(db, actor, session_id)
            row = db.get(Observer, observer_id)
            if row is None or row.campaign_id != campaign.id or row.status == 'removed':
                raise AccountError('not_found', 404)
            if row.status == 'refused':  # un refus reste un refus : le retirer permettrait de réinviter le même compte
                raise AccountError('observer_refused', 409)
            row.status, row.closed_at = 'removed', now()
            db.add(row)
            db.commit()

    def share(self, actor, session_id, observer_id, opened):
        """OB-11, §9 : l'hôte ouvre ou ferme le résumé de la campagne à un observateur ; renvoie la liste de l'hôte."""
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            _, campaign = self.host(db, actor, session_id)
            row = db.get(Observer, observer_id)
            if row is None or row.campaign_id != campaign.id or row.status == 'removed':
                raise AccountError('not_found', 404)
            if row.status == 'refused':
                raise AccountError('observer_refused', 409)
            row.summary_access = opened
            db.add(row)
            db.commit()
            return self.items(db, campaign.id, True)

    # ---- joueur ----
    def oppose(self, actor, session_id, observer_id):
        """OB-5 : un joueur s'oppose avant la partie ; l'observateur est refusé et personne n'apprend de qui vient le
        refus. Rien n'est enregistré sur l'opposant, ni l'heure du refus ; la séance n'est pas liée aux journaux de cette
        requête (sa ligne `http_request` ne dit donc pas sur quelle partie le compte a agi). Renvoie la liste du joueur."""
        from .games import GameLobby  # games importe observers
        if actor['token_use'] != 'user':
            raise AccountError('forbidden', 403)
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            game = db.get(GameSession, session_id)
            if game is None or db.get(GameLobby, session_id) is None:
                raise AccountError('not_found', 404)
            campaign, role = self.sessions.campaigns.member(db, actor, game.campaign_id)
            if role != 'player':
                raise AccountError('forbidden', 403)
            row = db.get(Observer, observer_id)
            if row is None or row.campaign_id != campaign.id or row.user_id is None or row.status == 'removed':
                raise AccountError('not_found', 404)
            if row.status == 'admitted':
                raise AccountError('opposition_closed', 409)
            if row.status == 'invited':
                row.status = 'refused'
                db.add(row)
                db.commit()
            return self.items(db, campaign.id, False)

    # ---- liste (OB-4) ----
    def view(self, actor, session_id):
        """L'hôte voit tout (invitations en attente avec leur lien) ; un joueur voit les comptes qui ont accepté et peut
        s'opposer tant que la séance n'a pas commencé pour eux. Jamais l'opposant."""
        with Session(self.accounts.engine) as db:
            _, campaign, _, host = self.lobby(db, actor, session_id)
            return self.items(db, campaign.id, host)

    def items(self, db, campaign_id, host):
        rows = db.exec(select(Observer, User).join(User, User.id == Observer.user_id, isouter=True).where(
            Observer.campaign_id == campaign_id, Observer.status != 'removed').order_by(Observer.invited_at)).all()
        if host:
            return {'items': [self.host_item(row, user) for row, user in rows], 'limit': LIMIT}
        return {'items': [{'id': row.id, 'username': user.username, 'status': row.status,
                           'can_oppose': row.status == 'invited'}
                          for row, user in rows if user is not None], 'limit': LIMIT}

    def host_item(self, row, user):
        pending = row.user_id is None and row.status == 'invited'
        return {'id': row.id, 'username': user.username if user else None, 'status': row.status,
                'accepted': row.user_id is not None, 'invited_at': stamp(row.invited_at),
                'admitted_at': stamp(row.admitted_at), 'summary_access': row.summary_access,
                'code': shown(row.code) if pending else None,
                'invite_url': self.origin + '/observe/' + row.code if pending else None}

    @staticmethod
    def active(db, campaign_id):
        return db.exec(select(Observer).where(Observer.campaign_id == campaign_id,
                                              Observer.status.in_(ACTIVE))).all()

    # ---- observateur (OB-7 : compte du hub obligatoire) ----
    def accept(self, actor, code):
        value = normalize(code)
        if actor['token_use'] != 'user' or value is None:
            raise AccountError('invitation_invalid', 403)
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            row = db.exec(select(Observer).where(Observer.code == value)).first()
            user = db.get(User, actor['sub'])
            game = db.get(GameSession, row.session_id) if row else None
            from .games import GameLobby  # games importe observers
            lobby = db.get(GameLobby, row.session_id) if row else None
            host = db.get(Membership, (row.campaign_id, lobby.host_id)) if lobby else None
            if row is None or user is None or not user.active or host is None or not host.active or host.role != 'gm' \
                    or row.status == 'removed' or row.user_id not in (None, user.id) \
                    or row.user_id is None and row.status != 'invited':
                raise AccountError('invitation_invalid', 403)
            if row.user_id is None:
                member = db.get(Membership, (row.campaign_id, user.id))
                if member is not None and member.active:
                    raise AccountError('already_member', 409)
                if any(other.user_id == user.id for other in self.active(db, row.campaign_id)):
                    raise AccountError('already_observer', 409)
                # OB-5 : un refus vaut pour la campagne ; une nouvelle invitation ne le contourne pas.
                if db.exec(select(Observer).where(Observer.campaign_id == row.campaign_id, Observer.user_id == user.id,
                                                  Observer.status == 'refused')).first() is not None:
                    raise AccountError('invitation_invalid', 403)
                row.user_id, row.accepted_at = user.id, now()
                db.add(row)
                db.commit()
                db.refresh(row)
            return self.own(db, row, game)

    def mine(self, actor):
        """Les places d'observateur du compte (en attente, admis, refusé) ; jamais qui a refusé."""
        if actor['token_use'] != 'user':
            raise AccountError('forbidden', 403)
        with Session(self.accounts.engine) as db:
            rows = db.exec(select(Observer, GameSession).join(GameSession, GameSession.id == Observer.session_id).where(
                Observer.user_id == actor['sub'], Observer.status != 'removed').order_by(Observer.invited_at)).all()
            return {'items': [self.own(db, row, game) for row, game in rows]}

    def own(self, db, row, game):
        """Nom de la partie d'invitation ; lien de la table seulement pour un admis, quand une séance est en cours."""
        running = db.exec(select(GameSession).where(GameSession.campaign_id == row.campaign_id,
                                                    GameSession.state == 'running')).first() \
            if row.status == 'admitted' else None
        return {'id': row.id, 'session_id': row.session_id, 'status': row.status,
                'name': game.names.get('fr') or game.names.get('en'), 'state': game.state,
                'admitted_at': stamp(row.admitted_at), 'summary_access': row.summary_access,
                'table_url': self.platform.origins['table'] + '/sessions/' + running.id.removeprefix('session/') if running else None}

    def summary(self, actor, observer_id, request_id):
        """OB-11 : le résumé joueurs de la campagne, pour l'observateur admis à qui l'hôte l'a ouvert (403 sinon). gm-agents
        ne connaît que les membres : le hub le lit au nom de l'hôte, qui l'a ouvert, et ne renvoie que le texte du résumé,
        le même que lisent les joueurs à la table ; jamais la mémoire du MJ."""
        from .games import GameLobby  # games importe observers
        if actor['token_use'] != 'user':
            raise AccountError('forbidden', 403)
        with Session(self.accounts.engine) as db:
            row = db.get(Observer, observer_id)
            user = db.get(User, actor['sub'])
            member = db.get(Membership, (row.campaign_id, actor['sub'])) if row else None
            if row is None or row.user_id != actor['sub'] or row.status in ('removed', 'refused') or user is None \
                    or not user.active or member is not None and member.active:
                raise AccountError('not_found', 404)
            if row.status != 'admitted' or not row.summary_access:
                raise AccountError('summary_closed', 403)
            lobby = db.get(GameLobby, row.session_id)
            host = db.get(Membership, (row.campaign_id, lobby.host_id)) if lobby else None
            if host is None or not host.active or host.role != 'gm':
                raise AccountError('summary_closed', 403)
            campaign_id, host_id = row.campaign_id, host.user_id
        recap = self.dependencies.players_recap(campaign_id, host_id, request_id) or {}
        return {key: recap.get(key) for key in ('session_ref', 'lang', 'text', 'created_at')}

    # ---- table ----
    def check(self, actor, session_id, subject):
        """Contrat lu par rpg-table à chaque autorisation d'un compte sans rôle dans la campagne : 200 seulement pour un
        observateur admis, actif, qui n'est pas membre ; 404 sinon (retrait immédiat). Jeton machine de la table,
        allouée à la campagne."""
        if actor['token_use'] != 'service' or actor['sub'] != 'service/table':
            raise AccountError('forbidden', 403)
        if not isinstance(subject, str) or not re.fullmatch(r'user/[0-9a-f-]{36}', subject):
            raise AccountError('invalid_subject', 422)
        from rpg_hub.identity.issuer import ServiceClient
        with Session(self.accounts.engine) as db:
            game = db.get(GameSession, session_id)
            client = db.get(ServiceClient, 'table')
            if game is None or not service_allocated(client, game.campaign_id):
                raise AccountError('not_found', 404)
            row = db.exec(select(Observer).where(Observer.campaign_id == game.campaign_id, Observer.user_id == subject,
                                                 Observer.status == 'admitted')).first()
            user = db.get(User, subject)
            member = db.get(Membership, (game.campaign_id, subject))
            if row is None or user is None or not user.active or member is not None and member.active:
                raise AccountError('not_found', 404)
            return {'session_ref': game.id, 'campaign_ref': game.campaign_id, 'subject': subject, 'role': 'observer',
                    'state': game.state, 'admitted_at': stamp(row.admitted_at), 'summary_access': row.summary_access}
