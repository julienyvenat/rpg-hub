"""Routes « Lancer une partie » (P-1 à P-4, OT-1, OT-4) et « Rejoindre » (R-1)."""
import io
import re
from typing import Literal
from uuid import UUID

from fastapi import Depends, Request
from fastapi.responses import Response
from pydantic import Field, StrictBool, StrictInt

from rpg_hub.core.accounts import AccountError
from rpg_hub.core.games import Games
from rpg_hub.core.platform import Platform
from rpg_hub.core.references import CHARACTER_PATTERN

UNIVERSE = r'^codex:universe/[a-z0-9]+(?:[_-][a-z0-9]+)*$'
SCENARIO = r'^codex:scenario/[a-z0-9]+(?:[_-][a-z0-9]+)*$'
EDITION = r'^[a-z0-9]+(?:[_.-][a-z0-9]+)*$'


def register_games(app, accounts, settings, Input, platform=None):
    scoped = app.state.hub_scoped
    platform = platform or Platform(app.state.issuer, settings)
    games = Games(accounts, app.state.campaigns, app.state.sessions, platform, app.state.dependencies)
    app.state.games, app.state.platform = games, platform

    class Scenario(Input):
        id: str = Field(pattern=SCENARIO, max_length=160)
        name: str = Field(min_length=1, max_length=200)

    class Launch(Input):
        """Les 4 étapes : univers, scénario, MJ humain ou IA, joueurs."""
        universe_ref: str = Field(pattern=UNIVERSE, max_length=128)
        edition_id: str = Field(pattern=EDITION, max_length=128)
        scenario: Scenario | None = None
        gm_type: Literal['human', 'ai'] = 'ai'
        name: str | None = Field(default=None, max_length=200)
        expected_players: StrictInt = Field(default=4, ge=1, le=12)
        lang: Literal['en', 'fr'] = 'fr'

    class Join(Input):
        token: str = Field(min_length=16, max_length=128)

    class Seat(Input):
        character_ref: str | None = Field(default=None, pattern=CHARACTER_PATTERN, max_length=128)
        pregen: str | None = Field(default=None, pattern=r'^[a-z-]{1,40}$')
        private_audio: StrictBool = False

    def session_ref(ident):
        return 'session/' + str(ident)

    def links(view):
        token = view.pop('join_token')
        view['join_url'] = settings.origin + '/join/' + token
        view['qr_url'] = '/api/v1/games/' + view['session_id'].removeprefix('session/') + '/qr.svg'
        view['table_url'] = (platform.origins['table'] + '/sessions/' + view['session_id'].removeprefix('session/')
                             if view['state'] == 'running' else None)
        return view

    @app.get('/api/v1/games/universes')
    def universes(request: Request, actor=Depends(scoped('hub:read'))):
        return {'items': platform.universes(actor['sub'], request.state.request_id)}

    @app.get('/api/v1/games/scenarios')
    def scenarios(request: Request, universe_ref: str, actor=Depends(scoped('hub:read'))):
        if not re.fullmatch(UNIVERSE[1:-1], universe_ref):
            raise AccountError('invalid_reference', 422)
        return {'items': platform.scenarios(actor['sub'], universe_ref, request.state.request_id)}

    @app.post('/api/v1/games', status_code=201)
    def launch(body: Launch, request: Request, actor=Depends(scoped('hub:write', True))):
        scenario = body.scenario.model_dump() if body.scenario else None
        name = (body.name or '').strip() or (scenario['name'] if scenario else 'Nouvelle partie')
        session_id = games.create(actor, universe_ref=body.universe_ref, edition_id=body.edition_id,
            scenario=scenario, gm_type=body.gm_type, names={body.lang: name},
            expected_players=body.expected_players, lang=body.lang, request_id=request.state.request_id)
        return links(games.lobby(actor, session_id))

    @app.get('/api/v1/games/{ident}')
    def lobby(ident: UUID, request: Request, actor=Depends(scoped('hub:read'))):
        games.refresh(actor, session_ref(ident), request.state.request_id)
        return links(games.lobby(actor, session_ref(ident)))

    @app.post('/api/v1/games/{ident}/start')
    def start(ident: UUID, request: Request, actor=Depends(scoped('hub:state', True))):
        games.start(actor, session_ref(ident), request.state.request_id)
        return links(games.lobby(actor, session_ref(ident)))

    @app.post('/api/v1/games/{ident}/prepare')
    def retry(ident: UUID, request: Request, actor=Depends(scoped('hub:state', True))):
        """« Réessayer » (OT-4) : rejoue la préparation, qui ne refait que ce qui manque."""
        games.prepare(actor, session_ref(ident), request.state.request_id)
        return links(games.lobby(actor, session_ref(ident)))

    @app.get('/api/v1/games/{ident}/qr.svg', include_in_schema=False)
    def qr(ident: UUID, actor=Depends(scoped('hub:read'))):
        import segno
        view = links(games.lobby(actor, session_ref(ident)))
        buffer = io.BytesIO()
        segno.make(view['join_url'], error='m').save(buffer, kind='svg', scale=6, border=2, dark='#111827',
                                                     light='#ffffff', xmldecl=False, svgns=True, title='QR du lien')
        return Response(buffer.getvalue(), media_type='image/svg+xml',
                        headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})

    @app.post('/api/v1/join')
    def join(body: Join, actor=Depends(scoped('hub:write', True))):
        return {'session_id': games.join(actor, body.token)}

    @app.get('/api/v1/games/{ident}/seat')
    def seat_view(ident: UUID, request: Request, actor=Depends(scoped('hub:read'))):
        return with_table(games.player_view(actor, session_ref(ident), request.state.request_id))

    @app.put('/api/v1/games/{ident}/seat')
    def seat(ident: UUID, body: Seat, request: Request, actor=Depends(scoped('hub:state', True))):
        if (body.character_ref is None) == (body.pregen is None):
            raise AccountError('invalid_character', 422)
        return with_table(games.seat(actor, session_ref(ident), character_ref=body.character_ref, pregen=body.pregen,
                                     private_audio=body.private_audio, request_id=request.state.request_id))

    def with_table(view):
        view['table_url'] = (platform.origins['table'] + '/sessions/' + view['session_id'].removeprefix('session/')
                             if view['state'] == 'running' else None)
        return view
