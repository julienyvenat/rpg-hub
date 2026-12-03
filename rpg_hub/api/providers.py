"""Routes « Mes fournisseurs d'IA » (lot 0) et accords des membres désignés (lot 1).

Clés : navigateur connecté seulement (cookie, Origin et CSRF pour écrire) ; aucun jeton bearer, aucun outil MCP ne lit ni
n'écrit une clé. La clé entrante est un SecretStr : jamais dans une réponse, une erreur de validation ou un journal.
"""
from typing import Literal
from uuid import UUID

from fastapi import Depends, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import Field, SecretStr, StrictBool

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
        purpose: Literal['media', 'game']
        session_id: str | None = Field(default=None, pattern=r'^session/[0-9a-f-]{36}$')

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

    @app.post('/api/v1/ai-providers/credential')
    def credential(body: CredentialRequest, request: Request, response: Response,
                   credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
        """Service à service seulement (media, gm-agents) : le texte chiffré, déchiffré par l'appelant au moment de
        l'appel avec la clé maître partagée."""
        if credentials is None or request.headers.get('Origin') is not None:
            raise AccountError('unauthorized', 401)
        actor = app.state.hub_identity.bearer(credentials.credentials)
        if actor['token_use'] != 'service' or 'hub:membership' not in actor['scope']:
            raise AccountError('forbidden', 403)
        no_store(response)
        return providers.credential(actor['sub'], body.user_id, body.kind, body.purpose, body.session_id)

