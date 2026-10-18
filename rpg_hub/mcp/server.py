"""Official MCP SDK facade over the same identity, policies and views as REST."""
import json
import os
from time import perf_counter
from typing import Annotated, Literal
from uuid import UUID, uuid4

from mcp.server.mcpserver import Context, MCPServer
from mcp.types import CallToolResult, TextContent
from pydantic import Field, StrictInt, ValidationError
from rpg_kit.secrets import read_token_file

from rpg_hub.api.journal import LogInput
from rpg_hub.api.projections import campaign_view, context_view, log_view
from rpg_hub.api.views import CampaignView, CharacterEngagement, SessionContext, LogView
from rpg_hub.core.references import CHARACTER_PATTERN
from rpg_hub.core.accounts import AccountError
from rpg_hub.core.observability import LOGGER

TOOLS = {'get_campaign': {'ident', 'lang'}, 'get_session_context': {'ident', 'lang', 'limit', 'offset'},
         'append_log': {'ident', 'body'}, 'get_character_engagement': {'ident', 'character_ref'}}
CODES = {401: 'unauthorized', 403: 'forbidden', 404: 'not_found', 409: 'conflict',
         422: 'validation_error', 429: 'rate_limited', 503: 'service_unavailable'}


def result(payload, error=False):
    return CallToolResult(content=[TextContent(text=json.dumps(payload, ensure_ascii=False))],
                          structuredContent=payload, isError=error)


def failure(code, ident, details=None):
    return result({'error': {'code': code, 'message': 'Request failed', 'details': details or []},
                   'request_id': ident}, True)


def request_id(request):
    return getattr(request.state, 'request_id', None) if request is not None else None


def event(tool, ident, code, started):
    LOGGER.info('MCP invocation completed', extra={'event': 'mcp_tool', 'request_id': ident,
                'tool': tool if isinstance(tool, str) and tool in TOOLS else 'unknown', 'status': code,
                'duration_ms': round((perf_counter()-started)*1000, 3)})


async def normalize_tool_errors(ctx, call_next):
    if ctx.method != 'tools/call':
        return await call_next(ctx)
    started = perf_counter()
    ident = request_id(ctx.request) or str(uuid4())
    params = ctx.params or {}
    if not isinstance(params, dict):
        return await call_next(ctx)
    name = params.get('name')
    arguments = params.get('arguments', {})
    code = None
    if not isinstance(name, str):
        code = 'validation_error'
    elif name not in TOOLS:
        code = 'not_found'
    elif not isinstance(arguments, dict) or set(arguments) - TOOLS[name]:
        code = 'validation_error'
    if code:
        event(name, ident, code, started)
        return failure(code, ident)
    returned = await call_next(ctx)
    parsed = CallToolResult.model_validate(returned) if isinstance(returned, dict) else returned
    if isinstance(parsed, CallToolResult) and parsed.is_error and parsed.structured_content is None:
        # SDK validation precedes the handler and can include input values in its default text.
        event(name, ident, 'validation_error', started)
        return failure('validation_error', ident)
    return returned


def private_token(path):
    """RPG_TOKEN_FILE re-read on every call by rpg-kit (strict owner, mode and directory checks)."""
    if not path:
        raise AccountError('unauthorized', 401)
    try:
        return read_token_file(path)
    except Exception:
        raise AccountError('unauthorized', 401) from None


def create_mcp(app, *, transport='http'):
    if transport not in ('http', 'stdio'):
        raise ValueError('Invalid MCP transport')
    server = MCPServer('rpg-hub', instructions='Lire les campagnes et le contexte autorisés avant le tour. '
                       'Ajouter les événements au journal une fois avec un event_id stable ; aucun outil admin.',
                       middleware=[normalize_tool_errors])

    def current_request(ctx):
        try:
            return ctx.request_context.request
        except (ValueError, LookupError):
            return None

    def principal(ctx, scope):
        if transport == 'stdio':
            token = private_token(os.environ.get('RPG_TOKEN_FILE'))
        else:
            request = current_request(ctx)
            if request is None:
                raise AccountError('unauthorized', 401)
            scheme, _, token = request.headers.get('Authorization', '').partition(' ')
            if scheme.lower() != 'bearer' or not token:
                raise AccountError('unauthorized', 401)
        actor = app.state.hub_identity.bearer(token)
        if scope not in actor['scope']:
            raise AccountError('forbidden', 403)
        return actor

    async def invoke(ctx, tool, operation):
        ident = request_id(current_request(ctx)) or str(uuid4())
        started = perf_counter()
        code = 'ok'
        try:
            return result(operation())
        except AccountError as exc:
            code = CODES.get(exc.status, 'internal_error')
            return failure(code, ident, [{'code': exc.code}] if exc.code != code else [])
        except (ValueError, ValidationError):
            code = 'validation_error'
            return failure(code, ident)
        except Exception:
            code = 'internal_error'
            return failure(code, ident)
        finally:
            event(tool, ident, code, started)

    @server.tool(description='Lire une campagne par UUID local pour préparer le tour. hub:read, membre actif ou machine allouée ; noms FR/EN et références uniquement, mêmes données que GET REST.')
    async def get_campaign(ident: UUID, ctx: Context, lang: Literal['en', 'fr'] = 'en') -> CallToolResult:
        def operation():
            campaign = app.state.campaigns.get(principal(ctx, 'hub:read'), 'campaign/'+str(ident))
            return CampaignView.model_validate(campaign_view(campaign, lang)).model_dump(mode='json')
        return await invoke(ctx, 'get_campaign', operation)

    @server.tool(description='Lire contexte de session par UUID local avant action : références campagne/univers/règles, rôle courant, participants actifs paginés et URL de table approuvée. hub:read ; aucun secret codex ou contenu de fiche privée.')
    async def get_session_context(ident: UUID, ctx: Context, lang: Literal['en', 'fr'] = 'en',
          limit: Annotated[StrictInt, Field(ge=1, le=200)] = 50,
          offset: Annotated[StrictInt, Field(ge=0)] = 0) -> CallToolResult:
        def operation():
            context = app.state.sessions.context(principal(ctx, 'hub:read'), 'session/'+str(ident), limit, offset)
            return SessionContext.model_validate(context_view(context, lang, app.state.table_origin, limit, offset)).model_dump(mode='json')
        return await invoke(ctx, 'get_session_context', operation)

    @server.tool(description='Ajouter narration/message/jet/effet au journal par UUID session. body identique POST REST : event_id UUID stable, text <=16000, data JSON <=32KiB, visibilité public/gm/owner. hub:append ; MJ humain ou service gm-agents/table alloué MJ. Même event_id et contenu = entrée existante ; contenu modifié = conflit.')
    async def append_log(ident: UUID, body: LogInput, ctx: Context) -> CallToolResult:
        def operation():
            actor = principal(ctx, 'hub:append')
            entry = app.state.journal.append(actor, 'session/'+str(ident),
                    **(body.model_dump() | {'event_id': str(body.event_id)}))
            return LogView.model_validate(log_view(entry)).model_dump(mode='json')
        return await invoke(ctx, 'append_log', operation)

    @server.tool(description='Savoir si une fiche characters:character/<id> est engagée dans une session open/running de la campagne (UUID local) : même règle que le verrou de changement de fiche, présence 90 s ignorée. hub:read ; service alloué MJ à la campagne uniquement ; réponse campaign_ref, character_ref, engaged.')
    async def get_character_engagement(ident: UUID, character_ref: Annotated[str, Field(pattern=CHARACTER_PATTERN, max_length=128)], ctx: Context) -> CallToolResult:
        def operation():
            data = app.state.campaigns.engagement(principal(ctx, 'hub:read'), 'campaign/'+str(ident), character_ref)
            return CharacterEngagement.model_validate(data).model_dump(mode='json')
        return await invoke(ctx, 'get_character_engagement', operation)
    return server
