"""The same JWT and current account/client checks serve REST and MCP."""
from sqlmodel import Session

from rpg_hub.core.accounts import AccountError, User
from .issuer import ServiceClient
from .reference import InvalidIdentity, verify_token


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

    def bearer(self, token):
        try:
            actor = verify_token(token, self.issuer.jwks(), issuer=self.settings.origin,
                                 audience='rpg-hub', development=self.settings.development)
        except InvalidIdentity:
            raise AccountError('unauthorized', 401) from None
        return self.current(actor)
