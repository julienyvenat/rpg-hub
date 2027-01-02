"""Routes « Lancer une partie » (P-1 à P-5, OT-1, OT-4) et « Rejoindre » (R-1 à R-5)."""
import io
import re
from typing import Literal
from uuid import UUID

from fastapi import Depends, Query, Request
from fastapi.responses import Response
from pydantic import Field, StrictBool, StrictInt

from rpg_hub.core.accounts import AccountError
from rpg_hub.core.demo import Demo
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
    games = Games(accounts, app.state.campaigns, app.state.sessions, platform, app.state.dependencies,
                  app.state.providers)
    app.state.games, app.state.platform = games, platform
    app.state.sessions.before_start = games.single_active
    app.state.sessions.after_close = lambda actor, ident, rid: platform.end(actor['sub'], ident, rid)
    demo = app.state.demo = Demo(accounts, games, platform)

    class Substitute(Input):
        user_id: str | None = Field(pattern=r'^user/[0-9a-f-]{36}$')

    class Scenario(Input):
        id: str = Field(pattern=SCENARIO, max_length=160)
        name: str = Field(min_length=1, max_length=200)

    class AiChoice(Input):
        """FIP-1, FIP-5 : abonnement Claude d'un membre, clé Claude API ou clé OpenRouter, et le modèle."""
        mode: Literal['claude_subscription', 'claude_api', 'openrouter']
        model: str | None = Field(default=None, max_length=120)

    class Relay(AiChoice):
        user_id: str = Field(pattern=r'^user/[0-9a-f-]{36}$')

    class AiConfig(AiChoice):
        provider_id: str | None = Field(default=None, pattern=r'^user/[0-9a-f-]{36}$')
        fallback: list[Relay] = Field(default_factory=list, max_length=4)

    class Progression(Input):
        mode: Literal['xp', 'milestones'] = 'xp'
        absents_included: StrictBool = True
        hit_points: Literal['average', 'roll'] = 'average'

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
        # Réglages de la partie (H-7), modifiables ensuite depuis la console de l'hôte sur la table.
        return_delay_minutes: StrictInt = Field(default=15, ge=5, le=120)
        player_assistance: StrictBool = True
        # Fournisseurs d'IA (lot 1) : sans ce choix, le MJ IA garde le fournisseur configuré dans gm-agents (préprod).
        ai: AiChoice | None = None
        # Progression de la campagne (CDC XP et montée de niveau, XP-1).
        progression: Progression | None = None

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

    app.state.game_links = links

    def host_view(actor, session_id, request_id):
        """Le salon de l'hôte, avec les télés rattachées (lues sur la table ; vide si elle ne répond pas)."""
        view = links(games.lobby(actor, session_id))
        # ART-10 : la table d'une partie à MJ humain en pause se reprend depuis le salon.
        view['paused'] = games.host_paused(actor, session_id, request_id)
        return view | games.tvs(actor, session_id, request_id)

    @app.get('/api/v1/games')
    def hosted(role: Literal['host'], actor=Depends(scoped('hub:read'))):
        """Les parties non finies que l'on anime (`role=host`), pour rattacher la télé du QR (P-5)."""
        return {'items': games.hosted(actor)}

    @app.get('/api/v1/games/current')
    def current(request: Request, subject: str | None = Query(None, max_length=80), actor=Depends(scoped('hub:read'))):
        """Accès rapide (ART-2, ART-3) : les parties en cours du compte, avec « Reprendre » et le lien direct ;
        `subject` : réservé au jeton machine de la table (sélecteur de parties, ART-7)."""
        return {'items': games.current(actor, platform.origins['table'], subject=subject,
                                       request_id=request.state.request_id)}

    @app.post('/api/v1/games/{ident}/pause')
    def pause(ident: UUID, request: Request, actor=Depends(scoped('hub:state', True))):
        """ART-10 : mettre en pause la partie qu'un MJ humain mène déjà, pour en lancer une autre."""
        return games.pause(actor, session_ref(ident), request.state.request_id)

    @app.post('/api/v1/games/{ident}/resume')
    def resume(ident: UUID, request: Request, actor=Depends(scoped('hub:state', True))):
        return games.resume(actor, session_ref(ident), request.state.request_id)

    @app.get('/api/v1/games/ai-models')
    def ai_models(actor=Depends(scoped('hub:read'))):
        from rpg_hub.core.providers import MODELS
        return {'items': MODELS}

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
            universe_version=body.universe_version, ai=body.ai.model_dump() if body.ai else None,
            progression=body.progression.model_dump() if body.progression else None,
            settings={'return_delay_minutes': body.return_delay_minutes, 'assistance_all': body.player_assistance})
        return host_view(actor, session_id, request.state.request_id)

    def universe_theme(actor, campaign, request):
        """Accent et police de titres de l'univers de la partie (direction artistique, lot 6), pour un membre humain."""
        if actor.get('token_use') != 'user':
            return {'theme': None}
        return {'theme': platform.theme(actor['sub'], campaign.universe_ref, campaign.id, request.state.request_id)}

    @app.get('/api/v1/campaigns/{ident}/theme')
    def campaign_theme(ident: UUID, request: Request, actor=Depends(scoped('hub:read'))):
        return universe_theme(actor, app.state.campaigns.get(actor, 'campaign/' + str(ident)), request)

    @app.get('/api/v1/sessions/{ident}/theme')
    def session_theme(ident: UUID, request: Request, actor=Depends(scoped('hub:read'))):
        _, campaign, _ = app.state.sessions.get(actor, 'session/' + str(ident))
        return universe_theme(actor, campaign, request)

    @app.get('/api/v1/games/{ident}')
    def lobby(ident: UUID, request: Request, actor=Depends(scoped('hub:read'))):
        games.refresh(actor, session_ref(ident), request.state.request_id)
        return host_view(actor, session_ref(ident), request.state.request_id)

    @app.get('/api/v1/games/{ident}/limits-check')
    def limits_check(ident: UUID, actor=Depends(scoped('hub:read'))):
        """Avertissement anonyme à l'hôte (garde-fous GF-6) : dernier contrôle des thèmes du scénario."""
        return games.limits_check(actor, session_ref(ident))

    @app.post('/api/v1/games/{ident}/limits-check')
    def run_limits_check(ident: UUID, request: Request, actor=Depends(scoped('hub:read', True))):
        """Lance le contrôle (une fois par groupe) : thèmes du scénario qui heurtent la ligne d'un joueur, sans nom."""
        return games.run_limits_check(actor, session_ref(ident), request.state.request_id)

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
        """P-5, ES-5 : rattacher la télé qui affiche ce code à six caractères (casse, espaces et tirets indifférents, comme la table)."""
        code = re.sub(r'[^A-Za-z0-9]', '', body.code).upper()
        if not re.fullmatch(r'[A-Z0-9]{6}', code):
            raise AccountError('tv_code_unknown', 422)
        games.tv(actor, session_ref(ident), request.state.request_id, code=code)
        return host_view(actor, session_ref(ident), request.state.request_id)

    @app.delete('/api/v1/games/{ident}/tv/{tv_id}')
    def detach_tv(ident: UUID, tv_id: UUID, request: Request, actor=Depends(scoped('hub:state', True))):
        games.tv(actor, session_ref(ident), request.state.request_id, tv_id=str(tv_id))
        return host_view(actor, session_ref(ident), request.state.request_id)

    @app.put('/api/v1/games/{ident}/ai')
    def configure_ai(ident: UUID, body: AiConfig, request: Request, actor=Depends(scoped('hub:state', True))):
        games.configure_ai(actor, session_ref(ident), mode=body.mode, model=body.model, provider_id=body.provider_id,
                           fallback=[item.model_dump() for item in body.fallback])
        return host_view(actor, session_ref(ident), request.state.request_id)

    @app.put('/api/v1/games/{ident}/substitute')
    def substitute(ident: UUID, body: Substitute, request: Request, actor=Depends(scoped('hub:state', True))):
        """Remplaçant de l'hôte (messages d'erreur guidés, ME-15) : reçoit ses boutons quand il se déconnecte."""
        games.set_substitute(actor, session_ref(ident), body.user_id)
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

    # ---- démo en deux clics (CDC Parcours, lot 4) ----
    class DemoStart(Input):
        character: str = Field(pattern=r'^[a-z0-9]+(?:-[a-z0-9]+)*$', max_length=64)
        lang: Literal['fr', 'en'] = 'fr'

    @app.get('/api/v1/demo')
    def demo_page(request: Request, lang: Literal['fr', 'en'] = 'fr', actor=Depends(scoped('hub:read'))):
        return demo.page(actor, lang, request.state.request_id)

    @app.post('/api/v1/demo', status_code=201)
    def demo_start(body: DemoStart, request: Request, actor=Depends(scoped('hub:write', True))):
        session_id = demo.start(actor, body.character, body.lang, request.state.request_id)
        return with_table({'session_id': session_id, 'state': 'running'})
