"""Hub token verification: rpg_kit.identity plus the hub-only table presence claims.

The hub verifies its own tokens against its local JWKS (no remote fetch). rpg-kit
checks the platform contract; the presence claims (`purpose`, `session_ref`,
`browser_ref`, `character_ref`) only exist in hub-issued presence grants and are
checked here, on top of rpg-kit, exactly as the former local reference did.
"""
from __future__ import annotations

import re
from typing import Any
from uuid import UUID

from rpg_kit import identity as kit
from rpg_kit.identity import InvalidIdentity

__all__ = ['InvalidIdentity', 'validate_claims', 'validate_presence_claims', 'verify_token']

PRESENCE_FIELDS = ('purpose', 'session_ref', 'browser_ref', 'character_ref')
BROWSER_REF = re.compile(r'[0-9a-f]{64}\Z')
CHARACTER_REF = re.compile(r'characters:character/[a-z0-9]+(?:[_-][a-z0-9]+)*\Z')


def validate_presence_claims(claims: dict[str, Any]) -> None:
    """Presence claims are only valid on a user `table_presence` grant for rpg-hub with `hub:state`."""
    if not any(field in claims for field in PRESENCE_FIELDS):
        return
    try:
        ref = claims.get('session_ref')
        character = claims.get('character_ref')
        if (claims.get('purpose') != 'table_presence' or claims.get('token_use') != 'user'
                or claims.get('aud') != 'rpg-hub' or claims.get('scope') != ['hub:state']
                or not isinstance(ref, str) or ref != 'session/'+str(UUID(ref.removeprefix('session/')))
                or not isinstance(claims.get('browser_ref'), str) or not BROWSER_REF.match(claims['browser_ref'])
                or character is not None and (not isinstance(character, str) or not CHARACTER_REF.match(character))):
            raise InvalidIdentity('Invalid identity')
    except InvalidIdentity:
        raise
    except Exception:
        raise InvalidIdentity('Invalid identity') from None


def validate_claims(claims: dict[str, Any]) -> None:
    kit.validate_claims(claims)
    validate_presence_claims(claims)


def verify_token(token: str, jwks: dict[str, Any], *, issuer: str,
                 audience: str, development: bool = False) -> dict[str, Any]:
    """rpg_kit.identity.verify_token against the hub's own JWKS, then the presence claims."""
    claims = kit.verify_token(token, jwks, issuer=issuer, audience=audience, development=development)
    validate_presence_claims(claims)
    return claims
