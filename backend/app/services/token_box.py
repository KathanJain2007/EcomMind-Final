"""Encrypts the access tokens sellers give EcomMind.

CONNECTION_KEYS holds one or more Fernet keys (AES-128-CBC with an HMAC), newest first, separated by commas.
To change the key, put a new one in front: new tokens use it at once, and older ones are re-encrypted the next
time they are used. Remove the old key a week later. Make a key with:

    python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
"""
from __future__ import annotations

from typing import Optional

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from ..config import settings
from ..errors import ApiError


class Unreadable(Exception):
    """No key we hold opens this token."""


def _keys() -> list[Fernet]:
    try:
        return [Fernet(k.strip()) for k in settings.connection_keys.split(",") if k.strip()]
    except ValueError:
        return []


def ready() -> bool:
    return bool(_keys())


def seal(token: str) -> str:
    keys = _keys()
    if not keys:
        raise ApiError(503, "connections_not_configured", "Connecting stores isn't switched on yet on this site.")
    return keys[0].encrypt(token.encode()).decode()


def open_(sealed: Optional[str]) -> str:
    keys = _keys()
    if not keys or not sealed:
        raise Unreadable
    try:
        return MultiFernet(keys).decrypt(sealed.encode()).decode()
    except InvalidToken:
        raise Unreadable from None


def is_current(sealed: str) -> bool:
    """Whether it was sealed with the newest key."""
    try:
        _keys()[0].decrypt(sealed.encode())
        return True
    except (InvalidToken, IndexError):
        return False
