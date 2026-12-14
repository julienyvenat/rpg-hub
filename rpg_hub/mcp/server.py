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
from rpg_hub.api.limits import TableLimits
from rpg_hub.api.memory import (Kind, MemoryAdd, MemoryCorrection, MemoryRecord, add_args, correction_args,
                                record_args)
from rpg_hub.api.projections import campaign_view, context_view, log_view, memory_overview_view, memory_view
from rpg_hub.api.views import (CampaignView, CharacterEngagement, SessionContext, LogPage, LogView, MemoryOverview, MemoryPage,
                               MemoryRecorded, MemoryView)
from rpg_hub.core.references import CHARACTER_PATTERN
from rpg_hub.core.accounts import AccountError
from rpg_hub.core.observability import CONTEXT, LOGGER, begin, current_request_id

TOOLS = {'get_campaign': {'ident', 'lang'}, 'get_session_context': {'ident', 'lang', 'limit', 'offset'},
         'append_log': {'ident', 'body'}, 'get_character_engagement': {'ident', 'character_ref'},
         'get_memory_overview': {'ident'},
         'search_memory': {'ident', 'kind', 'status', 'session', 'q', 'corrected', 'include_removed', 'limit', 'offset'},
         'get_memory_entry': {'ident'}, 'record_memory': {'ident', 'body'}, 'add_memory': {'ident', 'body'},
         'correct_memory': {'ident', 'body'}, 'read_log': {'ident', 'limit', 'offset'},
         'get_table_limits': {'ident', 'lang'}}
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
    ident = current_request_id() or request_id(ctx.request) or str(uuid4())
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
                       'Ajouter les événements au journal une fois avec un event_id stable ; aucun outil admin. '
                       'Mémoire de campagne réservée au MJ : get_memory_overview au démarrage, puis search_memory ciblé.',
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
        ident = current_request_id()
        # stdio (ou tâche hors de la requête HTTP) : chaque invocation d'outil ouvre son propre contexte d'action.
        context_token = None if ident else begin(ident := request_id(current_request(ctx)) or str(uuid4()))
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
            if context_token is not None:
                CONTEXT.reset(context_token)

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

    @server.tool(description='Lire le journal d\'une séance par UUID local, dans l\'ordre (narrations, messages, jets, effets) ; pagination limit 1-200, offset. Même projection que GET REST /journal : MJ humain ou service alloué MJ = tout, joueur = public et ses entrées. hub:read. Sert à l\'IA de mémoire pour une séance de MJ humain.')
    async def read_log(ident: UUID, ctx: Context, limit: Annotated[StrictInt, Field(ge=1, le=200)] = 50,
          offset: Annotated[StrictInt, Field(ge=0)] = 0) -> CallToolResult:
        def operation():
            rows, total = app.state.journal.list(principal(ctx, 'hub:read'), 'session/'+str(ident), limit, offset)
            return LogPage.model_validate({'items': [log_view(row) for row in rows], 'total': total, 'limit': limit,
                                           'offset': offset}).model_dump(mode='json')
        return await invoke(ctx, 'read_log', operation)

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

    @server.tool(description='Limites de la table (garde-fous GF-3/GF-4) par UUID local de campagne : lignes (thème jamais présent) et voiles (présent mais jamais décrit) de tous les membres actifs, thèmes de la liste (id, label dans lang) et textes libres, regroupés sans nom ni compte ; une ligne l\'emporte sur un voile. hub:read ; service gm-agents alloué MJ uniquement. Ne jamais dire à la table qui a demandé quoi.')
    async def get_table_limits(ident: UUID, ctx: Context, lang: Literal['en', 'fr'] = 'en') -> CallToolResult:
        def operation():
            data = app.state.limits.table(principal(ctx, 'hub:read'), 'campaign/'+str(ident), lang)
            return TableLimits.model_validate(data).model_dump(mode='json')
        return await invoke(ctx, 'get_table_limits', operation)

    @server.tool(description='Mémoire de campagne, lecture de démarrage (MJ seul) par UUID local de campagne : compteurs par type, pistes et promesses ouvertes, lieux ratés, PNJ (20 plus récents chacun) et dernier résumé de séance. hub:read ; MJ humain ou service alloué MJ ; joueur = not_found. Lire ensuite le détail avec search_memory plutôt que tout charger.')
    async def get_memory_overview(ident: UUID, ctx: Context) -> CallToolResult:
        def operation():
            data = app.state.memory.overview(principal(ctx, 'hub:read'), 'campaign/'+str(ident))
            return MemoryOverview.model_validate(memory_overview_view(data)).model_dump(mode='json')
        return await invoke(ctx, 'get_memory_overview', operation)

    @server.tool(description='Recherche ciblée dans la mémoire de campagne (MJ seul) par UUID local de campagne : filtres kind (fact, npc, promise, lead, place_visited, place_missed, summary), status open/closed, session (UUID), q (mots du titre ou du texte), corrected, include_removed ; pagination limit 1-200, offset. Mêmes données que GET REST /memory. hub:read ; joueur = not_found.')
    async def search_memory(ident: UUID, ctx: Context, kind: Kind | None = None,
          status: Literal['open', 'closed'] | None = None, session: UUID | None = None,
          q: Annotated[str | None, Field(min_length=1, max_length=200)] = None, corrected: bool | None = None,
          include_removed: bool = False, limit: Annotated[StrictInt, Field(ge=1, le=200)] = 50,
          offset: Annotated[StrictInt, Field(ge=0)] = 0) -> CallToolResult:
        def operation():
            rows, total = app.state.memory.list(principal(ctx, 'hub:read'), 'campaign/'+str(ident), limit, offset,
                kind=kind, status=status, session=session, q=q, corrected=corrected, include_removed=include_removed)
            return MemoryPage.model_validate({'items': [memory_view(row) for row in rows], 'total': total,
                                              'limit': limit, 'offset': offset}).model_dump(mode='json')
        return await invoke(ctx, 'search_memory', operation)

    @server.tool(description='Lire une entrée de mémoire par UUID local (memory/<uuid>) : séance et scène d\'origine, statut, gm_corrected, version. hub:read ; MJ de sa campagne seulement.')
    async def get_memory_entry(ident: UUID, ctx: Context) -> CallToolResult:
        def operation():
            row = app.state.memory.get(principal(ctx, 'hub:read'), 'memory/'+str(ident))
            return MemoryView.model_validate(memory_view(row)).model_dump(mode='json')
        return await invoke(ctx, 'get_memory_entry', operation)

    @server.tool(description='IA de mémoire : enregistrer ou mettre à jour une observation par clé stable (body : key, kind, title, text, session_id UUID obligatoire, scene_ref, attitude pour un PNJ, status, lang). hub:append ; service gm-agents alloué MJ uniquement. Résultat outcome created/updated/unchanged/protected : une entrée corrigée par le MJ n\'est JAMAIS réécrite (protected), la proposition est seulement mise de côté.')
    async def record_memory(ident: UUID, body: MemoryRecord, ctx: Context) -> CallToolResult:
        def operation():
            row, outcome = app.state.memory.record(principal(ctx, 'hub:append'), 'campaign/'+str(ident), **record_args(body))
            return MemoryRecorded.model_validate({'entry': memory_view(row), 'outcome': outcome}).model_dump(mode='json')
        return await invoke(ctx, 'record_memory', operation)

    @server.tool(description='MJ : ajouter une entrée de mémoire (body : kind, title, text, session_id facultatif, scene_ref, attitude pour un PNJ, status, lang). hub:append ; MJ humain de la campagne (ou table pour un MJ courant via acting_sub). L\'entrée est marquée corrigée par le MJ et ne sera jamais réécrite par l\'IA.')
    async def add_memory(ident: UUID, body: MemoryAdd, ctx: Context) -> CallToolResult:
        def operation():
            row = app.state.memory.add(principal(ctx, 'hub:append'), 'campaign/'+str(ident), **add_args(body))
            return MemoryView.model_validate(memory_view(row)).model_dump(mode='json')
        return await invoke(ctx, 'add_memory', operation)

    @server.tool(description='MJ : corriger, clore/rouvrir (status), retirer ou restaurer (removed) une entrée de mémoire par UUID local. body : expected_version obligatoire, puis seulement les champs à changer. hub:append ; MJ humain de la campagne. Version périmée = conflict. L\'entrée devient protégée : l\'IA ne la réécrira plus.')
    async def correct_memory(ident: UUID, body: MemoryCorrection, ctx: Context) -> CallToolResult:
        def operation():
            row = app.state.memory.correct(principal(ctx, 'hub:append'), 'memory/'+str(ident), body.expected_version,
                                           **correction_args(body))
            return MemoryView.model_validate(memory_view(row)).model_dump(mode='json')
        return await invoke(ctx, 'correct_memory', operation)
    return server
