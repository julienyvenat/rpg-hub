"""Orchestration « Lancer une partie » (P-2, OT-1) : appels sortants du hub vers codex, characters, rules et table.

Mêmes règles que `Dependencies` : origines fixes, aucune redirection ni proxy ambiant, réponses bornées. Chaque appel
porte un jeton utilisateur neuf, émis par le hub pour l'acteur de la requête en cours et pour l'audience du service
appelé (jamais le jeton du hub). Les erreurs amont deviennent `dependency_unavailable` (503) ou, pour un refus
explicite, `dependency_refused` (409) : le salon de l'hôte les affiche et propose « Réessayer ».
"""
import json
import os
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
CODEX_GRANTS = {'service/table': ['read', 'write'], 'service/gm-agents': ['read'], 'service/characters': ['read']}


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


class Platform:
    def __init__(self, issuer, settings, *, transport=None):
        self.issuer, self.settings, self.transport = issuer, settings, transport
        self.origins = {name: origin(name, settings) for name in ('rules', 'codex', 'characters', 'table')}
        self.mechanics_version = os.environ.get('HUB_MECHANICS_VERSION', '1.2.0')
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
    def call(self, service, method, path, user_id, request_id, *, body=None, params=None, anonymous=False, accept=()):
        """`accept` : statuts d'erreur attendus, rendus comme `None` au lieu d'une erreur (fiche déjà là, univers absent)."""
        headers = {'X-Request-ID': request_id, 'Accept': 'application/json'}
        if not anonymous:
            headers['Authorization'] = 'Bearer ' + self.token(user_id, service)
        try:
            with httpx.Client(timeout=httpx.Timeout(5, read=40 if service == 'table' else 10), follow_redirects=False,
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
    def universes(self, user_id, request_id):
        data = self.call('codex', 'GET', '/api/v1/universes', user_id, request_id, params={'lang': 'fr', 'limit': 200})
        return [{'id': 'codex:' + u['id'], 'name': text(u.get('name')) or u['id'], 'edition_id': u.get('edition_id')}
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

    # ---- table ----
    def prepare(self, user_id, session_id, lang, request_id, settings=None):
        body = {'lang': lang} | ({'settings': settings} if settings else {})
        return self.call('table', 'POST', '/api/v1/sessions/' + session_id.removeprefix('session/') + '/prepare',
                         user_id, request_id, body=body)

    def preparation(self, user_id, session_id, request_id):
        return self.call('table', 'GET', '/api/v1/sessions/' + session_id.removeprefix('session/') + '/prepare',
                         user_id, request_id)

    # ---- démo (CDC Parcours, lot 4) ----
    def demo_package(self, user_id, request_id):
        return self.call('codex', 'GET', '/api/v1/demo', user_id, request_id)

    def seed_demo(self, user_id, slug, package, request_id):
        """Univers de démo du MJ de la démo et ses fiches, depuis le paquet du codex (idempotent, comme `preprod seed`)."""
        universe = 'universe/' + slug
        if self.call('codex', 'GET', '/api/v1/universes/' + slug, user_id, request_id, accept=(404,)) is None:
            self.call('codex', 'POST', '/api/v1/universes', user_id, request_id, body={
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
                  request_id, body={'kind': 'initialize', 'expected_version': created['version'],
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

    def create_pregen(self, user_id, campaign, archetype, request_id):
        """Prêt-à-jouer : fiche complète, créée par le service characters au nom du joueur, puis initialisée."""
        from uuid import uuid4
        from .pregens import choices
        snapshot = self.call('rules', 'GET', f'/api/v1/editions/{campaign.edition_id}/character-mechanics', user_id,
                             request_id, params={'lang': 'en', 'version': self.mechanics_version}, anonymous=True)
        created = self.call('characters', 'POST', '/api/v1/characters', user_id, request_id, body={
            'name': archetype['name'], 'universe_ref': campaign.universe_ref, 'campaign_ref': campaign.id,
            'edition_id': campaign.edition_id, 'expected_version': 0, 'operation_id': str(uuid4()),
            'choices': choices({'data': snapshot} if 'mechanics' in snapshot else snapshot, **archetype['build'])})
        self.call('characters', 'POST', '/api/v1/characters/' + created['id'].split('/')[-1] + '/state', user_id,
                  request_id, body={
            'kind': 'initialize', 'expected_version': created['version'], 'operation_id': str(uuid4())})
        return 'characters:' + created['id']
