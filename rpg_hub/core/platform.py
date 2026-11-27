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
# Services du codex autorisés à lire l'univers pour la campagne (lecture seule).
CODEX_READERS = ('service/table', 'service/gm-agents', 'service/characters')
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
                                    roles=[user.global_role], campaigns=campaigns)['access_token']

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
    def call(self, service, method, path, user_id, request_id, *, body=None, params=None, anonymous=False, refuse=None):
        """`refuse(status, raw)` traduit un refus amont précis (code TV inconnu…) avant le classement générique."""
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
        version d'une campagne précédente), et autorise table, MJ IA et fiches à la lire (idempotent côté codex)."""
        slug = universe_ref.split('/')[-1]
        self.call('codex', 'POST', f'/api/v1/universes/{slug}/campaigns', user_id, request_id,
                  body={'campaign_ref': campaign_id, 'version_from': version_from})
        for service_sub in CODEX_READERS:
            self.call('codex', 'POST', f'/api/v1/universes/{slug}/service-grants', user_id, request_id,
                      body={'service_sub': service_sub, 'campaign_ref': campaign_id, 'operations': ['read']})

    def scenario(self, user_id, campaign, scenario_ref, request_id, lang='fr'):
        """Le scénario de la partie, dans la version d'univers de SA campagne (MC-12), lu avec le jeton de l'hôte."""
        return self.call('codex', 'GET', '/api/v1/universes/' + campaign.universe_ref.split('/')[-1] + '/entities/scenario/'
                         + scenario_ref.split('/')[-1], user_id, request_id,
                         params={'lang': lang, 'campaign_ref': campaign.id})

    # ---- table ----
    def prepare(self, user_id, session_id, lang, request_id):
        return self.call('table', 'POST', '/api/v1/sessions/' + session_id.removeprefix('session/') + '/prepare',
                         user_id, request_id, body={'lang': lang})

    def preparation(self, user_id, session_id, request_id):
        return self.call('table', 'GET', '/api/v1/sessions/' + session_id.removeprefix('session/') + '/prepare',
                         user_id, request_id)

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
        doivent la fournir : un 404 là n'est pas « sans règles » mais une panne (503), comme toute autre erreur."""
        if campaign.edition_id not in MECHANICS_EDITIONS:
            return 'text'
        self.call('rules', 'GET', '/api/v1/editions/' + campaign.edition_id, None, request_id, anonymous=True,
                  refuse=lambda status, raw: AccountError('dependency_unavailable', 503) if status == 404 else None)
        return 'rules'

    def create_pregen(self, user_id, campaign, pregen, request_id, mode='rules'):
        """Prêt-à-jouer : fiche complète créée par rpg-characters AU NOM du joueur (jeton du joueur : owner_sub = lui),
        initialisée (variante règles) ou en texte seul (R-4), puis portrait demandé s'il a une consigne (R-5)."""
        from uuid import uuid4
        from .pregens import choices
        body = {'name': pregen['name'], 'description': pregen.get('summary') or '', 'universe_ref': campaign.universe_ref,
                'campaign_ref': campaign.id, 'edition_id': campaign.edition_id, 'expected_version': 0,
                'operation_id': str(uuid4())}
        if mode == 'text':
            body['text_sheet'] = pregen['text_sheet']
        else:
            snapshot = self.call('rules', 'GET', f'/api/v1/editions/{campaign.edition_id}/character-mechanics', user_id,
                                 request_id, params={'lang': 'en', 'version': self.mechanics_version}, anonymous=True)
            body['choices'] = choices({'data': snapshot} if 'mechanics' in snapshot else snapshot, **pregen['build'])
        created = self.call('characters', 'POST', '/api/v1/characters', user_id, request_id, body=body)
        ident = created['id'].split('/')[-1]
        if mode != 'text':
            self.call('characters', 'POST', '/api/v1/characters/' + ident + '/state', user_id, request_id, body={
                'kind': 'initialize', 'expected_version': created['version'], 'operation_id': str(uuid4())})
        if pregen.get('portrait_prompt'):
            try:  # Le portrait est un plus : son échec ne coûte pas le siège.
                self.call('characters', 'POST', '/api/v1/characters/' + ident + '/portrait-jobs', user_id, request_id,
                          body={'prompt': pregen['portrait_prompt']}, params={'lang': 'fr'})
            except AccountError:
                pass
        return 'characters:' + created['id']
