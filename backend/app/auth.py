"""HTTP Basic authentication with scrypt password hashing (stdlib only)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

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

# Written into the data directory the first time the server has to invent a password.
PASSWORD_FILE = "admin-password.txt"
GENERATED_TOKEN_BYTES = 12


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


def resolve_password_hash(
    *, enabled: bool, data_dir: Path, username: str, password: str, password_hash: str
) -> str:
    """Pick the credentials the server starts with, inventing them on the first run.

    Priority: an explicit ``PROMPTDB_PASSWORD_HASH``, then a plain ``PROMPTDB_PASSWORD``,
    then the password stored on an earlier start, and only then a freshly generated one.
    A generated password is kept in ``<data>/admin-password.txt`` (0600) rather than being
    random per start: an operator who misses the log line would otherwise be locked out of
    their own library by every ``docker compose up``.
    """
    if not enabled or password_hash:
        return password_hash
    if password:
        log.info("using the password from PROMPTDB_PASSWORD for user %r", username)
        return hash_password(password)

    path = data_dir / PASSWORD_FILE
    stored = _read_password_file(path)
    if stored:
        log.info("password for user %r is the one stored in %s", username, path)
        return hash_password(stored)

    generated = secrets.token_urlsafe(GENERATED_TOKEN_BYTES)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        _write_private(path, generated)
    except OSError as exc:
        log.warning("cannot write %s (%s): this password only exists in the log", path, exc)
    log.warning("no password configured — generated one for user %r: %s", username, generated)
    log.warning("login again any time with the password in %s", path)
    return hash_password(generated)


def _read_password_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _write_private(path: Path, value: str) -> None:
    # Private from the moment it is created (create-then-chmod would leave it readable to
    # everyone on the machine for the length of a write), and renamed over the target so an
    # empty leftover from an interrupted start does not make the write fail.
    temporary = path.with_name(path.name + ".tmp")
    temporary.unlink(missing_ok=True)
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(value + "\n")
    os.replace(temporary, path)


class Authenticator:
    def __init__(self, *, enabled: bool, username: str, password_hash: str):
        self.enabled = enabled
        self.username = username
        self.password_hash = password_hash
        if enabled and not password_hash:
            generated = secrets.token_urlsafe(GENERATED_TOKEN_BYTES)
            self.password_hash = hash_password(generated)
            log.warning(
                "no password was handed to the server: generated %r for user %r, valid for this run only",
                generated,
                username,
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
