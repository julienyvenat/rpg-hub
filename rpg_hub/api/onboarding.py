"""Routes de l'assistant « Préparer ta première partie » (parcours, lot 3, PRS-1 à PRS-5)."""
from typing import Literal

from fastapi import Depends, Request
from pydantic import Field, StrictBool, StrictInt

from rpg_hub.core.accounts import AccountError
from rpg_hub.core.onboarding import Onboarding
from .games import EDITION, SCENARIO, UNIVERSE


def register_onboarding(app, accounts, settings, Input):
    scoped = app.state.hub_scoped
    onboarding = Onboarding(accounts, app.state.games, app.state.platform, settings)
    app.state.onboarding = onboarding

    class Scenario(Input):
        id: str = Field(pattern=SCENARIO, max_length=160)
        name: str = Field(min_length=1, max_length=200)

    class AiChoice(Input):
        mode: Literal['claude_subscription', 'claude_api', 'openrouter']
        model: str | None = Field(default=None, max_length=120)

    class Choices(Input):
        """Étape affichée et choix déjà faits ; tout est facultatif, l'assistant enregistre au fil des étapes."""
        step: Literal['universe', 'gm', 'invites'] | None = None
        universe_source: Literal['demo', 'existing'] | None = None
        universe_ref: str | None = Field(default=None, pattern=UNIVERSE, max_length=128)
        edition_id: str | None = Field(default=None, pattern=EDITION, max_length=128)
        scenario: Scenario | None = None
        gm_type: Literal['human', 'ai'] | None = None
        ai: AiChoice | None = None
        expected_players: StrictInt | None = Field(default=None, ge=1, le=12)

    class Game(Input):
        lang: Literal['en', 'fr'] = 'fr'

    class Launch(Input):
        anyway: StrictBool = False

    def shown(view):
        """Le salon porte le lien d'invitation, le QR et la barre de progression."""
        if view['game'] is not None:
            app.state.game_links(view['game'])
        return view

    @app.get('/api/v1/onboarding')
    def read(request: Request, actor=Depends(scoped('hub:read'))):
        return shown(onboarding.view(actor, request.state.request_id))

    @app.post('/api/v1/onboarding')
    def start(request: Request, actor=Depends(scoped('hub:write', True))):
        if actor['token_use'] != 'user':
            raise AccountError('forbidden', 403)
        onboarding.start(actor['sub'])
        return shown(onboarding.view(actor, request.state.request_id))

    @app.put('/api/v1/onboarding')
    def save(body: Choices, request: Request, actor=Depends(scoped('hub:write', True))):
        changes = body.model_dump(exclude_none=True)
        return shown(onboarding.save(actor, request.state.request_id, changes))

    @app.post('/api/v1/onboarding/game')
    def create_game(request: Request, body: Game | None = None, actor=Depends(scoped('hub:write', True))):
        return shown(onboarding.create_game(actor, request.state.request_id, (body or Game()).lang))

    @app.post('/api/v1/onboarding/launch')
    def launch(request: Request, body: Launch | None = None, actor=Depends(scoped('hub:state', True))):
        return shown(onboarding.launch(actor, request.state.request_id, (body or Launch()).anyway))

    @app.post('/api/v1/onboarding/dismiss')
    def dismiss(actor=Depends(scoped('hub:write', True))):
        onboarding.dismiss(actor)
        return {'status': 'dismissed'}
