"""Real HTTP servers for hub, characters and codex browser SSO integration."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import atexit

root = Path(__file__).resolve().parents[3]
for project in ('rpg-characters', 'rpg-codex'):
    sys.path.insert(0, str(root/project))
from server import app as hub
from rpg_characters.api.app import create_app as character_app
from rpg_characters.config import Settings as CharacterSettings
from rpg_characters.core.sso import SSOSettings as CharacterSSO
from rpg_codex.api.app import create_app as codex_app
from rpg_codex.config import Settings as CodexSettings
from rpg_codex.core.sso import SSOSettings as CodexSSO

workspace = TemporaryDirectory(prefix='rpg-sso-e2e-')
atexit.register(workspace.cleanup)
path = Path(workspace.name)
origin = 'http://127.0.0.1:8765'
characters = character_app(CharacterSettings(data_dir=path/'characters', development=True, issuer=origin,
                    jwks_url=origin+'/.well-known/jwks.json'),
                    sso_settings=CharacterSSO('characters', path/'characters', True, 'http://127.0.0.1:8766', origin))
codex = codex_app(CodexSettings(data_dir=path/'codex', development=True, issuer=origin,
                    jwks_url=origin+'/.well-known/jwks.json'),
                    sso_settings=CodexSSO('codex', path/'codex', True, 'http://127.0.0.1:8767', origin))
admin, cookie = hub.state.accounts.login('admin', 'A-private-long-password', 'sso-e2e')
for service, port in [('characters', 8766), ('codex', 8767)]:
    hub.state.issuer.register_ui(admin.id, cookie, service, f'http://127.0.0.1:{port}/auth/callback')
