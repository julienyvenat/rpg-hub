"""Temporary E2E app with real dependency validators and strict HTTP fixtures.

Codex, characters, rules et table de « Lancer une partie » / « Rejoindre » / télé viennent de tests/fake_services.py
(les mêmes que pytest), derrière le vrai `Platform` du hub ; Alix reste la fiche du parcours campagne historique.
"""
from tempfile import TemporaryDirectory
from pathlib import Path
import atexit
import sys

import httpx
from sqlmodel import Session, select

from rpg_hub.api.app import create_app
from rpg_hub.config import Settings
from rpg_hub.core.accounts import User
from rpg_hub.core.campaigns import Campaign, Membership
from rpg_hub.identity.claims import verify_token

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'tests'))
from fake_services import FakeServices  # noqa: E402


data = TemporaryDirectory(prefix='rpg-hub-e2e-')
atexit.register(data.cleanup)
path = Path(data.name)
settings = Settings(path, 'sqlite:///'+str(path/'hub.sqlite'),
                    origin='http://127.0.0.1:8765', development=True)
app = create_app(settings)
admin = app.state.accounts.bootstrap('admin', 'A-private-long-password')
app.state.accounts.register('alice', 'A-private-long-password', app.state.accounts.invite(admin.id))
app.state.issuer.rotate()
fake = FakeServices(app.state.issuer, settings.origin)
with Session(app.state.accounts.engine) as db:
    alice = db.exec(select(User).where(User.username == 'alice')).one().id
# Fiches libres d'Alice ; Lyra joue celle que rpg-characters renvoie après « Pas à pas » / « Décris ton personnage ».
for suffix, name in (('ae', 'Kael'), ('af', 'Lyra')):
    fake.sheets['00000000-0000-4000-8000-0000000000'+suffix] = {
        'id': 'character/00000000-0000-4000-8000-0000000000'+suffix, 'name': name, 'owner_sub': alice, 'version': 1,
        'edition_id': 'dnd5e-srd-5.2.1', 'universe_ref': None, 'campaign_ref': None, 'sheet_mode': 'rules', 'data': {}}


def service(request):
    if request.url.host == 'rules.jdr.yvenat.eu':
        return fake.handle(request)
    service_name = request.url.host.split('.')[0]
    claims = verify_token(request.headers['Authorization'].removeprefix('Bearer '), app.state.issuer.jwks(),
                          issuer=settings.origin, audience='rpg-'+service_name, development=True)
    assert claims['token_use'] == 'user' and request.headers.get('X-Request-ID')
    if service_name == 'characters' and request.url.path == '/api/v1/characters' and request.method == 'GET':
        extra = fake.handle(request).json()['items']
        with Session(app.state.accounts.engine) as db:
            owner = db.exec(select(User).where(User.username == 'alice')).one()
            campaign = db.exec(select(Campaign).join(Membership).where(Membership.user_id == owner.id, Membership.active == True)).first()
            items = [{'id':'character/00000000-0000-0000-0000-000000000001','name':'Alix','owner_sub':owner.id,'campaign_ref':campaign.id,'universe_ref':campaign.universe_ref,'edition_id':campaign.edition_id}] if campaign else []
        items += [i for i in extra if i['owner_sub'] == claims['sub']]
        return httpx.Response(200,json={'items':items,'total':len(items)})
    if service_name == 'characters' and request.url.path == '/api/v1/characters/00000000-0000-0000-0000-000000000001':
        with Session(app.state.accounts.engine) as db:
            owner = db.exec(select(User).where(User.username == 'alice')).one()
            campaign = db.exec(select(Campaign).join(Membership).where(Membership.user_id == owner.id,
                                                                       Membership.active == True)).first()
            if campaign is not None:
                return httpx.Response(200, json={'id': 'character/00000000-0000-0000-0000-000000000001', 'owner_sub': owner.id,
                    'campaign_ref': campaign.id, 'edition_id': campaign.edition_id, 'universe_ref': campaign.universe_ref})
        return httpx.Response(404)
    return fake.handle(request)


app.state.dependencies.transport = app.state.platform.transport = httpx.MockTransport(service)
