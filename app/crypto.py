"""Encryption of personal data (Person fields). AES-256-GCM with a data key held only in memory.

The key is loaded by app.auth after the admin logs in (it is stored wrapped in AdminAccount).
Until then the app is "locked": personal data cannot be read or written.
"""
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_key: bytes | None = None


class LockedError(Exception):
    """Personal data was needed but the data key is not loaded (no admin login since start)."""


def set_key(key: bytes | None):
    global _key
    _key = key


def is_unlocked() -> bool:
    return _key is not None


def encrypt(text: str | None) -> bytes | None:
    if text is None or text == "":
        return None
    if _key is None:
        raise LockedError
    nonce = os.urandom(12)
    return nonce + AESGCM(_key).encrypt(nonce, text.encode(), None)


def decrypt(blob: bytes | None) -> str:
    if not blob:
        return ""
    if _key is None:
        raise LockedError
    return AESGCM(_key).decrypt(blob[:12], blob[12:], None).decode()
