"""Small, user-scoped form catalogues; upstream authority remains unchanged."""
import re
from typing import Literal
from urllib.parse import urlencode

from fastapi import Depends, Query, Request

from rpg_hub.core.accounts import AccountError
from rpg_hub.core.platform import universe_editions


def label(value, fallback):
    if isinstance(value, str) and value:
        return value[:200]
    if isinstance(value, dict):
        return next((value[key] for key in ('text', 'fr', 'en') if isinstance(value.get(key), str) and value[key]), fallback)[:200]
    return fallback


def register_choices(app):
    scoped = app.state.hub_scoped

    def read_page(service, path, actor, request):
        if actor.get('token_use') != 'user':
            raise AccountError('forbidden', 403)
        page = app.state.dependencies.read(service, path, actor, request.state.request_id)
        if (not isinstance(page, dict) or not isinstance(page.get('items'), list)
                or type(page.get('total')) is not int or page['total'] < 0):
            raise AccountError('dependency_unavailable', 503)
        return page

    @app.get('/api/v1/ui/universes')
    def universes(request: Request, lang: Literal['en', 'fr'] = 'fr',
                  limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                  actor=Depends(scoped('hub:read'))):
        query = urlencode({'lang': lang, 'limit': limit, 'offset': offset})
        page = read_page('codex', '/api/v1/universes?' + query, actor, request)
        items = []
        for row in page['items']:
            if (not isinstance(row, dict) or not isinstance(row.get('id'), str) or not re.fullmatch(r'universe/[a-z0-9]+(?:[_-][a-z0-9]+)*', row.get('id', ''))
                    or len(row['id']) > 128 or not isinstance(row.get('edition_id'), str)
                    or len(row['edition_id']) > 128 or not re.fullmatch(r'[a-z0-9]+(?:[._-][a-z0-9]+)*', row['edition_id'])):
                raise AccountError('dependency_unavailable', 503)
            items.append({'ref': 'codex:' + row['id'], 'label': label(row.get('name'), row['id'].split('/')[1]),
                          'edition_id': row['edition_id'], 'editions': universe_editions(row)})
        return {'items': items, 'total': page['total'], 'limit': limit, 'offset': offset}

    @app.get('/api/v1/ui/characters')
    def characters(request: Request,
                   campaign_ref: str = Query(pattern=r'^campaign/[a-z0-9]+(?:[_-][a-z0-9]+)*$', max_length=128),
                   lang: Literal['en', 'fr'] = 'fr', limit: int = Query(50, ge=1, le=200),
                   offset: int = Query(0, ge=0), actor=Depends(scoped('hub:read'))):
        campaign = app.state.campaigns.get(actor, campaign_ref)
        query = urlencode({'campaign_ref': campaign_ref, 'lang': lang, 'limit': limit, 'offset': offset})
        page = read_page('characters', '/api/v1/characters?' + query, actor, request)
        # A campaign assignment belongs to the player. Public projections of other
        # characters deliberately contain no owner and never become own choices.
        items = [{'ref': 'characters:' + row['id'], 'label': label(row.get('name'), 'Personnage')}
                 for row in page['items'] if isinstance(row, dict)
                 and isinstance(row.get('id'), str) and re.fullmatch(r'character/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', row.get('id', ''))
                 and row.get('owner_sub') == actor['sub'] and row.get('campaign_ref') == campaign_ref
                 and row.get('universe_ref') == campaign.universe_ref and row.get('edition_id') == campaign.edition_id]
        return {'items': items, 'total': page['total'], 'limit': limit, 'offset': offset}
