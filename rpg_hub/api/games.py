"""Routes « Lancer une partie » (P-1 à P-5, OT-1, OT-4) et « Rejoindre » (R-1 à R-5)."""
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
from .campaigns import UNIVERSE_VERSION

UNIVERSE = r'^codex:universe/[a-z0-9]+(?:[_-][a-z0-9]+)*$'
SCENARIO = r'^codex:scenario/[a-z0-9]+(?:[_-][a-z0-9]+)*$'
EDITION = r'^[a-z0-9]+(?:[_.-][a-z0-9]+)*$'


def register_games(app, accounts, settings, Input, platform=None):
    scoped = app.state.hub_scoped
    platform = platform or Platform(app.state.issuer, settings)
    games = Games(accounts, app.state.campaigns, app.state.sessions, platform, app.state.dependencies, settings.origin)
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
        # Point de départ de l'univers de la campagne (MC-13) : la base, ou la version d'une campagne précédente.
        universe_version: str = Field(default='base', pattern=UNIVERSE_VERSION, max_length=128)

    class Join(Input):
        token: str = Field(min_length=16, max_length=128)

    class Seat(Input):
        character_ref: str | None = Field(default=None, pattern=CHARACTER_PATTERN, max_length=128)
        pregen: str | None = Field(default=None, pattern=r'^[a-z0-9]+(?:[_-][a-z0-9]+)*$', max_length=100)
        private_audio: StrictBool = False

    class Tv(Input):
        code: str = Field(min_length=1, max_length=16)

    def session_ref(ident):
        return 'session/' + str(ident)

    def links(view):
        token = view.pop('join_token')
        view['join_url'] = settings.origin + '/join/' + token
        view['qr_url'] = '/api/v1/games/' + view['session_id'].removeprefix('session/') + '/qr.svg'
        view['table_url'] = (platform.origins['table'] + '/sessions/' + view['session_id'].removeprefix('session/')
                             if view['state'] == 'running' else None)
        return view

    def host_view(actor, session_id, request_id):
        """Le salon de l'hôte, avec les télés rattachées (lues sur la table ; vide si elle ne répond pas)."""
        view = links(games.lobby(actor, session_id))
        return view | games.tvs(actor, session_id, request_id)

    @app.get('/api/v1/games')
    def hosted(role: Literal['host'], actor=Depends(scoped('hub:read'))):
        """Les parties non finies que l'on anime (`role=host`), pour rattacher la télé du QR (P-5)."""
        return {'items': games.hosted(actor)}

    @app.get('/api/v1/games/universes')
    def universes(request: Request, actor=Depends(scoped('hub:read'))):
        return {'items': platform.universes(actor['sub'], request.state.request_id)}

    @app.get('/api/v1/games/scenarios')
    def scenarios(request: Request, universe_ref: str, actor=Depends(scoped('hub:read'))):
        if not re.fullmatch(UNIVERSE[1:-1], universe_ref):
            raise AccountError('invalid_reference', 422)
        return {'items': platform.scenarios(actor['sub'], universe_ref, request.state.request_id)}

    @app.get('/api/v1/games/universe-versions')
    def universe_versions(universe_ref: str, edition_id: str | None = None, actor=Depends(scoped('hub:read'))):
        """Points de départ possibles de l'univers d'une nouvelle partie : la base, ou la version d'une campagne
        précédente du même univers que l'on mène (pour continuer avec les mêmes joueurs)."""
        if not re.fullmatch(UNIVERSE[1:-1], universe_ref) or edition_id is not None and not re.fullmatch(EDITION[1:-1], edition_id):
            raise AccountError('invalid_reference', 422)
        rows = app.state.campaigns.version_sources(actor, universe_ref, edition_id)
        return {'items': [{'id': 'base', 'name': None, 'kind': 'base'}] + [
            {'id': row.id, 'name': row.names.get('fr') or row.names.get('en'), 'kind': 'campaign'} for row in rows]}

    @app.post('/api/v1/games', status_code=201)
    def launch(body: Launch, request: Request, actor=Depends(scoped('hub:write', True))):
        scenario = body.scenario.model_dump() if body.scenario else None
        name = (body.name or '').strip() or (scenario['name'] if scenario else 'Nouvelle partie')
        session_id = games.create(actor, universe_ref=body.universe_ref, edition_id=body.edition_id,
            scenario=scenario, gm_type=body.gm_type, names={body.lang: name},
            expected_players=body.expected_players, lang=body.lang, request_id=request.state.request_id,
            universe_version=body.universe_version)
        return host_view(actor, session_id, request.state.request_id)

    @app.get('/api/v1/games/{ident}')
    def lobby(ident: UUID, request: Request, actor=Depends(scoped('hub:read'))):
        games.refresh(actor, session_ref(ident), request.state.request_id)
        return host_view(actor, session_ref(ident), request.state.request_id)

    @app.post('/api/v1/games/{ident}/start')
    def start(ident: UUID, request: Request, actor=Depends(scoped('hub:state', True))):
        games.start(actor, session_ref(ident), request.state.request_id)
        return host_view(actor, session_ref(ident), request.state.request_id)

    @app.post('/api/v1/games/{ident}/prepare')
    def retry(ident: UUID, request: Request, actor=Depends(scoped('hub:state', True))):
        """« Réessayer » (OT-4) : rejoue la préparation, qui ne refait que ce qui manque."""
        games.prepare(actor, session_ref(ident), request.state.request_id)
        return host_view(actor, session_ref(ident), request.state.request_id)

    @app.post('/api/v1/games/{ident}/tv')
    def pair_tv(ident: UUID, body: Tv, request: Request, actor=Depends(scoped('hub:state', True))):
        """P-5 : rattacher la télé qui affiche ce code (casse, espaces et tirets indifférents, comme la table)."""
        code = re.sub(r'[^A-Za-z0-9]', '', body.code).upper()
        if not re.fullmatch(r'[A-Z0-9]{4}', code):
            raise AccountError('tv_code_unknown', 422)
        games.tv(actor, session_ref(ident), request.state.request_id, code=code)
        return host_view(actor, session_ref(ident), request.state.request_id)

    @app.delete('/api/v1/games/{ident}/tv/{tv_id}')
    def detach_tv(ident: UUID, tv_id: UUID, request: Request, actor=Depends(scoped('hub:state', True))):
        games.tv(actor, session_ref(ident), request.state.request_id, tv_id=str(tv_id))
        return host_view(actor, session_ref(ident), request.state.request_id)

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
