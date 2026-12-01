"""Authentication: scrypt password hashing, the instance's user, session cookies.

The credentials live in the ``users`` table rather than in the environment: the
first-run window asks for a name and a password (spec §13, §14). Whether a password
is asked for at all is the ``auth_enabled`` row of ``app_config``.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import secrets
from datetime import datetime, timedelta, timezone

from .errors import Unauthorized, ValidationError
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

#: app_config key: ask for a password at all (the first-run window sets it)
AUTH_ENABLED_KEY = "auth_enabled"

#: HTTP Basic puts the name and the password in one "user:pass" header line, so a
#: colon is unusable; control characters would break the header too. Everything else
#: is the owner's choice, including an empty or single-character password.
USERNAME_MAX = 60
PASSWORD_MAX = 512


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


def clean_username(raw: str) -> str:
    """A usable HTTP Basic user name, with the checks that are not a matter of taste."""
    value = (raw or "").strip()
    if not value:
        raise ValidationError("username must not be empty")
    if len(value) > USERNAME_MAX:
        raise ValidationError(f"username must be {USERNAME_MAX} characters or fewer")
    if ":" in value:
        raise ValidationError("a username cannot contain a colon: HTTP Basic separates user and password with one")
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValidationError("a username cannot contain control characters")
    return value


def clean_password(raw: str) -> str:
    """No length or complexity rule; 512 characters is where the header stops fitting."""
    if not isinstance(raw, str):
        raise ValidationError("password must be a string")
    if len(raw) > PASSWORD_MAX:
        raise ValidationError(f"password must be {PASSWORD_MAX} characters or fewer")
    return raw


class Accounts:
    """The one user of the instance, in the ``users`` table.

    The library is single-user by design, so the table is written as "replace":
    setting up again (or resetting a password) never leaves an old name behind.
    Changing the credentials revokes the cookies issued for the previous ones.

    ``on_change`` lets the application notice a write to this table: whether the
    instance still owes its first-run window an answer is cached on the application,
    and a user created outside that window (``reset-password``, a restore, a test
    fixture) would otherwise leave the cache saying "unconfigured" forever.
    """

    def __init__(self, db, on_change=None):
        self.db = db
        self.on_change = on_change

    def current(self):
        return self.db.query_one("SELECT id, username, password_hash, created_at, updated_at FROM users ORDER BY id LIMIT 1")

    def username(self) -> str | None:
        row = self.current()
        return str(row["username"]) if row else None

    def password_hash(self) -> str:
        row = self.current()
        return str(row["password_hash"]) if row else ""

    def count(self) -> int:
        row = self.db.query_one("SELECT COUNT(*) FROM users")
        return int(row[0]) if row else 0

    def exists(self) -> bool:
        return self.count() > 0

    def store(self, username: str, *, password: str | None = None, password_hash: str = "") -> dict:
        """Write the single row, hashing the password unless a hash was handed over."""
        name = clean_username(username)
        if password is None:
            stored = password_hash
            if not stored:
                raise ValidationError("either a password or a password hash is needed")
        else:
            stored = hash_password(clean_password(password))

        moment = now_iso()
        with self.db.transaction():
            self.db.execute("DELETE FROM users")
            self.db.execute(
                "INSERT INTO users (username, password_hash, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (name, stored, moment, moment),
            )
        self.db.execute("DELETE FROM auth_sessions")
        log.info("credentials stored for user %r", name)
        self._changed()
        return {"username": name, "created_at": moment}

    def set_password(self, password: str) -> dict:
        row = self.current()
        if row is None:
            raise ValidationError("the library has no user yet")
        stored = hash_password(clean_password(password))
        with self.db.transaction():
            self.db.execute("UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?", (stored, now_iso(), row["id"]))
            self.db.execute("DELETE FROM auth_sessions")
        log.info("password changed for user %r", str(row["username"]))
        return {"username": str(row["username"])}

    def _changed(self) -> None:
        if self.on_change is not None:
            self.on_change()


class Authenticator:
    """Decides whether a request may see the library.

    ``enabled`` is a stored preference (``app_config.auth_enabled``) that falls back
    to the environment, because the first-run window asks whether a password is
    wanted at all. The credentials themselves are the row in ``users``.
    """

    def __init__(self, db, *, default_enabled: bool = True, on_accounts_change=None):
        self.db = db
        self.accounts = Accounts(db, on_change=on_accounts_change)
        self.default_enabled = default_enabled

    @property
    def enabled(self) -> bool:
        raw = self.db.get_config(AUTH_ENABLED_KEY)
        if raw is None:
            return self.default_enabled
        return raw.strip().lower() not in ("0", "", "false", "off", "no")

    @property
    def username(self) -> str | None:
        return self.accounts.username()

    @property
    def password_hash(self) -> str:
        return self.accounts.password_hash()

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
        row = self.accounts.current()
        if row is None:
            # No user yet: the instance is waiting for its first-run window.
            return False
        user, password = credentials
        stored = str(row["password_hash"])
        user_ok = hmac.compare_digest(user.encode("utf-8"), str(row["username"]).encode("utf-8"))
        password_ok = verify_password(password, stored)
        if not (user_ok and password_ok):
            # Constant-ish work regardless of which check failed.
            verify_password(secrets.token_urlsafe(12), stored or hash_password("decoy"))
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
