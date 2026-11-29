"""HTTP Basic authentication with scrypt password hashing (stdlib only)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import secrets
from datetime import datetime, timedelta, timezone

from .errors import Unauthorized
from .db import now_iso

log = logging.getLogger("promptdb.auth")

SCRYPT_N = 2**15
SCRYPT_R = 8
SCRYPT_P = 1
SALT_BYTES = 16
PREFIX = "scrypt"

DATE_FORMAT = "%Y-%m-%dT%H:%M:%S+00:00"

SESSION_COOKIE = "promptdb_session"
SESSION_MAX_AGE = 30 * 24 * 3600


def hash_password(password: str, *, n: int = SCRYPT_N, r: int = SCRYPT_R, p: int = SCRYPT_P) -> str:
    salt = secrets.token_bytes(SALT_BYTES)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, maxmem=64 * 1024 * 1024)
    return f"{PREFIX}${n}${r}${p}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def verify_password(password: str, stored: str) -> bool:
    if not stored:
        return False
    try:
        prefix, n, r, p, salt_b64, hash_b64 = stored.split("$")
        if prefix != PREFIX:
            return False
        n, r, p = int(n), int(r), int(p)
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(hash_b64)
    except (ValueError, TypeError):
        return False
    try:
        actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, maxmem=64 * 1024 * 1024)
    except (ValueError, MemoryError):
        return False
    return hmac.compare_digest(actual, expected)


class Authenticator:
    def __init__(self, *, enabled: bool, username: str, password_hash: str):
        self.enabled = enabled
        self.username = username
        self.password_hash = password_hash
        if enabled and not password_hash:
            generated = secrets.token_urlsafe(18)
            self.password_hash = hash_password(generated)
            log.warning(
                "PROMPTDB_PASSWORD_HASH is not set; generated one-time password for user %r: %s",
                username,
                generated,
            )

    def authenticate(self, credentials: tuple[str, str] | None, realm: str) -> None:
        if not self.enabled:
            return
        if credentials is None:
            raise Unauthorized(realm=realm)
        if not self.check(credentials):
            raise Unauthorized("invalid credentials", realm=realm)

    def check(self, credentials: tuple[str, str] | None) -> bool:
        """Non-raising variant used by ``/api/session`` to report the login state."""
        if not self.enabled:
            return True
        if credentials is None:
            return False
        user, password = credentials
        user_ok = hmac.compare_digest(user.encode("utf-8"), self.username.encode("utf-8"))
        password_ok = verify_password(password, self.password_hash)
        if not (user_ok and password_ok):
            # Constant-ish work regardless of which check failed.
            verify_password(secrets.token_urlsafe(12), self.password_hash or hash_password("decoy"))
            return False
        return True


class SessionStore:
    """Session tokens for the login cookie.

    ``fetch()`` can send an Authorization header, ``<img>`` and ``<video>`` cannot, so
    a successful login also issues a HttpOnly cookie carrying an opaque token. Only the
    SHA-256 of the token is stored; the cookie is revocable and expires with the client.
    """

    def __init__(self, db):
        self.db = db

    def issue(self, username: str, *, max_age: int = SESSION_MAX_AGE) -> str:
        token = secrets.token_urlsafe(32)
        created = datetime.now(timezone.utc)
        self.db.execute("DELETE FROM auth_sessions WHERE expires_at <= ?", (_iso(created),))
        self.db.execute(
            "INSERT INTO auth_sessions (token_hash, username, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (_token_hash(token), username, _iso(created), _iso(created + timedelta(seconds=max_age))),
        )
        return token

    def username_for(self, token: str | None) -> str | None:
        if not token:
            return None
        row = self.db.query_one(
            "SELECT username, expires_at FROM auth_sessions WHERE token_hash = ?", (_token_hash(token),)
        )
        if row is None:
            return None
        if str(row["expires_at"]) <= now_iso():
            self.revoke(token)
            return None
        return str(row["username"])

    def revoke(self, token: str | None) -> None:
        if not token:
            return
        self.db.execute("DELETE FROM auth_sessions WHERE token_hash = ?", (_token_hash(token),))

    @staticmethod
    def cookie(token: str, *, secure: bool = False, max_age: int = SESSION_MAX_AGE) -> str:
        parts = [f"{SESSION_COOKIE}={token}", "Path=/", "HttpOnly", "SameSite=Strict", f"Max-Age={max_age}"]
        if secure:
            parts.append("Secure")
        return "; ".join(parts)

    @staticmethod
    def cleared_cookie(*, secure: bool = False) -> str:
        return SessionStore.cookie("", secure=secure, max_age=0)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")
