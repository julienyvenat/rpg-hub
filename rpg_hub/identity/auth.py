"""The same JWT and current account/client checks serve REST and MCP."""
from sqlmodel import Session

from rpg_hub.core.accounts import AccountError, User, BrowserSession, now, utc
from rpg_hub.core.observability import bind
from .issuer import ServiceClient
from .claims import InvalidIdentity, verify_token


class HubIdentity:
    def __init__(self, accounts, issuer, settings):
        self.accounts, self.issuer, self.settings = accounts, issuer, settings

    def current(self, actor):
        with Session(self.accounts.engine) as db:
            if actor['token_use'] == 'service':
                client = db.get(ServiceClient, actor['sub'].removeprefix('service/'))
                if client is None or not client.active or any(scope not in client.grants.get('rpg-hub', []) for scope in actor['scope']):
                    raise AccountError('unauthorized', 401)
            else:
                user = db.get(User, actor['sub'])
                if user is None or not user.active:
                    raise AccountError('unauthorized', 401)
        return actor

    def bearer(self, token, *, allow_presence=False):
        try:
            actor = verify_token(token, self.issuer.jwks(), issuer=self.settings.origin,
                                 audience='rpg-hub', development=self.settings.development)
        except InvalidIdentity:
            raise AccountError('unauthorized', 401) from None
        self.current(actor)
        bind(user_id=actor['sub'])
        if actor.get('purpose') is not None:
            if not allow_presence:
                raise AccountError('forbidden',403)
            with Session(self.accounts.engine) as db:
                browser=db.get(BrowserSession,actor['browser_ref'])
                if browser is None or browser.user_id!=actor['sub'] or browser.revoked or utc(browser.expires_at)<=now():
                    raise AccountError('unauthorized',401)
                user=db.get(User,actor['sub'])
                bound=self.issuer.presence_binding(db,user,actor['session_ref'],actor['browser_ref'])
                if bound['character_ref']!=actor.get('character_ref'):
                    raise AccountError('character_assignment_required',422)
        return actor
