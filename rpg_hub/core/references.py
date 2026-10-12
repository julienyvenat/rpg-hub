"""Canonical inter-service references shared by API and domain policies."""
import re

from .accounts import AccountError

CHARACTER_PATTERN = r'^characters:character/[a-z0-9]+(?:[_-][a-z0-9]+)*$'


def character_reference(value):
    if not isinstance(value, str) or len(value) > 128 or not re.fullmatch(CHARACTER_PATTERN, value):
        raise AccountError('invalid_reference', 422)
    return value
