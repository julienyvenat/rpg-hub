from typing import Literal
from pydantic import BaseModel,ConfigDict


class View(BaseModel):
    model_config=ConfigDict(extra='forbid')


class Names(View):
    en: str|None=None
    fr: str|None=None


class CampaignView(View):
    id: str
    owner_id: str
    names: Names
    name: str|None
    content_lang: Literal['en','fr']|None
    lang: Literal['en','fr']
    universe_ref: str
    edition_id: str
    gm_type: Literal['human','ai']
    version: int


class CampaignPage(View):
    items: list[CampaignView]
    total: int
    limit: int
    offset: int
    lang: Literal['en','fr']


class MemberView(View):
    user_id: str
    role: Literal['gm','player']
    character_ref: str|None


class MemberPage(View):
    items: list[MemberView]
    total: int
    limit: int
    offset: int


class IdentityCheck(View):
    subject: str
    campaign_ref: str
    active: bool
    role: Literal['gm','player']|None
