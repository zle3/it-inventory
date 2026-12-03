"""Admin login: password hashing, data-key wrapping, signed session cookie, require_login.

Contract other modules rely on:
- require_login: FastAPI dependency; returns the admin username, or redirects (303) to /login
  (or to /setup when no admin account exists yet).

Design:
- One admin account (models.AdminAccount). Password stored as scrypt(password, password_salt).
- The data key that encrypts personal data is random, created at setup, and stored wrapped with
  AES-GCM under a key-encryption key scrypt(password, key_salt). It is unwrapped only at login and
  then held in memory by app.crypto.
- The session cookie is "<username>.<issued_at>.<hmac-sha256>" signed with a secret generated at
  process start, so a restart logs everyone out (the data key is gone from memory too).
"""
import hashlib
import hmac
import os
import re
import time

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import crypto
from app.db import get_db
from app.models import AdminAccount

COOKIE_NAME = "kotone_session"
SESSION_LIFETIME = 12 * 60 * 60  # seconds
MIN_PASSWORD_LENGTH = 12
USERNAME_RE = re.compile(r"^[A-Za-z0-9_\-]{1,80}$")
_WRAP_AAD = b"kotone-itsm data key v1"
_LEGACY_WRAP_AAD = b"it-inventory data key v1"  # keys wrapped before the rename; rewrapped at the next login

# Random per process: restarting the app invalidates every session. Rotated on logout and on a
# password change, so a copied or stolen cookie stops working then too (there is only one admin).
_SESSION_SECRET = os.urandom(32)


def rotate_session_secret():
    """Invalidate every session cookie issued so far."""
    global _SESSION_SECRET
    _SESSION_SECRET = os.urandom(32)


# ---- password hashing and key wrapping ---------------------------------------------------------

def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)


def hash_password(password: str, salt: bytes) -> bytes:
    return _scrypt(password, salt)


def verify_password(account: AdminAccount, password: str) -> bool:
    return hmac.compare_digest(_scrypt(password, account.password_salt), account.password_hash)


def wrap_key(data_key: bytes, password: str, key_salt: bytes) -> bytes:
    nonce = os.urandom(12)
    return nonce + AESGCM(_scrypt(password, key_salt)).encrypt(nonce, data_key, _WRAP_AAD)


def _unwrap(wrapped: bytes, password: str, key_salt: bytes) -> tuple[bytes, bool]:
    """(data key, wrapped under the legacy label). InvalidTag if the password is wrong."""
    aes = AESGCM(_scrypt(password, key_salt))
    try:
        return aes.decrypt(wrapped[:12], wrapped[12:], _WRAP_AAD), False
    except InvalidTag:
        return aes.decrypt(wrapped[:12], wrapped[12:], _LEGACY_WRAP_AAD), True


def unwrap_key(wrapped: bytes, password: str, key_salt: bytes) -> bytes:
    return _unwrap(wrapped, password, key_salt)[0]


# ---- account operations ------------------------------------------------------------------------

def get_account(db: Session) -> AdminAccount | None:
    return db.scalars(select(AdminAccount).limit(1)).first()


def create_account(db: Session, username: str, password: str) -> AdminAccount:
    """Create the single admin account with a fresh data key. Caller checks none exists yet."""
    data_key = os.urandom(32)
    password_salt, key_salt = os.urandom(16), os.urandom(16)
    account = AdminAccount(
        username=username,
        password_hash=hash_password(password, password_salt),
        password_salt=password_salt,
        key_salt=key_salt,
        wrapped_data_key=wrap_key(data_key, password, key_salt),
    )
    db.add(account)
    db.commit()
    crypto.set_key(data_key)
    return account


def authenticate(db: Session, username: str, password: str) -> AdminAccount | None:
    """Return the account and load the data key if username and password match, else None."""
    account = get_account(db)
    if account is None:
        return None
    # Always run the password hash so timing does not reveal whether the username matched.
    password_ok = verify_password(account, password)
    if not (password_ok and hmac.compare_digest(username.encode(), account.username.encode())):
        return None
    try:
        data_key, legacy = _unwrap(account.wrapped_data_key, password, account.key_salt)
    except InvalidTag:
        return None
    if legacy:  # same key, same password and salt: only the label changes
        account.wrapped_data_key = wrap_key(data_key, password, account.key_salt)
        db.commit()
    crypto.set_key(data_key)
    return account


def change_password(db: Session, account: AdminAccount, current: str, new: str) -> bool:
    """Set a new password and re-wrap the SAME data key with it. False if current is wrong."""
    if not verify_password(account, current):
        return False
    try:
        data_key = unwrap_key(account.wrapped_data_key, current, account.key_salt)
    except InvalidTag:
        return False
    password_salt, key_salt = os.urandom(16), os.urandom(16)
    account.password_salt = password_salt
    account.password_hash = hash_password(new, password_salt)
    account.key_salt = key_salt
    account.wrapped_data_key = wrap_key(data_key, new, key_salt)
    db.commit()
    crypto.set_key(data_key)
    rotate_session_secret()  # other sessions end; the caller issues a fresh cookie
    return True


# ---- session cookie ----------------------------------------------------------------------------

def _sign(payload: str) -> str:
    return hmac.new(_SESSION_SECRET, payload.encode(), hashlib.sha256).hexdigest()


def make_session(username: str, now: float | None = None) -> str:
    payload = f"{username}.{int(now if now is not None else time.time())}"
    return f"{payload}.{_sign(payload)}"


def read_session(value: str | None, now: float | None = None) -> str | None:
    """Return the username from a valid, unexpired session cookie, else None."""
    if not value:
        return None
    parts = value.rsplit(".", 2)
    if len(parts) != 3:
        return None
    username, issued, sig = parts
    if not hmac.compare_digest(_sign(f"{username}.{issued}").encode(), sig.encode()):
        return None
    try:
        issued_at = int(issued)
    except ValueError:
        return None
    now = now if now is not None else time.time()
    if issued_at > now + 60 or now - issued_at > SESSION_LIFETIME:
        return None
    return username


def set_session_cookie(response, username: str):
    response.set_cookie(COOKIE_NAME, make_session(username), max_age=SESSION_LIFETIME, path="/",
                        httponly=True, samesite="strict")


def clear_session_cookie(response):
    response.delete_cookie(COOKIE_NAME, path="/", httponly=True, samesite="strict")


# ---- dependency --------------------------------------------------------------------------------

def _redirect(location: str) -> HTTPException:
    return HTTPException(status_code=303, headers={"Location": location})


def current_user(request: Request, db: Session) -> str | None:
    """Username if the request has a valid session for the existing account and data is unlocked."""
    account = get_account(db)
    if account is None:
        return None
    username = read_session(request.cookies.get(COOKIE_NAME))
    if username is None or username != account.username:
        return None
    if not crypto.is_unlocked():  # logged in but key not loaded: treat as logged out
        return None
    return username


def require_login(request: Request, db: Session = Depends(get_db)) -> str:
    """FastAPI dependency: the admin username, or a 303 redirect to /setup or /login.

    FastAPI's default HTTPException handler keeps the Location header, so the 303 works as a
    redirect without any extra exception handler."""
    if get_account(db) is None:
        raise _redirect("/setup")
    username = current_user(request, db)
    if username is None:
        raise _redirect("/login")
    return username
