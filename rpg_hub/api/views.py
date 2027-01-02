from datetime import datetime
from typing import Literal
from pydantic import BaseModel,ConfigDict


class View(BaseModel):
    model_config=ConfigDict(extra='forbid')


class Names(View):
    en: str|None=None
    fr: str|None=None


class Progression(View):
    mode: Literal['xp','milestones']
    absents_included: bool
    hit_points: Literal['average','roll']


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
    universe_version: str|None = None
    progression: Progression
    ended_at: datetime|None = None
    # Seulement dans la liste (YVE-572) : toutes les parties sont terminées, ou la fin de la campagne est posée.
    finished: bool|None = None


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


class CharacterEngagement(View):
    campaign_ref: str
    character_ref: str
    engaged: bool


class SessionView(View):
    id: str
    campaign_ref: str
    names: Names
    name: str | None
    content_lang: Literal['en','fr'] | None
    lang: Literal['en','fr']
    scheduled_at: datetime
    state: Literal['planned','open','running','closed']
    voice_enabled: bool
    version: int
    table_url: str | None


class SessionPage(View):
    items: list[SessionView]
    total: int
    limit: int
    offset: int
    lang: Literal['en','fr']


class PresenceView(View):
    user_id: str
    role: Literal['gm','player']
    character_ref: str | None
    last_seen: datetime


class AiProviderView(View):
    """FIP-21 à FIP-23 : qui fait tourner le MJ IA (façon, modèle, membre) et à qui partent les échanges ; aucun montant."""
    mode: Literal['claude_api', 'openrouter', 'claude_subscription']
    model: str | None
    model_name: str | None
    member: str | None
    user_id: str
    recipient: Literal['anthropic', 'openrouter']
    accepted: bool


class HostView(View):
    user_id: str
    substitute_id: str | None = None


class SessionContext(View):
    session: SessionView
    campaign_ref: str
    universe_ref: str
    edition_id: str
    gm_type: Literal['human','ai']
    viewer_role: Literal['gm','player']
    scenario_ref: str | None = None  # scénario choisi au lancement de la partie (déjà visible dans le salon)
    demo: bool = False  # partie de démo du hub : seule partie que le faux fournisseur de gm-agents joue en production
    participants: list[PresenceView]
    total: int
    limit: int
    offset: int
    ai_provider: AiProviderView | None = None
    host: HostView | None = None  # hôte de la partie et remplaçant désigné (messages d'erreur guidés, ME-15)


class LogView(View):
    id: str
    session_id: str
    sequence: int
    event_id: str
    sender_ref: str
    type: Literal['message','narration','roll','effect']
    text: str
    data: dict
    visibility: Literal['public','gm','owner']
    owner_sub: str | None
    created_at: datetime


class LogPage(View):
    items: list[LogView]
    total: int
    limit: int
    offset: int


MemoryKind=Literal['fact','npc','promise','lead','place_visited','place_missed','summary']


class MemoryView(View):
    id: str
    campaign_ref: str
    session_ref: str|None
    scene_ref: str|None
    kind: MemoryKind
    title: str
    text: str
    attitude: Literal['hostile','indifferent','friendly']|None
    subject_ref: str|None
    status: Literal['open','closed']
    lang: Literal['en','fr']
    key: str|None
    source: Literal['ai','gm']
    gm_corrected: bool
    removed: bool
    ai_pending: dict|None
    created_by: str
    updated_by: str
    created_at: datetime
    updated_at: datetime
    version: int


class MemoryPage(View):
    items: list[MemoryView]
    total: int
    limit: int
    offset: int


class MemoryRecorded(View):
    entry: MemoryView
    outcome: Literal['created','updated','unchanged','protected']


class MemoryStatusCount(View):
    open: int
    closed: int


class MemoryOverview(View):
    campaign_ref: str
    counts: dict[MemoryKind,MemoryStatusCount]
    open_leads: list[MemoryView]
    open_promises: list[MemoryView]
    missed_places: list[MemoryView]
    npcs: list[MemoryView]
    latest_summary: MemoryView|None
