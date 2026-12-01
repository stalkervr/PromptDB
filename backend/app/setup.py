"""What the first-run window configures, and where that is kept.

The environment used to be the only way to configure an instance: a password hash
had to be generated before the server would even start. It now says only *where*
PromptDB looks for a library; the first window asks for the rest in the browser, and
the answers are stored in the database — the user in ``users``, the instance settings
in ``app_config``, and preferences that already had a home stay in ``app_settings``.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import sqlite3
from pathlib import Path

from . import backups, paths
from .auth import (
    AUTH_ENABLED_KEY,
    PASSWORD_MAX,
    USERNAME_MAX,
    Accounts,
    clean_password,
    clean_username,
)
from .config import Config
from .db import now_iso
from .errors import ValidationError
from .fields import bool_field, int_field, text_field

log = logging.getLogger("promptdb.setup")

#: app_config rows owned by the first-run window
KEY_HOST = "host"
KEY_PORT = "port"
KEY_DATA_DIR = "data_dir"
KEY_COMPLETED_AT = "setup_completed_at"

#: an address the window may bind to: names, IPv4, IPv6 and brackets
_HOST = re.compile(r"^[A-Za-z0-9_.:\[\]-]+$")

#: left beside the database the environment points at, so a library the window moved
#: to another disk can still be found on the next start
LOCATION_FILE = ".library-location"

#: the same numbers the Settings page edits, so the two cannot drift apart
LIBRARY_RANGES = {
    "items_per_page": (1, 500),
    "thumbnail_max_edge": (64, 2048),
}


def needs_setup(app) -> bool:
    """True while the instance has no user, i.e. nobody has answered the window yet.

    Credentials handed over in the environment are turned into a user row at start
    (``seed_from_environment``), so an automated instance never sees the window.
    """
    return not app.accounts.exists()


def seed_from_environment(app) -> None:
    """Turn PROMPTDB_USERNAME + PROMPTDB_PASSWORD(_HASH) into the user row.

    Kept for automation: a container started by a script should not have to answer a
    browser window. The database wins from then on, so a later restart with the same
    variables cannot change a password the owner has meanwhile set in the interface.
    """
    accounts = app.auth.accounts
    if accounts.exists():
        return
    config = app.config
    if config.password_hash:
        stored, password = config.password_hash, None
    elif config.password:
        stored, password = "", config.password
    else:
        return
    accounts.store(config.username or "admin", password=password, password_hash=stored)
    log.info("login seeded from the environment for user %r", accounts.username())


def listen(app) -> tuple[str, int]:
    """Address and port to bind: what the window stored wins over the environment.

    The server binds once, so a change made here takes effect after a restart —
    which the window itself says, and ``cli.serve`` logs the address it settled on.
    """
    host = (app.db.get_config(KEY_HOST) or app.config.host).strip() or app.config.host
    raw = app.db.get_config(KEY_PORT)
    try:
        port = int(raw) if raw else app.config.port
    except (TypeError, ValueError):
        port = app.config.port
    return host, port


def completed_at(app) -> str:
    return app.db.get_config(KEY_COMPLETED_AT) or ""


def stored_data_dir(app) -> Path | None:
    raw = app.db.get_config(KEY_DATA_DIR)
    return Path(raw).expanduser() if raw else None


def mark_completed(app) -> None:
    app.db.set_config(KEY_COMPLETED_AT, now_iso())


# --------------------------------------------------------------- where it lives
def startup_config() -> Config:
    """The configuration of the library this installation actually serves.

    The environment only says where PromptDB should *look*. When the first-run window
    has moved the library to another folder, two records of that move are read in
    order: the pointer file next to the database that was found first (readable
    without opening anything), and the ``data_dir`` row inside that database (there
    even if the file was deleted). Without either, the environment wins as before.
    """
    anchor = Config.from_env()
    live = live_data_dir(anchor)
    if live is None or live == anchor.data_dir:
        return anchor
    if not (live / anchor.database_path.name).is_file():
        log.warning("the library is recorded at %s, but there is no database there — using %s", live, anchor.data_dir)
        return anchor
    log.info("library lives at %s rather than %s", live, anchor.data_dir)
    return Config.from_env(data_dir=live)


def live_data_dir(anchor: Config) -> Path | None:
    """Where the library actually is, given the directory the environment points at."""
    written = _read_pointer(anchor.data_dir / LOCATION_FILE)
    if written:
        return _resolve(written, anchor.data_dir)
    return _recorded_data_dir(anchor.database_path)


def plan_data_dir(app, raw: str) -> Path:
    """Turn a folder the window was given into a directory that can hold the library."""
    value = (raw or "").strip()
    if not value:
        raise ValidationError("data_dir must not be empty")
    path = _resolve(value, app.config.data_dir.parent)
    if path == app.config.data_dir.resolve():
        return path

    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise paths.creation_problem(app, "data directory", path, exc) from None
    if not os.access(path, os.W_OK):
        raise ValidationError(f"the data directory is not writable: {path}")
    _refuse_unless_empty(app)
    return path


def move_library(app, target: Path) -> dict:
    """Put a copy of the library in ``target`` and make this instance use it.

    Nothing is destroyed: the database is copied with SQLite's own backup call (a
    live WAL file is not a valid copy), the folder is recorded in both databases and in
    a pointer file, and the original stays where it was. Moving is only offered while
    the library is empty, which is exactly the moment the first-run window appears.
    """
    source = app.config.data_dir.resolve()
    target = target.resolve()
    if target == source:
        return {"from": str(source), "to": str(source), "moved": False}
    # The function itself is the safety net, not only the request in front of it:
    # a half-copied library on a second disk is worse than a refusal.
    _refuse_unless_empty(app)

    # Recorded before the copy, so the copy carries the row and the database left
    # behind points at the new home too.
    app.db.set_config(KEY_DATA_DIR, str(target))
    _copy_database(app.config.database_path, target / app.config.database_path.name)
    for folder in (app.config.originals_dir, app.config.thumbnails_dir, app.config.previews_dir):
        if folder.is_dir():
            shutil.copytree(folder, target / folder.name, dirs_exist_ok=True)
    _write_pointer(source / LOCATION_FILE, target)

    app.relocate(Config.from_env(data_dir=target))
    log.info("library moved from %s to %s", source, target)
    return {"from": str(source), "to": str(target), "moved": True}


def _refuse_unless_empty(app) -> None:
    if app.db.query_one("SELECT COUNT(*) FROM media_items")[0]:
        raise ValidationError(
            "the data folder can only be moved while the library is empty — move the files yourself and point PROMPTDB_DATA_DIR at them"
        )


def _refuse_moved_folder(app, name: str, raw, current: Path) -> None:
    """Refuse to move a folder the deployment has fixed, and say where it is set instead.

    The window hides both fields when the folders are fixed, so an answer reaching here came
    from an API call or a remembered bookmark. Ignoring it silently would read as a lost
    setting, so the refusal names the place the folder is really chosen.
    """
    value = str(raw or "").strip()
    if not value:
        return
    if _resolve(value, app.config.data_dir.parent) == current.resolve():
        return
    raise ValidationError(
        f"{name} is fixed by this deployment: in Docker change the mounted folders "
        "(PROMPTDB_DATA_HOST / PROMPTDB_BACKUP_HOST in docker-compose.yml), on the host "
        "PROMPTDB_DATA_DIR / PROMPTDB_BACKUP_DIR"
    )


def _copy_database(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    reader = sqlite3.connect(str(source), timeout=30.0)
    writer = sqlite3.connect(str(target))
    try:
        with writer:
            reader.backup(writer)
    finally:
        reader.close()
        writer.close()


def _read_pointer(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _write_pointer(path: Path, target: Path) -> None:
    temporary = path.with_name(path.name + ".tmp")
    temporary.unlink(missing_ok=True)
    temporary.write_text(str(target) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def _recorded_data_dir(database: Path) -> Path | None:
    """The ``data_dir`` row of an existing database, read without migrating anything."""
    if not database.is_file():
        return None
    try:
        connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    except sqlite3.Error:
        return None
    try:
        row = connection.execute("SELECT value FROM app_config WHERE key = ?", (KEY_DATA_DIR,)).fetchone()
    except sqlite3.Error:  # an older library has no such table yet
        return None
    finally:
        connection.close()
    if not row or not str(row[0]).strip():
        return None
    return _resolve(str(row[0]), database.parent)


def _resolve(raw: str, base: Path) -> Path:
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = base / path
    return path.resolve()


# ------------------------------------------------------- the window itself
def suggestions(app) -> dict:
    """What the first-run window offers as the starting point.

    Everything already knows its default: the environment for the paths and the port,
    the stored preferences for the backup schedule. The window starts from those so an
    operator can press one button and accept them all.
    """
    host, port = listen(app)
    return {
        "username": app.accounts.username() or app.config.username or "admin",
        "auth_enabled": app.auth.enabled,
        "data_dir": str(app.config.data_dir),
        "backup_dir": str(backups.directory(app)),
        # A path typed into the window is a path inside the container, so the window is told
        # which folders can actually be written before anyone types one.
        "writable_roots": paths.writable_roots(app),
        # A deployment that fixes the folders (the image does this for its own mounts) is
        # shown the two paths instead of being asked for them.
        "fixed_folders": bool(app.config.fixed_folders),
        "backup_keep": backups.keep(app),
        "backup_auto_enabled": backups.auto_enabled(app),
        "backup_time": backups.app_time(app),
        "items_per_page": int(app.db.get_setting("items_per_page") or app.config.items_per_page),
        "thumbnail_max_edge": int(app.db.get_setting("thumbnail_max_edge") or app.config.thumbnail_max_edge),
        "max_upload_mb": app.config.max_upload_mb,
        "host": host,
        "port": port,
        "limits": {
            "username_max": USERNAME_MAX,
            "password_max": PASSWORD_MAX,
            "keep_max": backups.MAX_KEEP,
            "port_max": 65535,
            "library": LIBRARY_RANGES,
        },
    }


def _current_library_value(app, key: str) -> int:
    stored = app.db.get_setting(key)
    try:
        return int(stored) if stored else getattr(app.config, key)
    except (TypeError, ValueError):
        return getattr(app.config, key)


def backup_keep(app, payload: dict) -> int:
    value = int_field(payload, "backup_keep", minimum=0, maximum=backups.MAX_KEEP)
    return value if value is not None else backups.keep(app)


def plan(app, payload: dict) -> dict:
    """Check every answer before any of them is written.

    The window arrives as one form; a typo in the last field must not have already
    stored the first twelve.
    """
    payload = payload if isinstance(payload, dict) else {}
    username = clean_username(text_field(payload, "username", max_length=60) or "admin")

    if "password" not in payload or payload["password"] is None:
        raise ValidationError("a password is required; use the option below to skip the login entirely")
    password = clean_password(str(payload["password"]))
    if "password_confirm" in payload and payload["password_confirm"] is not None:
        if str(payload["password_confirm"]) != password:
            raise ValidationError("the two passwords do not match")

    auth_enabled = bool_field(payload, "auth_enabled", default=app.auth.enabled)

    # A fixed deployment decides the two folders with its mounts, so an answer that moves
    # one of them is refused here rather than traced back from a mkdir in a read-only place.
    if app.config.fixed_folders:
        _refuse_moved_folder(app, "data_dir", payload.get("data_dir"), app.config.data_dir)
        _refuse_moved_folder(app, "backup_dir", payload.get("backup_dir"), backups.directory(app))

    numbers: dict[str, int] = {}
    for key, (minimum, maximum) in LIBRARY_RANGES.items():
        value = int_field(payload, key, minimum=minimum, maximum=maximum)
        numbers[key] = value if value is not None else _current_library_value(app, key)

    host = (text_field(payload, "host", max_length=100) or listen(app)[0]).strip()
    if not _HOST.match(host):
        raise ValidationError("host must be an address or a name, e.g. 0.0.0.0 or 127.0.0.1")
    port = int_field(payload, "port", minimum=1, maximum=65535) or listen(app)[1]

    backup = {"keep": backup_keep(app, payload), "auto_enabled": bool_field(payload, "backup_auto_enabled", default=backups.auto_enabled(app)), "auto_time": text_field(payload, "backup_time", max_length=5) or backups.app_time(app)}
    if "backup_dir" in payload and payload["backup_dir"] is not None:
        backup["dir"] = str(backups.resolve_directory(app, str(payload["backup_dir"])))
    if not backups.TIME_PATTERN.match(backup["auto_time"]):
        raise ValidationError("backup_time must be a 24 hour clock time, e.g. 00:00 or 03:15")

    data_dir = None
    if payload.get("data_dir"):
        planned = plan_data_dir(app, str(payload["data_dir"]))
        if planned != app.config.data_dir.resolve():
            data_dir = planned

    return {
        "username": username,
        "password": password,
        "auth_enabled": auth_enabled,
        "library": numbers,
        "host": host,
        "port": port,
        "backup": backup,
        "data_dir": data_dir,
    }


def apply(app, payload: dict) -> dict:
    """Write the answers, then move the library if the window asked for another folder.

    The order is deliberate: the credentials and the rows go into the database this
    instance already has, and the copy to another disk happens last, so a rejected
    value leaves nothing half-moved.
    """
    answers = plan(app, payload)
    bound_host, bound_port = listen(app)

    app.accounts.store(answers["username"], password=answers["password"])
    app.db.set_config(AUTH_ENABLED_KEY, "1" if answers["auth_enabled"] else "0")
    app.db.set_config(KEY_HOST, answers["host"])
    app.db.set_config(KEY_PORT, str(answers["port"]))
    for key, value in answers["library"].items():
        app.db.set_setting(key, str(value))
    backups.apply_settings(app, answers["backup"])
    mark_completed(app)

    moved = {"moved": False, "from": str(app.config.data_dir), "to": str(app.config.data_dir)}
    if answers["data_dir"] is not None:
        moved = move_library(app, answers["data_dir"])

    app.refresh_setup_state()
    host, port = listen(app)
    return {
        "configured": True,
        "username": app.accounts.username(),
        "auth_enabled": app.auth.enabled,
        "data_dir": str(app.config.data_dir),
        "moved": moved,
        "listen": {"host": host, "port": port, "restart_required": (host, port) != (bound_host, bound_port)},
    }
