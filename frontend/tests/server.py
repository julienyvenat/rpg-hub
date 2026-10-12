"""Temporary E2E app: real hub authentication, injected external dependencies."""
from tempfile import TemporaryDirectory
from pathlib import Path
import atexit

from rpg_hub.api.app import create_app
from rpg_hub.config import Settings


class Dependencies:
    def universe(self, *args): pass
    def character(self, *args): pass


data = TemporaryDirectory(prefix='rpg-hub-e2e-')
atexit.register(data.cleanup)
path = Path(data.name)
app = create_app(Settings(path, 'sqlite:///'+str(path/'hub.sqlite'),
                         origin='http://127.0.0.1:8765', development=True), dependencies=Dependencies())
admin = app.state.accounts.bootstrap('admin', 'A-private-long-password')
app.state.accounts.register('alice', 'A-private-long-password', app.state.accounts.invite(admin.id))
