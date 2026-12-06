"""Démo en deux clics (CDC « Parcours jusqu'à la première séance et démo de recette », lot 4 ; PRS-6, PRS-7).

« Essayer une démo », puis un personnage prêt : le hub sème l'univers de démo du codex (`GET /api/v1/demo`), crée la
partie au nom du compte système « MJ de la démo », y assoit le débutant comme joueur avec sa fiche prête et lance la
séance avec le MJ IA. Le débutant n'est que joueur : aucune donnée de ses vraies campagnes n'entre dans la démo.

Le contexte de séance dit `demo: true` pour ces seules parties (campagne du MJ de la démo) : c'est ce qui autorise
gm-agents à les jouer avec le faux fournisseur, sans clé, même en production (exception à FIP-4).
"""
import hashlib
import json
import secrets

from sqlmodel import Session, select

from .accounts import AccountError, User
from .campaigns import Campaign, Membership
from .games import GameLobby, LobbySeat
from .sessions import GameSession

# Compte système hôte de chaque partie de démo : MJ de la campagne, comme la table l'exige de l'hôte d'une partie MJ IA.
# « @ » est refusé à l'inscription (normalize_username) et son mot de passe aléatoire n'est gardé nulle part.
DEMO_HOST = '@demo'


def text(value, lang):
    if isinstance(value, dict):
        return value.get(lang) or value.get('fr') or value.get('en')
    return value


def scenario_name(package, lang):
    entity = next((e for e in package['entities'] if e.get('id') == package['scenario']), {})
    return text(entity.get('name'), lang) or package['scenario']


class Demo:
    def __init__(self, accounts, games, platform):
        self.accounts, self.games, self.platform = accounts, games, platform

    def host(self):
        """Identifiant du MJ de la démo, créé au premier usage."""
        with Session(self.accounts.engine) as db:
            self.accounts.transaction(db)
            user = db.exec(select(User).where(User.username == DEMO_HOST)).first()
            if user is None:
                user = User(username=DEMO_HOST, password_hash=self.accounts.hash_password(secrets.token_urlsafe(32)))
                db.add(user)
                db.commit()
            return user.id

    def page(self, actor, lang, request_id):
        """Premier clic : le scénario et les personnages prêts du paquet de démo du codex."""
        package = self.platform.demo_package(actor['sub'], request_id)
        return {'scenario': {'id': 'codex:' + package['scenario'], 'name': scenario_name(package, lang)},
                'characters': [{'id': c['id'], 'name': c['name'], 'label': text(c.get('label'), lang),
                                'pitch': text(c.get('pitch'), lang)} for c in package['characters']]}

    def start(self, actor, character, lang, request_id):
        """Second clic : la démo en cours du joueur est reprise, sinon une nouvelle partie est créée et lancée."""
        if actor['token_use'] != 'user':
            raise AccountError('forbidden', 403)
        package = self.platform.demo_package(actor['sub'], request_id)
        chosen = next((c for c in package['characters'] if c['id'] == character), None)
        if chosen is None:
            raise AccountError('invalid_character', 422)
        host = {'sub': self.host(), 'token_use': 'user', 'scope': []}
        session_id = self.current(actor, host['sub'])
        if session_id is None:
            # Un univers par version du contenu : semé une fois, jamais modifié sous une démo en cours.
            content = json.dumps([package['universe'], package['entities']], sort_keys=True).encode()
            slug = 'demo-' + hashlib.sha256(content).hexdigest()[:12]
            self.platform.seed_demo(host['sub'], slug, package, request_id)
            names = {code: prefix + scenario_name(package, code) for code, prefix in (('fr', 'Démo · '), ('en', 'Demo · '))}
            session_id = self.games.create(host, universe_ref='codex:universe/' + slug,
                                           edition_id=package['universe']['edition_id'],
                                           scenario={'id': 'codex:' + package['scenario'], 'name': scenario_name(package, lang)},
                                           gm_type='ai', names=names, expected_players=1, lang=lang,
                                           request_id=request_id)
            with Session(self.accounts.engine) as db:
                token = db.get(GameLobby, session_id).join_token
            self.games.join(actor, token)
        with Session(self.accounts.engine) as db:
            campaign = db.get(Campaign, db.get(GameSession, session_id).campaign_id)
            seated = db.get(Membership, (campaign.id, actor['sub'])).character_ref
        if seated is None:
            ref = self.platform.create_demo_pregen(actor['sub'], campaign, chosen, request_id)
            self.games.seat(actor, session_id, character_ref=ref, request_id=request_id)
        else:  # reprise : le second clic rend le joueur présent, même revenu plus de 90 s après l'avoir quittée (YVE-290)
            self.games.sessions.presence(actor, session_id, seated)
        self.games.start(host, session_id, request_id)  # en cours, puis « prépare-toi » de la table (rejoué à la reprise)
        return session_id

    def current(self, actor, host_id):
        """Démo pas encore close où le joueur est assis."""
        with Session(self.accounts.engine) as db:
            return db.exec(select(GameLobby.session_id)
                           .join(LobbySeat, LobbySeat.session_id == GameLobby.session_id)
                           .join(GameSession, GameSession.id == GameLobby.session_id)
                           .where(GameLobby.host_id == host_id, LobbySeat.user_id == actor['sub'],
                                  GameSession.state.in_(('open', 'running')))
                           .order_by(GameLobby.created_at.desc())).first()
