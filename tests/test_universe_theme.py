"""Thème de l'univers d'une partie (CDC « Direction artistique par univers », lot 6) : les pages d'une campagne ou d'une
séance le lisent au codex avec le jeton de l'utilisateur ; la charte sans fiche, valeur invalide ou codex muet."""
import json

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient

from sqlmodel import Session, select

from rpg_hub.core.accounts import User
from rpg_hub.core.platform import Platform
from rpg_hub.core.theme import clean_theme
from tests.test_games import ORIGIN, UNIVERSE, hub, launch, login  # noqa: F401 (fixture)

THEME = {'accent': '#5fedff', 'accent_strong': '#d1f9ff', 'accent_soft': '#5fedff26', 'on_accent': '#16161a',
         'title_font': 'Tektur'}


def user_id(app, name):
    with Session(app.state.accounts.engine) as db:
        return db.exec(select(User).where(User.username == name)).one().id


def test_campaign_and_session_pages_get_the_theme_of_their_universe(hub):  # noqa: F811
    app, platform = hub
    asked = []

    def theme(user_id, universe_ref, campaign_ref, rid):
        asked.append((user_id, universe_ref, campaign_ref))
        return THEME
    platform.theme = theme
    with TestClient(app, base_url=ORIGIN) as client:
        game = launch(client, login(client, 'hote'))
        campaign, session = game['campaign_id'].removeprefix('campaign/'), game['session_id'].removeprefix('session/')
        assert client.get(f'/api/v1/campaigns/{campaign}/theme').json() == {'theme': THEME}
        assert client.get(f'/api/v1/sessions/{session}/theme').json() == {'theme': THEME}
        assert asked == [(user_id(app, 'hote'), UNIVERSE, game['campaign_id'])] * 2
        login(client, 'intrus')  # pas membre de la campagne
        assert client.get(f'/api/v1/campaigns/{campaign}/theme').status_code == 404
        assert client.get(f'/api/v1/sessions/{session}/theme').status_code == 404
        assert len(asked) == 2


def platform_with(app, answer):
    """Le VRAI Platform du hub (jeton utilisateur signé) face à un codex simulé au niveau HTTP."""
    app.state.issuer.rotate()
    calls = []

    def upstream(request):
        calls.append(request)
        return answer(request)
    return Platform(app.state.issuer, app.state.settings, transport=httpx.MockTransport(upstream)), calls


def test_the_platform_reads_the_theme_route_with_the_user_token(hub):  # noqa: F811
    app, _ = hub
    platform, calls = platform_with(app, lambda request: httpx.Response(200, json={'theme': {**THEME, 'extra': 'x'}}))
    with TestClient(app, base_url=ORIGIN) as client:
        game = launch(client, login(client, 'hote'))
    host = user_id(app, 'hote')
    assert platform.theme(host, UNIVERSE, game['campaign_id'], 'rid') == THEME
    request = calls[0]
    assert request.url.path == '/api/v1/universes/phare/art-direction/theme'
    assert request.url.params['campaign_ref'] == game['campaign_id']
    claims = jwt.decode(request.headers['authorization'].removeprefix('Bearer '), options={'verify_signature': False})
    assert (claims['sub'], claims['token_use'], claims['aud']) == (host, 'user', 'rpg-codex')
    assert platform.theme(host, 'codex:universe/../x', game['campaign_id'], 'rid') is None and len(calls) == 1


@pytest.mark.parametrize('answer', [lambda request: httpx.Response(503, json={}), lambda request: httpx.Response(404, json={}),
                                    lambda request: httpx.Response(200, json={'theme': None})])
def test_a_silent_codex_or_no_sheet_gives_the_charter(hub, answer):  # noqa: F811
    app, _ = hub
    platform, _ = platform_with(app, answer)
    assert platform.theme(user_id(app, 'hote'), UNIVERSE, 'campaign/x', 'rid') is None


@pytest.mark.parametrize('value', [None, 'x', {'accent': 'red'}, {'title_font': "x';} body{color:red"},
                                   {**THEME, 'accent_soft': None, 'title_font': None}])
def test_an_invalid_theme_gives_the_charter(value):
    assert clean_theme(value) is None


def test_a_half_theme_keeps_only_what_is_valid():
    assert clean_theme({**THEME, 'accent': 'url(x)'}) == {**dict.fromkeys(THEME), 'title_font': 'Tektur'}
    assert json.dumps(clean_theme(THEME)) == json.dumps(THEME)


def test_title_fonts_are_self_hosted_cover_french_and_carry_their_ofl_licence():
    """DAU-20 : chaque police de la liste est servie par le hub (pas de CDN), couvre les lettres accentuées du français et
    est sous OFL 1.1 sans nom réservé."""
    import re
    from pathlib import Path
    from fontTools.ttLib import TTFont
    source = Path(__file__).resolve().parents[1] / 'frontend' / 'src'
    css = (source / 'title-fonts.css').read_text()
    families = ['Cormorant SC', 'IM Fell English SC', 'Grenze Gotisch', 'Texturina', 'Sancreek', 'Tektur', 'Exo 2']
    assert re.findall(r"font-family:'([^']+)'", css) == families
    assert "import './title-fonts.css';" in (source / 'main.tsx').read_text()
    for family in families:
        file = re.search(rf"font-family:'{family}';[^}}]*url\(\./fonts/([\w-]+\.woff2)\)", css).group(1)
        cmap = TTFont(source / 'fonts' / file).getBestCmap()
        assert [c for c in 'àâäæçéèêëîïôöœùûüÿÀÂÄÆÇÉÈÊËÎÏÔÖŒÙÛÜ' if ord(c) not in cmap] == [], family
        licence = (source / 'fonts' / f"OFL-{family.replace(' ', '')}.txt").read_text()
        assert 'SIL OPEN FONT LICENSE Version 1.1' in licence and 'with Reserved Font Name' not in licence
