#!/usr/bin/env python3
"""Isolated local image acceptance check; requires Python 3 and Docker, no SDK.

Never deploys Compose/Traefik. Removes only resources created by this invocation.
Generated credentials stay in memory or a temporary private environment file.
"""
import argparse
import json
import os
from pathlib import Path
import pty
import re
import secrets
import select
import subprocess
import tempfile
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4


def docker(*args, stdin=None, timeout=180, check=True):
    result = subprocess.run(['docker', *args], input=stdin, text=True,
                            capture_output=True, timeout=timeout)
    if check and result.returncode:
        # Captured output can contain credentials: deliberately do not echo it.
        raise RuntimeError('Docker command failed: '+args[0])
    return (result.stdout+result.stderr if args[0] == 'logs' else result.stdout).strip()


def bootstrap(container, password):
    master, slave = pty.openpty()
    process = subprocess.Popen(['docker', 'exec', '-it', container, 'rpg-hub',
                                'bootstrap-admin'], stdin=slave, stdout=slave, stderr=slave)
    os.close(slave)
    received = b''
    try:
        for prompt, answer in [(b'Username: ', 'smoke-admin'), (b'Password: ', password),
                               (b'Confirm password: ', password)]:
            deadline = time.monotonic()+30
            while prompt not in received:
                if time.monotonic() > deadline:
                    raise RuntimeError('Bootstrap terminal timeout')
                if select.select([master], [], [], 1)[0]:
                    received += os.read(master, 8192)
            received = b''
            os.write(master, (answer+'\n').encode())
        deadline = time.monotonic()+30
        while process.poll() is None:
            if time.monotonic() > deadline:
                raise RuntimeError('Bootstrap completion timeout')
            if select.select([master], [], [], .2)[0]:
                try:
                    received += os.read(master, 8192)
                except OSError:
                    break
        assert process.wait(timeout=5) == 0 and b'Created: user/' in received
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        os.close(master)


FIXTURE = '''
import json
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
from sqlalchemy import text
from sqlmodel import Session,select
from rpg_hub.api.app import create_app
from rpg_hub.core.accounts import User,now,AccountError
app=create_app()
with Session(app.state.accounts.engine) as db:
    user=db.exec(select(User).where(User.username=='smoke-admin')).one()
    from pathlib import Path
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    import rpg_hub.migrations as migrations
    config=Config();config.set_main_option('script_location',str(Path(migrations.__file__).parent))
    head=ScriptDirectory.from_config(config).get_current_head()
    assert head and db.execute(text('SELECT version_num FROM alembic_version')).scalar()==head
    if app.state.accounts.engine.dialect.name=='postgresql':
        assert int(db.execute(text('SHOW server_version_num')).scalar())//10000==16
actor={'sub':user.id,'token_use':'user','scope':['hub:read','hub:write','hub:state','hub:append'],'campaigns':{}}
campaign=app.state.campaigns.create(actor,{'en':'Docker smoke'},'codex:universe/smoke','dnd5e-srd-5.2.1','human')
game=app.state.sessions.plan(actor,campaign.id,{'en':'Docker session'},now())
def opening(_):
    try: return app.state.sessions.update(actor,game.id,1,state='open').version
    except AccountError as error: return error.status
with ThreadPoolExecutor(max_workers=2) as pool:
    assert sorted(pool.map(opening,range(2)))==[2,409]
event=str(uuid4())
def append(_):
    return app.state.journal.append(actor,game.id,event_id=event,type='roll',text='20').id
with ThreadPoolExecutor(max_workers=4) as pool:
    assert len(set(pool.map(append,range(4))))==1
def unique(_):
    return app.state.journal.append(actor,game.id,event_id=str(uuid4()),type='narration',text='smoke-private-sentinel',visibility='gm').sequence
with ThreadPoolExecutor(max_workers=4) as pool:
    assert sorted(pool.map(unique,range(8)))==list(range(2,10))
print(json.dumps({'session':game.id.split('/')[-1],'total':9,'head':head}))
app.state.accounts.close()
'''


def repository_head():
    """Expected Alembic head read from the repository's migration files (stdlib only)."""
    versions = Path(__file__).resolve().parent.parent/'rpg_hub'/'migrations'/'versions'
    revisions, parents = set(), set()
    for path in versions.glob('*.py'):
        text = path.read_text()
        revision = re.search(r'^revision(?:: str)?\s*=\s*[\'"]([^\'"]+)[\'"]', text, re.M)
        if revision:
            revisions.add(revision.group(1))
            parents.update(re.findall(r'^down_revision(?:: [^=]+)?\s*=\s*[\'"]([^\'"]+)[\'"]', text, re.M))
    heads = revisions-parents
    if len(heads) != 1:
        raise RuntimeError('Expected exactly one Alembic head in the repository, found: '+repr(sorted(heads)))
    return heads.pop()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image', default='rpg-hub:smoke09')
    args = parser.parse_args()
    print('Image:', docker('image', 'inspect', args.image, '--format', '{{.Id}}'), flush=True)
    if not docker('image', 'ls', '-q', 'postgres:16-bookworm'):
        docker('pull', 'postgres:16-bookworm', timeout=600)
    prefix = 'rpg-hub-smoke-'+uuid4().hex[:12]
    containers, volumes = [], []
    network = None
    with tempfile.TemporaryDirectory(prefix=prefix) as temporary:
        try:
            docker('network', 'create', prefix)
            network = prefix
            for mode in ('sqlite', 'postgres'):
                print(mode+': starting isolated checks', flush=True)
                password = secrets.token_urlsafe(32)
                environment = Path(temporary)/('env-'+mode)
                environment.touch(mode=0o600)
                env = ['HUB_ORIGIN=https://hub.smoke.invalid', 'HUB_DEVELOPMENT=false',
                       'HUB_REGISTRATION_ENABLED=false']
                if mode == 'postgres':
                    database = prefix+'-db'
                    volume = prefix+'-pg'
                    docker('volume', 'create', volume)
                    volumes.append(volume)
                    database_environment = Path(temporary)/'env-database'
                    database_environment.touch(mode=0o600)
                    database_environment.write_text('POSTGRES_USER=hub\nPOSTGRES_DB=hub\nPOSTGRES_PASSWORD='+password+'\n')
                    containers.append(database)
                    database_run = ['run', '-d', '--name', database, '--network', network,
                                    '--env-file', str(database_environment), '--mount',
                                    'source='+volume+',target=/var/lib/postgresql/data', 'postgres:16-bookworm']
                    docker(*database_run)

                    def database_ready():
                        deadline = time.monotonic()+90
                        while 'accepting connections' not in docker('exec', database, 'pg_isready', '-h', '127.0.0.1', '-U', 'hub', '-d', 'hub', check=False):
                            if time.monotonic() > deadline:
                                raise RuntimeError('PostgreSQL readiness timeout')
                            time.sleep(1)

                    database_ready()
                    env.append('HUB_DATABASE_URL=postgresql+psycopg://hub:'+password+'@'+database+':5432/hub')
                environment.write_text('\n'.join(env)+'\n')
                volume = prefix+'-'+mode
                docker('volume', 'create', volume)
                volumes.append(volume)
                container = prefix+'-hub-'+mode
                run = ['run', '-d', '--name', container, '--network', network,
                       '--read-only', '--tmpfs', '/tmp:rw,nosuid,size=128m', '--cap-drop', 'ALL',
                       '--security-opt', 'no-new-privileges:true', '--publish', '127.0.0.1::8000',
                       '--mount', 'source='+volume+',target=/var/hub', '--env-file', str(environment), args.image]
                # Migrate the empty persistent database before starting the server.
                docker('run', '--rm', '--network', network, '--read-only', '--tmpfs', '/tmp',
                       '--mount', 'source='+volume+',target=/var/hub', '--env-file', str(environment),
                       args.image, 'rpg-hub', 'db-upgrade')
                containers.append(container)
                docker(*run)

                def ready():
                    deadline = time.monotonic()+100
                    while docker('inspect', container, '--format', '{{.State.Health.Status}}') != 'healthy':
                        if time.monotonic() > deadline:
                            raise RuntimeError('Hub healthcheck timeout: '+mode)
                        time.sleep(1)
                    port = docker('port', container, '8000/tcp')
                    assert re.fullmatch(r'127\.0\.0\.1:\d+', port)
                    return 'http://'+port

                base = ready()

                def http(path, data=None, cookie=None):
                    headers = {'Origin': 'https://hub.smoke.invalid'}
                    if cookie:
                        headers['Cookie'] = cookie
                    if data is not None:
                        headers['Content-Type'] = 'application/json'
                    request = Request(base+path, headers=headers,
                                      data=json.dumps(data).encode() if data is not None else None)
                    try:
                        with urlopen(request, timeout=10) as response:
                            return response.status, response.read(), response.headers
                    except HTTPError as error:
                        return error.code, error.read(), error.headers

                assert http('/healthz')[0] == 200
                status, page, _ = http('/login')
                assert status == 200
                assets = re.findall(r'(?:src|href)="(/assets/[^\"]+)"', page.decode())
                assert assets and all(http(asset)[0] == 200 for asset in assets)
                assert docker('inspect', container, '--format', '{{.HostConfig.ReadonlyRootfs}}') == 'true'
                docker('exec', container, 'python', '-c',
                       "import os,errno; assert os.geteuid()==10001; "
                       "exec(\"try:\\n open('/app/readonly-check','w')\\nexcept OSError as e:\\n assert e.errno==errno.EROFS\\nelse:\\n raise AssertionError('writable rootfs')\")")
                bootstrap(container, password)
                fixture = json.loads(docker('exec', '-i', container, 'python', '-', stdin=FIXTURE))
                # The image must carry the repository's current head (catches a stale image).
                assert fixture['head'] == repository_head(), 'Image Alembic head differs from repository'
                kids = []
                for _ in range(2):
                    docker('exec', container, 'rpg-hub', 'identity-rotate')
                    keys = json.loads(http('/.well-known/jwks.json')[1])['keys']
                    assert all(not set(key) & {'d', 'p', 'q', 'dp', 'dq', 'qi'} for key in keys)
                    kids.append({key['kid'] for key in keys})
                assert kids[0] < kids[1]
                docker('exec', container, 'python', '-c',
                       "import os,stat; from pathlib import Path; p=Path('/var/hub/identity-private'); "
                       "assert stat.S_IMODE(p.stat().st_mode)==0o700; "
                       "assert all(stat.S_IMODE(f.stat().st_mode)==0o600 for f in p.glob('*.pem'))")
                for path in ('/.env', '/var/hub/hub.sqlite', '/identity-private/'+next(iter(kids[1]))+'.pem',
                             '/var/hub/identity-private/'+next(iter(kids[1]))+'.pem'):
                    assert http(path)[0] == 404
                journal = '/api/v1/sessions/'+fixture['session']+'/journal'
                assert http(journal)[0] == 401

                def persisted():
                    status, _, headers = http('/api/v1/auth/login', {'username': 'smoke-admin', 'password': password})
                    assert status == 200
                    value = headers['Set-Cookie']
                    assert 'Secure' in value and 'HttpOnly' in value and 'SameSite=lax' in value
                    # Deliberate manual replay: Secure cookies cannot be sent by cookiejar on loopback HTTP.
                    cookie = value.split(';', 1)[0]
                    status, body, _ = http(journal, cookie=cookie)
                    assert status == 200 and json.loads(body)['total'] == fixture['total']
                    assert {key['kid'] for key in json.loads(http('/.well-known/jwks.json')[1])['keys']} == kids[1]
                    logs = docker('logs', container)
                    assert password not in logs and 'smoke-private-sentinel' not in logs

                persisted()
                docker('restart', container)
                base = ready()
                persisted()
                docker('rm', '-f', container)
                docker(*run)
                base = ready()
                persisted()
                if mode == 'postgres':
                    docker('restart', database)
                    database_ready()
                    persisted()
                    docker('rm', '-f', database)
                    docker(*database_run)
                    database_ready()
                    persisted()
                print(mode+': PASS migrations, frontend, nonroot/readonly, bootstrap, rotation, concurrency, private routes, restart/recreation persistence', flush=True)
        finally:
            for container in reversed(containers):
                docker('rm', '-f', container, check=False)
            for volume in reversed(volumes):
                docker('volume', 'rm', volume, check=False)
            if network:
                docker('network', 'rm', network, check=False)
            remaining = [name for name in containers if docker('container', 'inspect', name, '--format', '{{.Id}}', check=False)]
            remaining += [name for name in volumes if docker('volume', 'inspect', name, '--format', '{{.Name}}', check=False)]
            if network and docker('network', 'inspect', network, '--format', '{{.Id}}', check=False):
                remaining.append(network)
            if remaining:
                raise RuntimeError('Dedicated resources remain: '+', '.join(remaining))
            print('Dedicated resource cleanup: PASS', flush=True)


if __name__ == '__main__':
    main()
