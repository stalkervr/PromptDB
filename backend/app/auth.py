"""HTTP Basic authentication with scrypt password hashing (stdlib only)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import secrets

from .errors import Unauthorized

log = logging.getLogger("promptdb.auth")

SCRYPT_N = 2**15
SCRYPT_R = 8
SCRYPT_P = 1
SALT_BYTES = 16
PREFIX = "scrypt"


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
        user, password = credentials
        user_ok = hmac.compare_digest(user.encode("utf-8"), self.username.encode("utf-8"))
        password_ok = verify_password(password, self.password_hash)
        if not (user_ok and password_ok):
            # Constant-ish work regardless of which check failed.
            verify_password(secrets.token_urlsafe(12), self.password_hash or hash_password("decoy"))
            raise Unauthorized("invalid credentials", realm=realm)
