"""Routes « Mes fournisseurs d'IA » (lot 0), accords des membres désignés (lot 1), plafonds et coûts (lot 2).

Clés : navigateur connecté seulement (cookie, Origin et CSRF pour écrire) ; aucun jeton bearer, aucun outil MCP ne lit ni
n'écrit une clé. La clé entrante est un SecretStr : jamais dans une réponse, une erreur de validation ou un journal.
"""
from typing import Literal
from uuid import UUID

from fastapi import Depends, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import Field, SecretStr, StrictBool, StrictInt

from rpg_hub.core.accounts import AccountError
from rpg_hub.core.providers import Providers, load_cipher

Kind = Literal['claude_api', 'openrouter', 'claude_subscription']


def register_providers(app, accounts, settings, Input, mutation, *, transport=None):
    providers = Providers(accounts, load_cipher(settings.provider_key_file), transport=transport)
    app.state.providers = providers
    bearer = HTTPBearer(auto_error=False)

    def current(request: Request):
        if request.headers.get('Authorization') is not None:
            raise AccountError('forbidden', 403)
        return accounts.authenticate(request.cookies.get(settings.cookie_name))[0]

    def writer(request: Request, user=Depends(mutation)):
        if request.headers.get('Authorization') is not None:
            raise AccountError('forbidden', 403)
        return user

    class Save(Input):
        api_key: SecretStr | None = Field(default=None, min_length=8, max_length=512,
                                          json_schema_extra={'writeOnly': True})
        media: StrictBool | None = None

    class Decision(Input):
        decision: Literal['accept', 'refuse', 'withdraw']
        scope: Literal['game', 'campaign'] = 'game'

    class CredentialRequest(Input):
        user_id: str = Field(pattern=r'^user/[0-9a-f-]{36}$')
        kind: Literal['claude_api', 'openrouter']
        purpose: Literal['media', 'game', 'transcription']
        session_id: str | None = Field(default=None, pattern=r'^session/[0-9a-f-]{36}$')
        # Transcription de secours (saisie vocale, lot 3) : la campagne de la séance en cours du joueur qui parle.
        campaign_id: str | None = Field(default=None, max_length=200)
        model: str | None = Field(default=None, max_length=128)
        # Estimation de l'appel, marge comprise (obligatoire pour une partie : plafonds vérifiés avant l'appel).
        estimate_usd: float | None = Field(default=None, gt=0, le=100)

    class Limits(Input):
        session_usd: float = Field(gt=0, le=100000)
        month_usd: float = Field(gt=0, le=100000)

    class SelectionRequest(Input):
        session_id: str = Field(pattern=r'^session/[0-9a-f-]{36}$')

    class Usage(Input):
        reservation: str = Field(pattern=r'^provider-use/[0-9a-f-]{36}$')
        input_tokens: StrictInt = Field(ge=0)
        output_tokens: StrictInt = Field(ge=0)
        cache_read_tokens: StrictInt = Field(default=0, ge=0)
        cache_write_tokens: StrictInt = Field(default=0, ge=0)
        cost_usd: float = Field(ge=0, le=100)

    def no_store(response):
        response.headers['Cache-Control'] = 'no-store'

    @app.get('/api/v1/me/ai-providers')
    def overview(response: Response, user=Depends(current)):
        no_store(response)
        return providers.overview(user)

    @app.put('/api/v1/me/ai-providers/{kind}')
    def save(kind: Kind, body: Save, response: Response, user=Depends(writer)):
        no_store(response)
        key = body.api_key.get_secret_value().strip() if body.api_key is not None else None
        if kind == 'claude_subscription' and key is not None:
            raise AccountError('validation_error', 422)
        if key is not None and (len(key) < 8 or any(c.isspace() or not c.isprintable() for c in key)):
            raise AccountError('validation_error', 422)
        return providers.save(user, kind, key, body.media)

    @app.post('/api/v1/me/ai-providers/{kind}/test')
    def test(kind: Literal['claude_api', 'openrouter'], response: Response, user=Depends(writer)):
        no_store(response)
        return providers.test(user, kind)

    @app.delete('/api/v1/me/ai-providers/{kind}')
    def delete(kind: Kind, response: Response, user=Depends(writer)):
        no_store(response)
        providers.delete(user, kind)
        return providers.overview(user)

    @app.get('/api/v1/me/ai-requests')
    def requests(user=Depends(current)):
        return providers.requests(user)

    @app.post('/api/v1/me/ai-requests/{ident}')
    def respond(ident: UUID, body: Decision, user=Depends(writer)):
        return providers.respond(user, 'provider-consent/' + str(ident), body.decision, body.scope)

    @app.get('/api/v1/me/ai-usage')
    def usage(response: Response, user=Depends(current)):
        """FIP-16 : les coûts et alertes du membre qui paie, à lui seul (FIP-23)."""
        no_store(response)
        return providers.usage(user)

    @app.put('/api/v1/me/ai-limits')
    def limits(body: Limits, response: Response, user=Depends(writer)):
        no_store(response)
        return providers.set_limits(user, body.session_usd, body.month_usd)

    @app.post('/api/v1/me/ai-alerts/seen')
    def seen(response: Response, user=Depends(writer)):
        no_store(response)
        return providers.alerts_seen(user)

    def service_caller(request, credentials):
        if credentials is None or request.headers.get('Origin') is not None:
            raise AccountError('unauthorized', 401)
        actor = app.state.hub_identity.bearer(credentials.credentials)
        if actor['token_use'] != 'service' or 'hub:membership' not in actor['scope']:
            raise AccountError('forbidden', 403)
        return actor['sub']

    @app.post('/api/v1/ai-providers/credential')
    def credential(body: CredentialRequest, request: Request, response: Response,
                   credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
        """Service à service seulement (media, gm-agents) : le texte chiffré, déchiffré par l'appelant au moment de
        l'appel avec la clé maître partagée. Pour une partie, l'estimation est réservée sous les plafonds du membre."""
        caller = service_caller(request, credentials)
        no_store(response)
        return providers.credential(caller, body.user_id, body.kind, body.purpose, body.session_id,
                                    model=body.model, estimate_usd=body.estimate_usd, campaign_id=body.campaign_id)

    @app.post('/api/v1/ai-providers/usage')
    def settle(body: Usage, request: Request, credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
        """gm-agents (ou rpg-media pour une transcription de secours), après l'appel : usage renvoyé par le fournisseur et
        coût calculé (rapprochement, FIP-16)."""
        return providers.settle(service_caller(request, credentials), body.reservation, body.model_dump())

    @app.post('/api/v1/ai-providers/selection')
    def selection(body: SelectionRequest, request: Request,
                  credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
        """gm-agents : qui fait tourner le MJ IA de cette séance, avec quelle façon et quel modèle (lot 3)."""
        return providers.selection(service_caller(request, credentials), body.session_id)
