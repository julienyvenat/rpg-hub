"""Routes de la co-création d'univers (CDC « Créer un univers par chat », lot 1 : UC-4) et du partage d'univers (CDC
« Partage d'univers, monde partagé et co-création », lot 0 : PU-1, PU-3)."""
from typing import Literal
from uuid import UUID

from fastapi import Depends, Path, Query, Request, Response
from pydantic import Field

from rpg_hub.core.library import Library
from rpg_hub.core.universes import Universes
from rpg_hub.core.platform import text as text_value

SLUG = r'^[a-z0-9]+(?:[_-][a-z0-9]+)*$'
SCENARIO = r'^scenario/[a-z0-9]+(?:[_-][a-z0-9]+)*$'


def register_universes(app, accounts, settings, Input, mutation):
    universes = Universes(accounts, app.state.platform)
    app.state.library = Library(accounts, app.state.platform, universes)
    app.state.universes = universes
    app.state.issuer.universes = universes.claims
    platform = app.state.platform

    def current(request: Request):
        return accounts.authenticate(request.cookies.get(settings.cookie_name))[0]

    class Invitation(Input):
        token: str = Field(min_length=20, max_length=128)

    class InvitationRole(Input):
        role: Literal['co_creator', 'contributor'] = 'co_creator'

    class Sharing(Input):
        level: Literal['private', 'people', 'public']
        scenario_id: str | None = Field(default=None, pattern=SCENARIO, max_length=128)
        # PU-23 : « ce contenu est à moi ou libre de droits », exigé pour passer en `public`.
        rights_declaration: bool = False

    class ShareLink(Input):
        scenario_id: str | None = Field(default=None, pattern=SCENARIO, max_length=128)

    @app.get('/api/v1/me/universes')
    def mine(request: Request, user=Depends(current)):
        """Univers créés par le membre (lus dans le codex) et univers dont il est co-créateur."""
        data = platform.call('codex', 'GET', '/api/v1/universes', user.id, request.state.request_id,
                             params={'lang': 'fr', 'limit': 200})
        owned = [{'universe_id': u['id'], 'name': text_value(u.get('name')) or u['id']}
                 for u in data.get('items', []) if isinstance(u, dict) and u.get('owner_sub') == user.id
                 and str(u.get('id', '')).startswith('universe/')]
        return {'owned': owned, 'co_created': universes.mine(user)['items']}

    @app.post('/api/v1/universes/{slug}/invitations', status_code=201)
    def invite(request: Request, response: Response, body: InvitationRole | None = None,
               slug: str = Path(pattern=SLUG, max_length=100), user=Depends(mutation)):
        response.headers['Cache-Control'] = 'no-store'
        return universes.invite(user, 'universe/'+slug, request.state.request_id, (body or InvitationRole()).role)

    @app.post('/api/v1/universe-invitations/accept')
    def accept(body: Invitation, request: Request, user=Depends(mutation)):
        return universes.accept(user, body.token, request.state.request_id)

    @app.get('/api/v1/universes/{slug}/co-creators')
    def co_creators(request: Request, slug: str = Path(pattern=SLUG, max_length=100), user=Depends(current)):
        return universes.co_creators(user, 'universe/'+slug, request.state.request_id)

    @app.get('/api/v1/universes/{slug}/credits')
    def credits(request: Request, slug: str = Path(pattern=SLUG, max_length=100), user=Depends(current)):
        return universes.credits(user, 'universe/'+slug, request.state.request_id)

    @app.delete('/api/v1/universes/{slug}/co-creators/{ident}')
    def remove(request: Request, ident: UUID, slug: str = Path(pattern=SLUG, max_length=100), user=Depends(mutation)):
        universes.remove(user, 'universe/'+slug, 'user/'+str(ident), request.state.request_id)
        return {'status': 'ok'}

    @app.get('/api/v1/universes/{slug}/sharing')
    def sharing(request: Request, slug: str = Path(pattern=SLUG, max_length=100), user=Depends(current)):
        return universes.sharing(user, 'universe/'+slug, request.state.request_id)

    @app.put('/api/v1/universes/{slug}/sharing')
    def set_sharing(body: Sharing, request: Request, slug: str = Path(pattern=SLUG, max_length=100),
                    user=Depends(mutation)):
        return universes.set_sharing(user, 'universe/'+slug, body.level, body.scenario_id, request.state.request_id,
                                    body.rights_declaration)

    @app.post('/api/v1/universes/{slug}/share-links', status_code=201)
    def share_link(body: ShareLink, request: Request, response: Response, slug: str = Path(pattern=SLUG, max_length=100),
                   user=Depends(mutation)):
        response.headers['Cache-Control'] = 'no-store'
        return universes.share_link(user, 'universe/'+slug, body.scenario_id, request.state.request_id)

    @app.post('/api/v1/share-links/accept')
    def accept_share(body: Invitation, request: Request, user=Depends(mutation)):
        return universes.accept_share(user, body.token, request.state.request_id)

    @app.delete('/api/v1/universes/{slug}/sharing/recipients/{ident}')
    def remove_recipient(request: Request, ident: UUID, slug: str = Path(pattern=SLUG, max_length=100),
                         scenario_id: str | None = Query(default=None, pattern=SCENARIO, max_length=128),
                         user=Depends(mutation)):
        universes.remove_recipient(user, 'universe/'+slug, 'user/'+str(ident), scenario_id, request.state.request_id)
        return {'status': 'ok'}

    @app.get('/api/v1/identity/universe-check')
    def check(subject: str = Query(pattern=r'^(user|service)/[a-z0-9]+(?:[_-][a-z0-9]+)*$', max_length=128),
              universe_id: str = Query(pattern=r'^universe/[a-z0-9]+(?:[_-][a-z0-9]+)*$', max_length=128),
              actor=Depends(app.state.hub_scoped('hub:membership'))):
        return universes.check(actor, subject, universe_id)
