import asyncio
from datetime import timedelta
import json
import os
from pathlib import Path
import sys
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
import pytest
from sqlmodel import Session

from rpg_hub.core.accounts import now
from rpg_hub.identity.issuer import ServiceClient
from rpg_hub.mcp.server import create_mcp
from test_sessions import setup, plan, ORIGIN, PASSWORD


def call(client, name, arguments=None, headers=None):
    response = client.post('/mcp', headers={'Accept': 'application/json, text/event-stream', **(headers or {})},
        json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': name, 'arguments': arguments or {}}})
    assert response.status_code == 200, response.text
    return response.json()['result']


def token(app, username, audience='rpg-hub'):
    _, cookie = app.state.accounts.login(username, PASSWORD, 'mcp-test')
    return {'Authorization': 'Bearer '+app.state.issuer.user_token(cookie, audience)['access_token']}


def machine(app, gm, campaign, scopes=('hub:read', 'hub:append'), service='gm-agents'):
    _, cookie = app.state.accounts.login('admin', PASSWORD, 'machine-test')
    secret = app.state.issuer.register_service(gm['sub'], cookie, service, {'rpg-hub': list(scopes)}, {campaign.id: 'gm'})
    return {'Authorization': 'Bearer '+app.state.issuer.service_token(service, secret, 'rpg-hub', list(scopes))['access_token']}


def assert_error(result, code):
    assert result['isError'] is True and result['structuredContent']['error']['code'] == code
    UUID(result['structuredContent']['request_id'])
    assert isinstance(result['structuredContent']['error']['details'], list)


def test_http_mcp_and_rest_projections_and_idempotent_append_are_identical(setup):
    app, (gm, alice, outsider), campaign = setup
    game = plan(app, gm, campaign)
    app.state.issuer.rotate()
    with TestClient(app, base_url=ORIGIN) as client:
        headers = machine(app, gm, campaign)
        ident = campaign.id.split('/')[1]
        mcp = call(client, 'get_campaign', {'ident': ident, 'lang': 'fr'}, headers)
        assert not mcp.get('isError', False)
        assert mcp['structuredContent'] == client.get('/api/v1/campaigns/'+ident+'?lang=fr', headers=headers).json()
        app.state.sessions.update(gm, game.id, 1, state='open')
        app.state.campaigns.assign(alice, campaign.id, 'characters:character/alice')
        app.state.sessions.presence(alice, game.id, 'characters:character/alice')
        ident = game.id.split('/')[1]
        context = call(client, 'get_session_context', {'ident': ident, 'lang': 'fr', 'limit': 1}, headers)
        assert context['structuredContent'] == client.get('/api/v1/sessions/'+ident+'/context?lang=fr&limit=1', headers=headers).json()
        body = {'event_id': str(uuid4()), 'type': 'roll', 'text': '20', 'data': {'source_ref': 'rules:roll/demo', 'attribution': 'Original'}}
        appended = call(client, 'append_log', {'ident': ident, 'body': body}, headers)
        assert not appended.get('isError', False)
        rest = client.post('/api/v1/sessions/'+ident+'/journal', json=body, headers=headers)
        assert rest.status_code == 201 and rest.json() == appended['structuredContent']
        assert_error(call(client, 'append_log', {'ident': ident, 'body': body | {'text': 'Changed'}}, headers), 'conflict')
        second = plan(app, gm, campaign)
        assert call(client, 'append_log', {'ident': second.id.split('/')[1], 'body': body}, headers)['structuredContent']['sequence'] == 1
        assert app.state.journal.list(gm, game.id)[1] == 1
        # Mémoire de campagne : gm-agents relit le journal d'une séance de MJ humain, même projection que REST.
        secret = {'event_id': str(uuid4()), 'type': 'message', 'text': 'Note du MJ', 'visibility': 'gm'}
        assert not call(client, 'append_log', {'ident': ident, 'body': secret}, headers).get('isError', False)
        log = call(client, 'read_log', {'ident': ident, 'limit': 1, 'offset': 1}, headers)
        assert log['structuredContent'] == client.get('/api/v1/sessions/'+ident+'/journal?limit=1&offset=1', headers=headers).json()
        assert log['structuredContent']['total'] == 2 and log['structuredContent']['items'][0]['text'] == 'Note du MJ'


def test_http_scopes_cookie_refusal_validation_and_correlation(setup):
    app, (gm, alice, outsider), campaign = setup
    game = plan(app, gm, campaign)
    app.state.issuer.rotate()
    with TestClient(app, base_url=ORIGIN) as client:
        headers = machine(app, gm, campaign, ('hub:read',))
        args = {'ident': game.id.split('/')[1], 'body': {'event_id': str(uuid4()), 'type': 'message', 'text': 'SECRET_SENTINEL'}}
        assert_error(call(client, 'append_log', args, headers), 'forbidden')
        assert_error(call(client, 'get_campaign', {'ident': campaign.id.split('/')[1]}, token(app, 'admin', 'rpg-characters')), 'unauthorized')
        login = client.post('/api/v1/auth/login', headers={'Origin': ORIGIN}, json={'username': 'admin', 'password': PASSWORD})
        assert login.status_code == 200
        ident = str(uuid4())
        result = call(client, 'get_campaign', {'ident': campaign.id.split('/')[1]}, {'X-Request-ID': ident})
        assert_error(result, 'unauthorized')
        assert result['structuredContent']['request_id'] == ident
        for name, invalid in (
            ('get_campaign', {'ident': 'SECRET_SENTINEL'}),
            ('get_session_context', {'ident': game.id.split('/')[1], 'limit': 0}),
            ('get_session_context', {'ident': game.id.split('/')[1], 'limit': True}),
            ('get_session_context', {'ident': game.id.split('/')[1], 'lang': 'SECRET_SENTINEL'}),
            ('get_campaign', {'ident': campaign.id.split('/')[1], 'unexpected': 'SECRET_SENTINEL'}),
            ('append_log', args | {'body': args['body'] | {'sender_ref': 'SECRET_SENTINEL'}})):
            error = call(client, name, invalid, headers)
            assert_error(error, 'validation_error')
            assert 'SECRET_SENTINEL' not in json.dumps(error)
        unknown = call(client, 'SECRET_SENTINEL', {}, headers)
        assert_error(unknown, 'not_found')
        assert 'SECRET_SENTINEL' not in json.dumps(unknown)
        blocked = client.post('/mcp', headers={'Host': 'evil.test', 'Accept': 'application/json, text/event-stream'}, json={'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'})
        assert blocked.status_code in (403, 421)
        assert client.post('/mcp', headers={'Accept': 'application/json, text/event-stream', 'Origin': 'https://evil.test'}, json={'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'}).status_code == 403


def test_mcp_rechecks_user_exclusion_and_machine_allocation_grants_revocation(setup):
    app, (gm, alice, outsider), campaign = setup
    game = plan(app, gm, campaign)
    app.state.issuer.rotate()
    cid = campaign.id.split('/')[1]; sid = game.id.split('/')[1]
    with TestClient(app, base_url=ORIGIN) as client:
        user = token(app, 'alice')
        assert not call(client, 'get_campaign', {'ident': cid}, user).get('isError', False)
        app.state.campaigns.remove(gm, campaign.id, alice['sub'])
        assert_error(call(client, 'get_campaign', {'ident': cid}, user), 'not_found')
        assert_error(call(client, 'get_session_context', {'ident': sid}, user), 'not_found')
        assert_error(call(client, 'get_campaign', {'ident': cid}, token(app, 'outside')), 'not_found')
        headers = machine(app, gm, campaign)
        body = {'event_id': str(uuid4()), 'type': 'message', 'text': 'Event'}
        with Session(app.state.accounts.engine) as db:
            service = db.get(ServiceClient, 'gm-agents'); service.campaigns = {}; db.add(service); db.commit()
        assert_error(call(client, 'get_campaign', {'ident': cid}, headers), 'not_found')
        assert_error(call(client, 'get_session_context', {'ident': sid}, headers), 'not_found')
        assert_error(call(client, 'append_log', {'ident': sid, 'body': body}, headers), 'not_found')
        with Session(app.state.accounts.engine) as db:
            service = db.get(ServiceClient, 'gm-agents'); service.campaigns = {campaign.id: 'gm'}; service.grants = {'rpg-hub': ['hub:read']}; db.add(service); db.commit()
        assert_error(call(client, 'get_campaign', {'ident': cid}, headers), 'unauthorized')
        with Session(app.state.accounts.engine) as db:
            service = db.get(ServiceClient, 'gm-agents'); service.active = False; db.add(service); db.commit()
        assert_error(call(client, 'get_campaign', {'ident': cid}, headers), 'unauthorized')
        foreign = machine(app, gm, campaign, service='codex')
        assert_error(call(client, 'append_log', {'ident': sid, 'body': body}, foreign), 'forbidden')
        player = token(app, 'admin')
        assert not call(client, 'append_log', {'ident': sid, 'body': body}, player).get('isError', False)


def test_stdio_token_file_reloaded_per_call_permissions_symlink_fifo_and_data_bounds(setup, tmp_path, monkeypatch):
    app, (gm, alice, outsider), campaign = setup
    app.state.issuer.rotate()
    path = tmp_path/'access.token'
    path.write_text(machine(app, gm, campaign)['Authorization'].removeprefix('Bearer ')); path.chmod(0o600)
    monkeypatch.setenv('RPG_TOKEN_FILE', str(path))
    server = create_mcp(app, transport='stdio')
    arguments = {'ident': campaign.id.split('/')[1]}
    assert not asyncio.run(server.call_tool('get_campaign', arguments)).is_error
    path.write_text('SECRET_SENTINEL')
    invalid = asyncio.run(server.call_tool('get_campaign', arguments))
    assert invalid.is_error and invalid.structured_content['error']['code'] == 'unauthorized'
    assert 'SECRET_SENTINEL' not in json.dumps(invalid.structured_content)
    path.write_text(machine(app, gm, campaign)['Authorization'].removeprefix('Bearer ')); path.chmod(0o644)
    assert asyncio.run(server.call_tool('get_campaign', arguments)).is_error
    path.chmod(0o600)
    alias = tmp_path/'alias.token'; alias.symlink_to(path)
    monkeypatch.setenv('RPG_TOKEN_FILE', str(alias))
    assert asyncio.run(server.call_tool('get_campaign', arguments)).is_error
    alias.unlink(); os.mkfifo(alias, 0o600)
    assert asyncio.run(server.call_tool('get_campaign', arguments)).is_error
    monkeypatch.setenv('RPG_TOKEN_FILE', str(path))
    game = plan(app, gm, campaign)
    body = {'event_id': str(uuid4()), 'type': 'message', 'text': 'Event', 'data': {'blob': 'x'*32769}}
    result = asyncio.run(server.call_tool('append_log', {'ident': game.id.split('/')[1], 'body': body}))
    assert result.is_error and result.structured_content['error']['code'] == 'validation_error'


def test_stdio_token_file_read_by_rpg_kit_refuses_unsafe_directory_and_relative_dot(setup, tmp_path, monkeypatch):
    app, (gm, alice, outsider), campaign = setup
    app.state.issuer.rotate()
    folder = tmp_path/'secrets'; folder.mkdir(mode=0o700)
    path = folder/'access.token'
    path.write_text(machine(app, gm, campaign)['Authorization'].removeprefix('Bearer ')); path.chmod(0o600)
    monkeypatch.setenv('RPG_TOKEN_FILE', str(path))
    server = create_mcp(app, transport='stdio')
    arguments = {'ident': campaign.id.split('/')[1]}
    assert not asyncio.run(server.call_tool('get_campaign', arguments)).is_error
    folder.chmod(0o770)
    refused = asyncio.run(server.call_tool('get_campaign', arguments))
    assert refused.is_error and refused.structured_content['error']['code'] == 'unauthorized'
    folder.chmod(0o700)
    monkeypatch.setenv('RPG_TOKEN_FILE', str(folder)+'/./access.token')
    refused = asyncio.run(server.call_tool('get_campaign', arguments))
    assert refused.is_error and refused.structured_content['error']['code'] == 'unauthorized'


def test_stdio_real_protocol_unique_safe_logs_and_authenticated_append(setup, tmp_path):
    app, (gm, alice, outsider), campaign = setup
    game = plan(app, gm, campaign)
    app.state.issuer.rotate()
    path = tmp_path/'stdio.token'
    path.write_text(machine(app, gm, campaign)['Authorization'].removeprefix('Bearer ')); path.chmod(0o600)
    async def run():
        env = {**os.environ, 'HUB_DATA_DIR': str(app.state.settings.data_dir),
               'HUB_DATABASE_URL': app.state.settings.database_url, 'HUB_ORIGIN': ORIGIN, 'RPG_TOKEN_FILE': str(path)}
        params = StdioServerParameters(command=sys.executable, args=['-m', 'rpg_hub.cli', 'mcp'], env=env)
        with (tmp_path/'events.log').open('w') as logs:
            async with stdio_client(params, errlog=logs) as (reader, writer):
                async with ClientSession(reader, writer) as session:
                    await session.initialize()
                    tools = await session.list_tools()
                    assert {t.name for t in tools.tools} == {'get_campaign', 'get_session_context', 'append_log', 'get_character_engagement',
                            'get_memory_overview', 'search_memory', 'get_memory_entry', 'record_memory', 'add_memory', 'correct_memory',
                            'read_log', 'get_table_limits'}
                    assert not (await session.call_tool('get_campaign', {'ident': campaign.id.split('/')[1]})).is_error
                    body = {'event_id': str(uuid4()), 'type': 'message', 'text': 'SECRET_SENTINEL'}
                    assert not (await session.call_tool('append_log', {'ident': game.id.split('/')[1], 'body': body})).is_error
                    path.write_text('SECRET_SENTINEL')
                    failed = await session.call_tool('get_session_context', {'ident': game.id.split('/')[1]})
                    assert failed.is_error and failed.structured_content['error']['code'] == 'unauthorized'
    asyncio.run(asyncio.wait_for(run(), timeout=30))
    logs = (tmp_path/'events.log').read_text()
    assert 'SECRET_SENTINEL' not in logs
    records = [json.loads(line) for line in logs.splitlines() if line.startswith('{')]
    events = [r for r in records if r['event'] == 'mcp_tool']
    assert len(events) == 3 and len({str(UUID(r['request_id'])) for r in events}) == 3
    assert all(r['service'] == 'rpg-hub' and r['timestamp'].endswith('Z') for r in events)
    assert app.state.journal.list(gm, game.id)[1] == 1


def test_rest_api_strict_filters_versions_language_and_safe_response_fields(setup):
    app, (gm, alice, outsider), campaign = setup
    game = plan(app, gm, campaign)
    app.state.issuer.rotate()
    with TestClient(app, base_url=ORIGIN) as client:
        auth = token(app, 'admin')
        cid = campaign.id.split('/')[1]; sid = game.id.split('/')[1]
        for route in ('/api/v1/campaigns', '/api/v1/campaigns/'+cid,
                      '/api/v1/campaigns/'+cid+'/sessions', '/api/v1/sessions/'+sid+'/context',
                      '/api/v1/sessions/'+sid+'/journal'):
            response = client.get(route+'?SECRET_SENTINEL=1', headers=auth)
            assert response.status_code == 422
            assert response.json()['error']['code'] == 'validation_error'
            assert 'SECRET_SENTINEL' not in response.text
        assert client.get('/api/v1/campaigns?lang=de', headers=auth).status_code == 422
        assert client.get('/api/v1/campaigns?limit=1&limit=2', headers=auth).status_code == 422
        body = {'names': {'en': 'New'}, 'gm_type': 'human', 'expected_version': True}
        assert client.patch('/api/v1/campaigns/'+cid, json=body, headers=auth).status_code == 422
        context = client.get('/api/v1/sessions/'+sid+'/context', headers=auth).json()
        assert 'owner_sub' not in str(context) and 'password_hash' not in str(context)
        assert client.get('/api/openapi.json').json()['paths']['/api/v1/sessions/{ident}/journal']['post']['requestBody']
        too_large = client.post('/mcp', headers={'Accept': 'application/json, text/event-stream'}, content=b' '*262145)
        assert too_large.status_code == 413
