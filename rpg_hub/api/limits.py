"""« Mes limites » REST (GF-1 à GF-4). Pages du joueur : cookie seulement, jamais un jeton Bearer ni un service ;
vue regroupée de la table : service gm-agents alloué MJ seulement (même projection que l'outil MCP get_table_limits) ; thèmes de ligne seuls pour les
tables aléatoires : services gm-agents et table alloués MJ."""
from typing import Literal
from uuid import UUID

from fastapi import Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from rpg_hub.core.limits import MAX_ITEMS, MAX_TEXT, Limits, themes

Lang = Literal['en', 'fr']


class LimitItem(BaseModel):
    model_config = ConfigDict(extra='forbid')
    type: Literal['line', 'veil']
    theme: str | None = Field(default=None, max_length=64)
    text: str | None = Field(default=None, max_length=MAX_TEXT)


class LimitsBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    items: list[LimitItem] = Field(max_length=MAX_ITEMS)


class ThemeView(BaseModel):
    id: str
    label: str


class TableLines(BaseModel):
    lines: list[str]


class TableLimits(BaseModel):
    lines: list[ThemeView]
    veils: list[ThemeView]
    free_lines: list[str]
    free_veils: list[str]


def items(body):
    return [item.model_dump() for item in body.items]


def register_limits(app, accounts, settings, mutation):
    store = Limits(accounts, app.state.campaigns)
    app.state.limits = store
    scoped = app.state.hub_scoped

    def current(request: Request):
        # Cookie du joueur seulement : un jeton Bearer ou un service n'ouvre jamais les limites d'un joueur.
        user = accounts.authenticate(request.cookies.get(settings.cookie_name))[0]
        return {'sub': user.id, 'token_use': 'user'}

    def changing(user=Depends(mutation)):
        return {'sub': user.id, 'token_use': 'user'}

    @app.get('/api/v1/limits/themes')
    def catalog(lang: Lang = 'en', actor=Depends(current)):
        return {'items': themes(lang)}

    @app.get('/api/v1/me/limits')
    def profile(actor=Depends(current)):
        return store.mine(actor)

    @app.put('/api/v1/me/limits')
    def set_profile(body: LimitsBody, actor=Depends(changing)):
        return store.save(actor, items(body))

    @app.get('/api/v1/me/campaigns/{ident}/limits')
    def campaign(ident: UUID, actor=Depends(current)):
        return store.mine(actor, 'campaign/'+str(ident))

    @app.put('/api/v1/me/campaigns/{ident}/limits')
    def set_campaign(ident: UUID, body: LimitsBody, actor=Depends(changing)):
        return store.save(actor, items(body), 'campaign/'+str(ident))

    @app.delete('/api/v1/me/campaigns/{ident}/limits')
    def reset_campaign(ident: UUID, actor=Depends(changing)):
        return store.reset(actor, 'campaign/'+str(ident))

    @app.get('/api/v1/campaigns/{ident}/limits/table', response_model=TableLimits)
    def table(ident: UUID, lang: Lang = 'en', actor=Depends(scoped('hub:read'))):
        return store.table(actor, 'campaign/'+str(ident), lang)

    @app.get('/api/v1/campaigns/{ident}/limits/lines', response_model=TableLines)
    def table_lines(ident: UUID, actor=Depends(scoped('hub:read'))):
        return store.lines(actor, 'campaign/'+str(ident))
