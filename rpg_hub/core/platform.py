"""Orchestration « Lancer une partie » (P-2, OT-1) : appels sortants du hub vers codex, characters, rules et table.

Mêmes règles que `Dependencies` : origines fixes, aucune redirection ni proxy ambiant, réponses bornées. Chaque appel
porte un jeton utilisateur neuf, émis par le hub pour l'acteur de la requête en cours et pour l'audience du service
appelé (jamais le jeton du hub). Les erreurs amont deviennent `dependency_unavailable` (503) ou, pour un refus
explicite, `dependency_refused` (409) : le salon de l'hôte les affiche et propose « Réessayer ».
"""
from time import monotonic
import json
import os
import re
from uuid import uuid4
from urllib.parse import urlsplit

import httpx
from sqlmodel import Session, select

from .accounts import AccountError, User
from rpg_hub.identity.issuer import SCOPES, ServiceClient, human_scopes

# Services de la plateforme qui reçoivent l'autorité « gm » sur chaque partie lancée depuis le hub (P-2) :
# sans elle, le MJ IA, la table et les fiches ne pourraient pas lire la nouvelle campagne.
PLATFORM_SERVICES = ('table', 'gm-agents', 'characters', 'codex', 'media')
# Délégations du codex sur l'univers de la campagne. La table écrit aussi : ce que le MJ improvise depuis sa vue (PNJ, lieu,
# scène) est réintégré dans la version de la campagne, marqué « improvisé », et l'usage du scénario y est suivi (PS-13, PS-15).
# La table note aussi, pour le MJ humain et le MJ IA, les lieux entendus ou visités (carte du monde, lot 4 : `reveal`).
CODEX_GRANTS = {'service/table': ['read', 'reveal', 'write'], 'service/gm-agents': ['read'], 'service/characters': ['read']}
# Éditions dont rpg-characters sait calculer la fiche ; les autres univers jouent en fiche texte seule (R-4).
MECHANICS_EDITIONS = tuple(e.strip() for e in os.environ.get('HUB_MECHANICS_EDITIONS', 'dnd5e-srd-5.2.1').split(',')
                           if e.strip())


def origin(name, settings):
    default = 'https://' + name + '.jdr.yvenat.eu'
    value = os.environ.get('HUB_' + name.upper() + '_ORIGIN', default)
    p = urlsplit(value)
    if (not p.hostname or p.path not in ('', '/') or p.query or p.fragment or p.username or p.password
            or (p.scheme != 'https' and not (settings.development and p.scheme == 'http'
                                             and p.hostname in ('localhost', '127.0.0.1', '::1')))):
        raise ValueError('Invalid ' + name + ' origin')
    return value.rstrip('/')


def text(value):
    """Champ localisé du codex ({text, content_lang}) ou chaîne simple -> chaîne (ou None)."""
    if isinstance(value, dict):
        value = value.get('text')
    return value if isinstance(value, str) else None


def universe_editions(universe):
    """Systèmes compatibles d'un univers du codex (CDC « Systèmes de règles multiples », SR-6), son ``edition_id`` en
    tête de liste côté codex. Un codex antérieur au lot 3 ne rend que ``edition_id`` : c'est alors le seul système."""
    editions=universe.get('editions')
    if (isinstance(editions,list) and 1<=len(editions)<=8
            and all(isinstance(e,str) and len(e)<=128 and re.fullmatch(r'[a-z0-9]+(?:[_.-][a-z0-9]+)*',e) for e in editions)):
        return list(editions)
    edition=universe.get('edition_id')
    return [edition] if isinstance(edition,str) else []


class Platform:
    def __init__(self, issuer, settings, *, transport=None):
        self.issuer, self.settings, self.transport = issuer, settings, transport
        self.origins = {name: origin(name, settings) for name in ('rules', 'codex', 'characters', 'table')}
        names = os.environ.get('HUB_PLATFORM_SERVICES')
        self.services = tuple(n.strip() for n in names.split(',') if n.strip()) if names is not None else PLATFORM_SERVICES

    # ---- identité ----
    def token(self, user_id, service):
        """Jeton utilisateur pour `service`, avec les appartenances COURANTES (une campagne juste créée y figure)."""
        with Session(self.issuer.accounts.engine) as session:
            self.issuer.accounts.transaction(session)
            user = session.get(User, user_id)
            if user is None or not user.active:
                raise AccountError('forbidden', 403)
            campaigns = self.issuer.membership(session, user)
            scopes = human_scopes(service, [service + ':' + s for s in sorted(SCOPES[service] - {'admin', 'membership'})],
                                  campaigns)
            return self.issuer.sign(session, subject=user.id, use='user', audience='rpg-' + service, scopes=scopes,
                                    roles=[user.global_role], campaigns=campaigns,
                                    extra=self.issuer.codex_claims(session, user, 'rpg-' + service))['access_token']

    def grant_services(self, campaign_id):
        """Donne aux clients machine de la plateforme l'autorité « gm » sur la campagne (idempotent)."""
        with Session(self.issuer.accounts.engine) as session:
            self.issuer.accounts.transaction(session)
            for name in self.services:
                client = session.get(ServiceClient, name)
                if client is None or not client.active or client.campaigns.get(campaign_id) == 'gm':
                    continue
                client.campaigns = {**client.campaigns, campaign_id: 'gm'}
                session.add(client)
            session.commit()

    # ---- transport ----
    def call(self, service, method, path, user_id, request_id, *, body=None, params=None, anonymous=False, accept=(),
             refuse=None, read=None):
        """`accept` : statuts d'erreur attendus, rendus comme `None` au lieu d'une erreur (fiche déjà là, univers absent).
        `refuse(status, raw)` traduit un refus amont précis (code TV inconnu…) avant le classement générique."""
        headers = {'X-Request-ID': request_id, 'Accept': 'application/json'}
        if not anonymous:
            headers['Authorization'] = 'Bearer ' + self.token(user_id, service)
        try:
            with httpx.Client(timeout=httpx.Timeout(5, read=read or (40 if service == 'table' else 10)), follow_redirects=False,
                              trust_env=False, transport=self.transport) as client:
                with client.stream(method, self.origins[service] + path, headers=headers, json=body,
                                   params=params) as response:
                    raw = bytearray()
                    for chunk in response.iter_bytes():
                        raw.extend(chunk)
                        if len(raw) > 1024 * 1024:
                            raise ValueError()
                    if response.status_code in accept:
                        return None
                    error = refuse(response.status_code, bytes(raw)) if refuse else None
                    if error is False:  # refus attendu et sans conséquence (déjà fait, absent…)
                        return {}
                    if error is not None:
                        raise error
                    if response.status_code in (404, 409, 422, 403):
                        raise AccountError('dependency_refused', 409)
                    if response.status_code >= 300:
                        raise AccountError('dependency_unavailable', 503)
                    data = json.loads(raw) if raw else {}
                    if not isinstance(data, dict):
                        raise ValueError()
                    return data.get('data', data) if service == 'rules' else data
        except AccountError:
            raise
        except Exception:
            raise AccountError('dependency_unavailable', 503) from None

    # ---- codex ----
    def theme(self, user_id, universe_ref, campaign_ref, request_id):
        """Thème de l'univers de la campagne (direction artistique, lot 6), lu au codex avec le jeton de l'utilisateur par
        la route qui ne rend que le thème. None : la charte, aussi quand le codex ne répond pas."""
        from rpg_hub.core.theme import UNIVERSE, clean_theme
        if not isinstance(universe_ref, str) or not UNIVERSE.fullmatch(universe_ref):
            return None
        try:
            data = self.call('codex', 'GET', '/api/v1/universes/' + universe_ref.split('/')[-1] + '/art-direction/theme',
                             user_id, request_id, params={'campaign_ref': campaign_ref})
        except AccountError:
            return None
        return clean_theme(data.get('theme'))

    def universes(self, user_id, request_id):
        data = self.call('codex', 'GET', '/api/v1/universes', user_id, request_id, params={'lang': 'fr', 'limit': 200})
        return [{'id': 'codex:' + u['id'], 'name': text(u.get('name')) or u['id'], 'edition_id': u.get('edition_id'),
                 'editions': universe_editions(u)}
                for u in data.get('items', []) if isinstance(u, dict) and str(u.get('id', '')).startswith('universe/')]

    def scenarios(self, user_id, universe_ref, request_id):
        slug = universe_ref.split('/')[-1]
        data = self.call('codex', 'GET', f'/api/v1/universes/{slug}/entities', user_id, request_id,
                         params={'lang': 'fr', 'types': 'scenario', 'limit': 200})
        values = []
        for item in data.get('items', []):
            if isinstance(item, dict) and item.get('type') == 'scenario':
                values.append({'id': 'codex:' + item['id'], 'name': text(item.get('name')) or item['id'],
                               'summary': text((item.get('data') or {}).get('summary'))})
        return values

    def bind_universe(self, user_id, universe_ref, campaign_id, request_id, version_from='base'):
        """Rattache la campagne à l'univers, avec SA version de l'univers (MC-12, MC-13 : copiée de la base ou de la
        version d'une campagne précédente), et autorise table, MJ IA et fiches à la lire, la table à y improviser (idempotent côté codex)."""
        slug = universe_ref.split('/')[-1]
        self.call('codex', 'POST', f'/api/v1/universes/{slug}/campaigns', user_id, request_id,
                  body={'campaign_ref': campaign_id, 'version_from': version_from})
        for service_sub, operations in CODEX_GRANTS.items():
            self.call('codex', 'POST', f'/api/v1/universes/{slug}/service-grants', user_id, request_id,
                      body={'service_sub': service_sub, 'campaign_ref': campaign_id, 'operations': operations})

    def scenario(self, user_id, campaign, scenario_ref, request_id, lang='fr'):
        """Le scénario de la partie, dans la version d'univers de SA campagne (MC-12), lu avec le jeton de l'hôte."""
        return self.call('codex', 'GET', '/api/v1/universes/' + campaign.universe_ref.split('/')[-1] + '/entities/scenario/'
                         + scenario_ref.split('/')[-1], user_id, request_id,
                         params={'lang': lang, 'campaign_ref': campaign.id})

    # ---- table ----
    def prepare(self, user_id, session_id, lang, request_id, settings=None):
        body = {'lang': lang} | ({'settings': settings} if settings else {})
        return self.call('table', 'POST', '/api/v1/sessions/' + session_id.removeprefix('session/') + '/prepare',
                         user_id, request_id, body=body)

    def preparation(self, user_id, session_id, request_id):
        return self.call('table', 'GET', '/api/v1/sessions/' + session_id.removeprefix('session/') + '/prepare',
                         user_id, request_id)

    def lifecycle(self, user_id, session_id, request_id):
        """Statut de la table (`running`, `paused`, `ended`), lu au nom du MJ ; None si la table n'a jamais été préparée."""
        data = self.call('table', 'GET', '/api/v1/sessions/' + session_id.removeprefix('session/') + '/lifecycle',
                         user_id, request_id, accept=(404,), read=3)  # lu à l'accueil et au salon : jamais bloquant
        return None if data is None else data.get('status')

    def pause(self, user_id, session_id, request_id):
        self.switch(user_id, session_id, request_id, 'pause', 'paused')

    def resume(self, user_id, session_id, request_id):
        self.switch(user_id, session_id, request_id, 'resume', 'running')

    def end(self, user_id, session_id, request_id):
        """Fin de la table quand la séance est close au hub (YVE-544) : ses écrans affichent « La partie est terminée »."""
        self.switch(user_id, session_id, request_id, 'end', 'ended')

    def switch(self, user_id, session_id, request_id, command, target):
        """Pause ou reprise de la table (rpg-table `docs/session-lifecycle.md`) : commande versionnée, rejouée une fois si la
        table a bougé entre la lecture et l'envoi ; déjà dans l'état voulu, rien n'est envoyé."""
        path = '/api/v1/sessions/' + session_id.removeprefix('session/')
        for attempt in range(2):
            data = self.call('table', 'GET', path + '/lifecycle', user_id, request_id)
            if data.get('status') == target:
                return
            try:
                self.call('table', 'POST', path + '/' + command, user_id, request_id,
                          body={'operation_id': str(uuid4()), 'expected_version': data.get('version')})
                return
            except AccountError as error:
                if error.code != 'dependency_refused' or attempt:
                    raise

    def tv_pair(self, user_id, session_id, code, request_id):
        """P-5 : l'hôte rattache la télé qui affiche `code` (jeton de l'hôte, audience rpg-table)."""
        def refuse(status, raw):
            # Enveloppe d'erreur de rpg-table : {"error": {"code": "tv_code_unknown", ...}, "request_id": ...}
            try:
                code = (json.loads(raw).get('error') or {}).get('code')
            except Exception:
                code = None
            if status == 404 and code == 'tv_code_unknown':
                return AccountError('tv_code_unknown', 422)
            if status == 429:
                return AccountError('tv_rate_limited', 429, retry_after=60)
        return self.call('table', 'POST', '/api/v1/sessions/' + session_id.removeprefix('session/') + '/tv-pairings',
                         user_id, request_id, body={'code': code}, refuse=refuse)

    def tvs(self, user_id, session_id, request_id):
        data = self.call('table', 'GET', '/api/v1/sessions/' + session_id.removeprefix('session/') + '/tv-pairings',
                         user_id, request_id)
        return [{key: item.get(key) for key in ('id', 'paired_at', 'last_seen_at')}
                for item in data.get('items', []) if isinstance(item, dict) and isinstance(item.get('id'), str)]

    def tv_detach(self, user_id, session_id, tv_id, request_id):
        """Détacher deux fois revient au même : une télé déjà partie (404) n'est pas une erreur."""
        self.call('table', 'DELETE', '/api/v1/sessions/' + session_id.removeprefix('session/') + '/tv-pairings/' + tv_id,
                  user_id, request_id, refuse=lambda status, raw: False if status == 404 else None)

    # ---- démo (CDC Parcours, lot 4) ----
    def demo_package(self, user_id, request_id):
        return self.call('codex', 'GET', '/api/v1/demo', user_id, request_id)

    def universe_present(self, user_id, slug, request_id):
        """L'univers existe-t-il encore au codex ? (404 : restauré sans son volume, par exemple.)"""
        return self.call('codex', 'GET', '/api/v1/universes/' + slug, user_id, request_id, accept=(404,)) is not None

    def seed_demo(self, user_id, slug, package, request_id):
        """Univers de démo du MJ de la démo et ses fiches, depuis le paquet du codex (idempotent, comme `preprod seed`)."""
        universe = 'universe/' + slug
        if not self.universe_present(user_id, slug, request_id):
            self.call('codex', 'POST', '/api/v1/universes', user_id, request_id, accept=(409,), body={
                'id': universe, 'owner_sub': user_id, 'edition_id': package['universe']['edition_id'],
                'name': package['universe']['name'], 'description': package['universe']['description']})
        for entity in package['entities']:
            self.call('codex', 'POST', f'/api/v1/universes/{slug}/entities', user_id, request_id, accept=(409,),
                      body={'universe_id': universe, 'visibility': 'gm', 'data': {}, **entity})

    def create_demo_pregen(self, user_id, campaign, character, request_id):
        """Personnage prêt de la démo : fiche niveau 1 calculée par characters depuis le profil du paquet, initialisée."""
        from uuid import uuid4
        created = self.call('characters', 'POST', '/api/v1/characters/pregen', user_id, request_id, body={
            'name': character['name'], 'universe_ref': campaign.universe_ref, 'campaign_ref': campaign.id,
            'edition_id': campaign.edition_id, 'expected_version': 0, 'operation_id': str(uuid4()),
            'build': character['build']})
        self.call('characters', 'POST', '/api/v1/characters/' + created['id'].split('/')[-1] + '/state', user_id,
                  request_id, body={'kind': 'initialize', 'expected_version': created['version'], 'wear_armor': True,
                                    'operation_id': str(uuid4())})
        return 'characters:' + created['id']

    # ---- characters ----
    def characters(self, user_id, request_id):
        data = self.call('characters', 'GET', '/api/v1/characters', user_id, request_id, params={'limit': 200})
        return [item for item in data.get('items', []) if isinstance(item, dict)]

    def character(self, user_id, character_ref, request_id):
        return self.call('characters', 'GET', '/api/v1/characters/' + character_ref.split('/')[-1], user_id, request_id)

    def attach(self, user_id, character, campaign_id, request_id):
        from uuid import uuid4
        return self.call('characters', 'PATCH', '/api/v1/characters/' + character['id'].split('/')[-1] + '/campaign',
                         user_id, request_id,
                         body={'campaign_ref': campaign_id, 'expected_version': character['version'],
                               'operation_id': str(uuid4())})

    def continuation(self, user_id, character, campaign_id, request_id):
        """Une fiche reste d'une seule histoire de campagne (rpg-characters) : pour jouer une fiche liée à une autre
        campagne, ou détachée d'une autre, on en ouvre la SUITE dans celle-ci (nouvelle fiche, même propriétaire)."""
        from uuid import uuid4
        created = self.call('characters', 'POST', '/api/v1/characters/' + character['id'].split('/')[-1] + '/continuations',
                            user_id, request_id, body={'campaign_ref': campaign_id, 'operation_id': str(uuid4()),
                                                       'expected_version': character['version']})
        return 'characters:' + created['id']

    def sheet_mode(self, campaign, request_id):
        """R-4 : « text » quand rpg-characters n'a pas la mécanique de l'édition. Pour une édition à mécanique, les règles
        doivent la fournir : un 404 là n'est pas « sans règles » mais une panne (503), comme toute autre erreur.
        « module » (YVE-505) : une autre édition dont le module de règles fournit la création de personnage ; rpg-characters
        calcule alors la fiche depuis ce module."""
        if campaign.edition_id not in MECHANICS_EDITIONS:
            # Gardé 5 min par édition : la place du joueur se relit souvent, le module ne change qu'au déploiement.
            cache = self.__dict__.setdefault('_module_modes', {})
            known = cache.get(campaign.edition_id)
            if known and monotonic() < known[0]:
                return known[1]
            found = self.call('rules', 'GET', '/api/v1/editions/' + campaign.edition_id + '/module/character_creation', None,
                              request_id, anonymous=True, accept=(404,))
            mode = 'module' if isinstance(found, dict) and found.get('data') else 'text'
            cache[campaign.edition_id] = (monotonic() + 300, mode)
            return mode
        self.call('rules', 'GET', '/api/v1/editions/' + campaign.edition_id, None, request_id, anonymous=True,
                  refuse=lambda status, raw: AccountError('dependency_unavailable', 503) if status == 404 else None)
        return 'rules'

    def create_pregen(self, user_id, campaign, pregen, request_id, mode='rules'):
        """Prêt-à-jouer : fiche complète créée par rpg-characters AU NOM du joueur (jeton du joueur : owner_sub = lui),
        initialisée (variante règles) ou en texte seul (R-4). Le portrait (R-5) suit par l'étape portrait de
        rpg-characters (``Games.seat``) : c'est elle qui associe l'image générée à la fiche. Variante règles : rpg-characters
        calcule les choix depuis le profil, équipement de départ compris, comme pour la démo (YVE-537)."""
        from uuid import uuid4
        body = {'name': pregen['name'], 'description': pregen.get('summary') or '', 'universe_ref': campaign.universe_ref,
                'campaign_ref': campaign.id, 'edition_id': campaign.edition_id, 'expected_version': 0,
                'operation_id': str(uuid4())}
        if mode == 'text':
            created = self.call('characters', 'POST', '/api/v1/characters', user_id, request_id,
                                body=body | {'text_sheet': pregen['text_sheet']})
            return 'characters:' + created['id']
        if mode == 'module':
            # rpg-characters choisit les options depuis le module ; ni catalogue 5e ni état de jeu 5e à initialiser.
            created = self.call('characters', 'POST', '/api/v1/characters/pregen', user_id, request_id,
                                body=body | {'build': pregen['module_build']})
            return 'characters:' + created['id']
        build = pregen['build']
        created = self.call('characters', 'POST', '/api/v1/characters/pregen', user_id, request_id, body=body | {'build': {
            'class_ref': 'class/' + build['cls'], 'species_ref': 'species/' + build['species'],
            'background_ref': 'background/' + build['background']}})
        self.call('characters', 'POST', '/api/v1/characters/' + created['id'].split('/')[-1] + '/state', user_id, request_id,
                  body={'kind': 'initialize', 'expected_version': created['version'], 'wear_armor': True,
                        'operation_id': str(uuid4())})
        return 'characters:' + created['id']
