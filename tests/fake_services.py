"""Codex, characters, rules et table simulés au niveau HTTP (httpx.MockTransport), pour le vrai `Platform` du hub.

Partagé par les tests (« Rejoindre », télé) et le serveur des tests navigateur (frontend/tests/server.py). Chaque appel
authentifié est vérifié (jeton utilisateur du hub, bonne audience) et la fiche créée appartient au `sub` du jeton,
comme dans rpg-characters : c'est ce qui rend « au nom du joueur » vérifiable.
"""
import json
from uuid import uuid4

import httpx

from rpg_hub.identity.claims import verify_token

RULES_EDITION, TEXT_EDITION = 'dnd5e-srd-5.2.1', 'songe-libre'
MODULE_EDITION = 'sf2e-player-core'  # le module de règles fournit la création de personnage (YVE-505)
ABILITIES = ['strength', 'dexterity', 'constitution', 'intelligence', 'wisdom', 'charisma']


def mechanics():
    """Le plus petit instantané de création que `pregens.choices` sait lire (guerrier nain soldat, magicien humain sage)."""
    plain = {'skills': {'options': ['skill/athletics', 'skill/perception', 'skill/arcana'], 'count': 2}, 'choices': {},
             'spells': {}, 'equipment': {'A': [], 'B': []}}
    return {'mechanics': {'rules': {'abilities': ABILITIES, 'standard_array': [15, 14, 13, 12, 10, 8], 'creation': {
        'classes': {'class/fighter': plain, 'class/wizard': plain},
        'backgrounds': {key: {'feat': {'ref': 'feat/alert'}, 'skills': ['skill/history'], 'ability_options': ABILITIES[:3],
                              'choices': {}} for key in ('background/soldier', 'background/sage')},
        'species': {key: {'choices': {}, 'sizes': ['medium']} for key in ('species/dwarf', 'species/human')},
        'feats': {'feat/alert': {'choices': {}}}, 'skills': {'skill/athletics': {}, 'skill/history': {}},
        'languages': {'choose': {'options': ['language/dwarvish', 'language/elvish', 'language/giant']}}}}}}


def pregens():
    return [{'id': 'ysolde', 'name': {'text': 'Ysolde', 'content_lang': 'fr'},
             'summary': {'text': 'Garde du phare, ne recule jamais.', 'content_lang': 'fr'},
             'class_ref': 'class/fighter', 'species_ref': 'species/dwarf', 'background_ref': 'background/soldier',
             'portrait_prompt': 'Naine en armure, lanterne à la main', 'portrait_asset': 'media:asset/' + str(uuid4())},
            {'id': 'conteuse', 'name': {'text': 'Mira'}, 'summary': {'text': 'Conteuse des songes.'},
             'text_sheet': {'text': 'Mira, conteuse. Atouts : mémoire, charme.'}}]


def module_pregens():
    return [{'id': 'mecanicienne', 'name': {'text': 'Nadia Orsel'}, 'summary': {'text': 'Mécanicienne de bord.'},
             'class_ref': 'class/operative', 'ancestry_ref': 'ancestry/human', 'background_ref': 'background/bounty-hunter',
             'text_sheet': {'text': 'Mécanicienne de bord.'}},
            {'id': 'texte', 'name': {'text': 'Sans profil'}, 'text_sheet': {'text': 'Fiche libre.'}}]


def envelope(code):
    """Format d'erreur de rpg-table."""
    return {'error': {'code': code, 'message': 'Request failed', 'details': []}, 'request_id': str(uuid4())}


class FakeServices:
    def __init__(self, issuer, origin):
        self.issuer, self.origin = issuer, origin
        self.calls, self.sheets, self.pairings, self.failures, self.bound = [], {}, {}, {}, {}
        self.history, self.scenario_langs, self.initialized = {}, [], {}  # fiche -> campagnes quittées (rpg-characters : une seule histoire de campagne par fiche)
        self.universes = {'demo': {'id': 'universe/demo', 'name': {'text': 'Monde de démonstration'},
                                   'edition_id': RULES_EDITION},
                          'songe': {'id': 'universe/songe', 'name': {'text': 'Le Songe'}, 'edition_id': TEXT_EDITION},
                          'kepler': {'id': 'universe/kepler', 'name': {'text': 'Station Kepler'}, 'edition_id': MODULE_EDITION}}
        self.scenarios = {'demo': {'crypte': pregens(), 'vide': []}, 'songe': {'reve': pregens()},
                          'kepler': {'panne': module_pregens()}}
        self.editions = {RULES_EDITION, MODULE_EDITION}
        self.tv_codes = {'4F7K2M', 'Q9TV3P'}
        self.down, self.portrait_fails = set(), False
        self.transport = httpx.MockTransport(self.handle)

    def claims(self, request, service):
        return verify_token(request.headers['Authorization'].removeprefix('Bearer '), self.issuer.jwks(),
                            issuer=self.origin, audience='rpg-' + service, development=self.origin.startswith('http:'))

    def handle(self, request):
        service = request.url.host.split('.')[0]
        body = json.loads(request.content) if request.content else None
        claims = self.claims(request, service) if service != 'rules' else {}
        self.calls.append((service, request.method, request.url.path, body, claims.get('sub')))
        if service in self.down:
            return httpx.Response(503)
        if service == 'rules':
            assert 'Authorization' not in request.headers
            return self.rules(request.url.path)
        assert claims['token_use'] == 'user' and request.headers.get('X-Request-ID')
        return getattr(self, service)(request, claims, body, request.url.path.removeprefix('/api/v1/').split('/'))

    def rules(self, path):
        parts = path.removeprefix('/api/v1/editions/').split('/')
        if parts[0] not in self.editions:
            return httpx.Response(404, json={'error': {'code': 'not_found'}})
        if parts[1:] == ['module', 'character_creation']:
            if parts[0] != MODULE_EDITION:
                return httpx.Response(404, json={'error': {'code': 'not_found'}})
            return httpx.Response(200, json={'data': {'facet': 'character_creation', 'data': {'level': 1}}})
        return httpx.Response(200, json={'data': mechanics() if parts[1:] == ['character-mechanics'] else {'id': parts[0]}})

    def codex(self, request, claims, body, parts):
        if parts == ['universes']:
            return httpx.Response(200, json={'items': list(self.universes.values()), 'total': len(self.universes)})
        universe = self.universes.get(parts[1]) if len(parts) > 1 else None
        if universe is None:
            return httpx.Response(404)
        if len(parts) == 2:
            return httpx.Response(200, json=universe)
        if parts[2] in ('campaigns', 'service-grants'):
            self.bound[body['campaign_ref']] = 'codex:' + universe['id']
            return httpx.Response(201, json={})
        scenarios = self.scenarios.get(parts[1], {})
        if parts[2:] == ['entities']:
            items = [{'id': 'scenario/' + slug, 'type': 'scenario', 'name': {'text': slug.capitalize()},
                      'data': {'summary': {'text': 'Une nuit.'}}} for slug in scenarios]
            return httpx.Response(200, json={'items': items, 'total': len(items)})
        if parts[2:4] == ['entities', 'scenario'] and len(parts) == 5 and parts[4] in scenarios:
            assert request.url.params['campaign_ref'].startswith('campaign/')
            self.scenario_langs.append(request.url.params['lang'])
            return httpx.Response(200, json={'id': 'scenario/' + parts[4], 'type': 'scenario',
                                             'data': {'pregens': scenarios[parts[4]]}})
        return httpx.Response(404)

    def characters(self, request, claims, body, parts):
        owner = claims['sub']
        if parts == ['characters'] and request.method == 'GET':
            items = [s for s in self.sheets.values() if s['owner_sub'] == owner]
            return httpx.Response(200, json={'items': items, 'total': len(items)})
        if parts == ['characters', 'pregen'] and request.method == 'POST':  # rpg-characters choisit depuis le profil
            profile = {'module_choices': {'class_ref', 'ancestry_ref', 'background_ref', 'heritage_ref'},
                       'creation': {'class_ref', 'species_ref', 'background_ref'}}
            kind = 'module_choices' if body['edition_id'] == MODULE_EDITION else 'creation'
            if body['edition_id'] not in (MODULE_EDITION, RULES_EDITION) or set(body['build']) - profile[kind] \
                    or body.get('campaign_ref') not in claims['campaigns']:
                return httpx.Response(422)
            ident = 'character/' + str(uuid4())
            self.sheets[ident.split('/')[1]] = {
                'id': ident, 'name': body['name'], 'description': body.get('description'), 'owner_sub': owner,
                'version': 1, 'edition_id': body['edition_id'], 'universe_ref': body['universe_ref'],
                'campaign_ref': body['campaign_ref'], 'sheet_mode': 'rules', 'data': {kind: body['build']}}
            return httpx.Response(201, json=self.sheets[ident.split('/')[1]])
        if parts == ['characters'] and request.method == 'POST':
            text = body['edition_id'] != RULES_EDITION
            if text != ('text_sheet' in body) or text == ('choices' in body) or body.get('campaign_ref') not in claims['campaigns']:
                return httpx.Response(422)
            ident = 'character/' + str(uuid4())
            self.sheets[ident.split('/')[1]] = {
                'id': ident, 'name': body['name'], 'description': body.get('description'), 'owner_sub': owner,
                'version': 1, 'edition_id': body['edition_id'], 'universe_ref': body['universe_ref'],
                'campaign_ref': body['campaign_ref'], 'sheet_mode': 'text' if text else 'rules',
                'data': {'text_sheet': body['text_sheet']} if text else {'choices': body['choices']}}
            return httpx.Response(201, json=self.sheets[ident.split('/')[1]])
        sheet = self.sheets.get(parts[1]) if len(parts) > 1 else None
        if sheet is None or sheet['owner_sub'] != owner:
            return httpx.Response(404)
        if len(parts) == 2:
            return httpx.Response(200, json=sheet)
        if parts[2] == 'authority':  # métadonnées d'autorisation, sans la fiche calculée (YVE-512)
            return httpx.Response(200, json={k: sheet[k] for k in ('id', 'owner_sub', 'campaign_ref', 'edition_id',
                                                                    'universe_ref', 'name', 'version')})
        if parts[2] == 'campaign':  # comme rpg-characters : la fiche prend aussi l'univers de la campagne
            if sheet['campaign_ref'] is not None or self.history.get(sheet['id'], {body['campaign_ref']}) != {body['campaign_ref']}:
                return httpx.Response(409)
            if sheet['universe_ref'] not in (None, self.bound[body['campaign_ref']]):
                return httpx.Response(422)
            sheet.update(campaign_ref=body['campaign_ref'], universe_ref=self.bound[body['campaign_ref']])
            return httpx.Response(200, json=sheet)
        if parts[2] == 'continuations':
            target, source = body['campaign_ref'], 'characters:' + sheet['id']
            if body['expected_version'] != sheet['version'] or target not in claims['campaigns'] or any(
                    s.get('continued_from') == source and s['campaign_ref'] == target for s in self.sheets.values()):
                return httpx.Response(409)
            if sheet['universe_ref'] not in (None, self.bound.get(target)):
                return httpx.Response(422)
            ident = 'character/' + str(uuid4())
            self.sheets[ident.split('/')[1]] = {**sheet, 'id': ident, 'version': 1, 'campaign_ref': target,
                                                 'universe_ref': self.bound[target], 'continued_from': source,
                                                 'portrait_asset': None}
            return httpx.Response(201, json=self.sheets[ident.split('/')[1]])
        if parts[2] == 'state':
            self.initialized[sheet['id']] = body
            return httpx.Response(409 if sheet['sheet_mode'] == 'text' else 200, json={})
        if parts[2] == 'portrait-jobs':
            return httpx.Response(503 if self.portrait_fails else 202, json={'id': 'job/' + str(uuid4())})
        return httpx.Response(404)

    def detach(self, ident):
        """La campagne se détache de la fiche (fin de campagne) ; rpg-characters en garde l'histoire."""
        sheet = self.sheets[ident.split('/')[-1]]
        self.history.setdefault(sheet['id'], set()).add(sheet['campaign_ref'])
        sheet['campaign_ref'] = None

    def table(self, request, claims, body, parts):
        session = parts[1]
        if parts[2] == 'prepare':
            return httpx.Response(200, json={'status': 'pending', 'table_ready': True, 'ai_gm': 'waiting_start',
                                             'error_code': None, 'tv_url': 'https://table.jdr.yvenat.eu/tv', 'roster': []})
        pairings = self.pairings.setdefault(session, {})
        if request.method == 'GET':
            return httpx.Response(200, json={'items': list(pairings.values())})
        if request.method == 'DELETE':
            return httpx.Response(204) if pairings.pop(parts[3], None) else httpx.Response(404, json=envelope('not_found'))
        code = body['code'].replace(' ', '').upper()
        if self.failures.get(session, 0) >= 10:
            return httpx.Response(429, headers={'Retry-After': '1'}, json=envelope('rate_limited'))
        if code not in self.tv_codes:
            self.failures[session] = self.failures.get(session, 0) + 1
            return httpx.Response(404, json=envelope('tv_code_unknown'))
        self.tv_codes.discard(code)
        ident = str(uuid4())
        pairings[ident] = {'id': ident, 'paired_at': '2026-11-27T20:00:00Z', 'last_seen_at': None}
        return httpx.Response(201, json=pairings[ident])
