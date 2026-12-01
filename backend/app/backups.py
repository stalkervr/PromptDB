"""Backup archives written and read by the application itself (spec §15).

An archive is the whole library: a transactional database snapshot, the media
directories and a manifest. The member layout matches ``scripts/backup.sh``
byte for byte in shape (``./library.db``, ``./manifest.json``, ``./originals/``
…), so a copy made here can be restored by the shell script and the other way
round.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sqlite3
import tarfile
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from threading import Event, Thread

from .db import now_iso
from .errors import Conflict, NotFound, ValidationError
from . import paths

log = logging.getLogger("promptdb.backups")

PREFIX = "promptdb-"
SUFFIX = ".tar.gz"
LATEST = "latest.tar.gz"
MANIFEST = "manifest.json"
DATABASE_NAME = "library.db"

#: counted in the manifest so an archive can be recognised and compared
COUNTED_TABLES = (
    "media_items",
    "groups",
    "tags",
    "media_groups",
    "media_tags",
    "app_settings",
    "app_config",
    "users",
)

#: never part of a copy: partial uploads, and the live WAL pair
SKIP_NAMES = {"uploads", "library.db-wal", "library.db-shm", "library.db"}

SETTING_DIR = "backup_dir"
SETTING_KEEP = "backup_keep"
SETTING_AUTO = "backup_auto_enabled"
SETTING_TIME = "backup_time"
SETTING_LAST_RUN = "backup_last_run"
SETTING_LAST_FILE = "backup_last_file"
SETTING_LAST_STATUS = "backup_last_status"
SETTING_LAST_DAY = "backup_last_day"

DEFAULT_KEEP = 2
DEFAULT_TIME = "00:00"

#: 24h wall clock, e.g. 00:00 — the moment the daily copy is expected
TIME_PATTERN = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
ARCHIVE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.tar\.gz$")
MAX_KEEP = 60

#: how often the schedule is looked at: seconds
WATCHDOG_INTERVAL = 30.0


@dataclass(frozen=True)
class Archive:
    path: Path
    label: str

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def bytes(self) -> int:
        try:
            return self.path.stat().st_size
        except OSError:  # pragma: no cover - removed while listing
            return 0

    def public(self) -> dict:
        return {
            "name": self.name,
            "bytes": self.bytes,
            "modified_at": datetime.fromtimestamp(self.path.stat().st_mtime, timezone.utc).isoformat(timespec="seconds")
            if self.path.exists()
            else None,
        }


# ------------------------------------------------------------------- settings
def directory(app) -> Path:
    """Where copies are written: the stored preference wins over the environment."""
    raw = app.db.get_setting(SETTING_DIR)
    if raw:
        return Path(raw).expanduser()
    return app.config.backup_dir


def keep(app) -> int:
    value = app.setting_int(SETTING_KEEP, DEFAULT_KEEP)
    return value if 0 <= value <= MAX_KEEP else DEFAULT_KEEP


def auto_enabled(app) -> bool:
    raw = app.db.get_setting(SETTING_AUTO)
    if raw is None:
        return True
    return raw.strip().lower() not in ("0", "", "false", "off", "no")


def schedule(app) -> tuple[int, int] | None:
    """Minutes past midnight for the daily copy, or None when the format is wrong."""
    raw = (app.db.get_setting(SETTING_TIME) or DEFAULT_TIME).strip()
    match = TIME_PATTERN.match(raw)
    if not match:
        return None
    return int(match.group(1)) * 60 + int(match.group(2))


def resolve_directory(app, raw: str) -> Path:
    """Turn a user supplied path into a directory that can actually be written."""
    if not raw.strip():
        raise ValidationError("backup_dir must not be empty")
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = app.config.data_dir.parent / path
    path = path.resolve()
    if path == app.config.data_dir.resolve() or app.config.data_dir.resolve() in path.parents:
        raise ValidationError("the backup directory must not be inside the data directory")
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise paths.creation_problem(app, "backup directory", path, exc) from None
    if not os.access(path, os.W_OK):
        raise ValidationError(f"the backup directory is not writable: {path}")
    return path


def apply_settings(app, payload: dict) -> list[str]:
    """Persist validated backup preferences; returns the keys that changed."""
    changed: list[str] = []

    if payload.get("dir") is not None:
        path = resolve_directory(app, str(payload["dir"]))
        if str(path) != str(directory(app)):
            app.db.set_setting(SETTING_DIR, str(path))
            changed.append("dir")

    if payload.get("keep") is not None:
        value = int(payload["keep"])
        if not 0 <= value <= MAX_KEEP:
            raise ValidationError(f"keep must be between 0 and {MAX_KEEP}")
        app.db.set_setting(SETTING_KEEP, str(value))
        changed.append("keep")

    if payload.get("auto_enabled") is not None:
        app.db.set_setting(SETTING_AUTO, "1" if payload["auto_enabled"] else "0")
        changed.append("auto_enabled")

    if payload.get("auto_time") is not None:
        raw = str(payload["auto_time"]).strip()
        if not TIME_PATTERN.match(raw):
            raise ValidationError("auto_time must be a 24 hour clock time, e.g. 00:00 or 03:15")
        app.db.set_setting(SETTING_TIME, raw)
        changed.append("auto_time")

    return changed


def app_time(app) -> str:
    """The configured wall clock time, normalised for display."""
    minutes = schedule(app)
    if minutes is None:
        return DEFAULT_TIME
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def summary(app) -> dict:
    out = directory(app)
    return {
        "dir": str(out),
        "keep": keep(app),
        "auto_enabled": auto_enabled(app),
        "auto_time": app_time(app),
        "next_run": next_run(app),
        "last": {
            "run": app.db.get_setting(SETTING_LAST_RUN) or "",
            "file": app.db.get_setting(SETTING_LAST_FILE) or "",
            "status": app.db.get_setting(SETTING_LAST_STATUS) or "",
        },
        "max_keep": MAX_KEEP,
        # Settings shows these next to the folder field: a path the operator typed by hand
        # is a path inside the container, and only the mounted folders can hold copies.
        "writable_roots": paths.writable_roots(app),
        "archives": [archive.public() for archive in list_archives(out)],
        "exists": out.is_dir(),
    }


# ------------------------------------------------------------------- archives
def list_archives(out: Path) -> list[Archive]:
    """Copies in a directory, newest first — the label is a UTC timestamp."""
    if not out.is_dir():
        return []
    found = [Archive(path, _label_of(path.name)) for path in out.glob(f"{PREFIX}*{SUFFIX}") if path.is_file()]
    return sorted(found, key=lambda archive: (archive.label, archive.name), reverse=True)


def archive_path(app, name: str) -> Path:
    """A copy in the configured directory, never a path from the request."""
    if not ARCHIVE_NAME.match(name):
        raise ValidationError("a backup name is a file name from the backup directory")
    out = directory(app).resolve()
    candidate = (out / name).resolve()
    if candidate.parent != out or not candidate.is_file():
        raise NotFound("no such backup in the backup directory")
    return candidate


def remove(app, name: str) -> str:
    archive = archive_path(app, name)
    try:
        archive.unlink()
    except OSError as exc:
        raise ValidationError(f"the copy could not be deleted: {exc}") from None
    return archive.name


def create(app, destination: Path | None = None, *, suffix: str = "") -> Archive:
    """Snapshot the running library into one archive, then apply retention."""
    out = Path(destination) if destination is not None else directory(app)
    out.mkdir(parents=True, exist_ok=True)
    database = app.config.database_path
    if not database.is_file():
        raise ValidationError("there is no library to back up yet")

    target = _reserve(out, _stamp(), suffix)
    work = Path(tempfile.mkdtemp(prefix="promptdb-backup."))
    try:
        snapshot = work / DATABASE_NAME
        _snapshot(database, snapshot)
        manifest = _manifest(snapshot, _label_of(target.name), app)
        (work / MANIFEST).write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")

        with tarfile.open(target, "w:gz") as bundle:
            _add_tree(bundle, app.config.data_dir)
            _add_file(bundle, snapshot, f"./{DATABASE_NAME}")
            _add_file(bundle, work / MANIFEST, f"./{MANIFEST}")
    except Exception:
        target.unlink(missing_ok=True)
        raise
    finally:
        shutil.rmtree(work, ignore_errors=True)

    _touch_latest(out, target)
    pruned = prune(out, keep(app))
    log.info("backup written: %s (%s pruned)", target.name, len(pruned))
    return Archive(target, _label_of(target.name))


def prune(out: Path, keep_count: int) -> list[str]:
    """Drop everything but the newest ``keep_count`` copies; 0 keeps all of them."""
    if keep_count <= 0:
        return []
    removed: list[str] = []
    for stale in list_archives(out)[keep_count:]:
        try:
            stale.path.unlink()
        except OSError:  # pragma: no cover - concurrent cleanup
            continue
        removed.append(stale.name)
    return removed


def _reserve(out: Path, stamp: str, suffix: str) -> Path:
    label = f"{stamp}{suffix}"
    candidate = out / f"{PREFIX}{label}{SUFFIX}"
    index = 1
    while candidate.exists():
        candidate = out / f"{PREFIX}{label}-{index}{SUFFIX}"
        index += 1
    return candidate


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%SZ")


def _label_of(name: str) -> str:
    return name[len(PREFIX) : -len(SUFFIX)] if name.startswith(PREFIX) and name.endswith(SUFFIX) else name


def _snapshot(database: Path, target: Path) -> None:
    """SQLite online backup: the server may keep writing while the copy is made."""
    source = sqlite3.connect(str(database), timeout=30.0)
    destination = sqlite3.connect(str(target))
    try:
        with destination:
            source.backup(destination)
    finally:
        source.close()
        destination.close()


def _manifest(snapshot: Path, label: str, app) -> dict:
    conn = sqlite3.connect(str(snapshot))
    try:
        report = conn.execute("PRAGMA integrity_check").fetchone()
        if not report or report[0] != "ok":
            raise ValidationError(f"the database snapshot reports: {report}")
        counts = {}
        for table in COUNTED_TABLES:
            counts[table] = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        settings = {row[0]: row[1] for row in conn.execute("SELECT key, value FROM app_settings")}
    finally:
        conn.close()
    return {
        "label": label,
        "created_utc": _stamp(),
        "tool": f"promptdb {app.config.version}",
        "tables": counts,
        "settings": settings,
    }


def _add_tree(bundle: tarfile.TarFile, root: Path) -> None:
    """Every member of the data directory except the live database pair and uploads."""
    if not root.is_dir():
        return
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if any(part in SKIP_NAMES for part in relative.parts):
            continue
        info = bundle.gettarinfo(str(path), arcname=f"./{relative.as_posix()}")
        if info is None:  # pragma: no cover - vanished mid-scan
            continue
        if info.isfile():
            with open(path, "rb") as handle:
                bundle.addfile(info, handle)
        else:
            bundle.addfile(info)


def _add_file(bundle: tarfile.TarFile, path: Path, arcname: str) -> None:
    info = bundle.gettarinfo(str(path), arcname=arcname)
    if info is None:  # pragma: no cover - defensive
        return
    with open(path, "rb") as handle:
        bundle.addfile(info, handle)


def _touch_latest(out: Path, target: Path) -> None:
    """A stable name for the newest copy; a filesystem without symlinks is fine."""
    link = out / LATEST
    try:
        link.unlink(missing_ok=True)
        link.symlink_to(target.name)
    except OSError:
        try:
            link.unlink(missing_ok=True)
        except OSError:
            pass


# ------------------------------------------------------------------ restore
def restore(app, name: str) -> dict:
    """Put a copy back in place of the live library.

    Nothing is destroyed: the archived database is unpacked and verified first,
    the current state is snapshotted into the backup directory, the data
    directory is moved next to itself, and only then is the restored content
    promoted. Afterwards the database handles are reopened, so the running
    server reads the restored library without a restart.
    """
    archive = archive_path(app, name)
    _restore_covers_the_whole_library(app)

    staging = Path(tempfile.mkdtemp(prefix="promptdb-restore."))
    try:
        _extract(archive, staging)
        database = staging / DATABASE_NAME
        if not database.is_file():
            raise ValidationError("the archive has no library.db — is it a PromptDB backup?")
        manifest = _read_manifest(staging / MANIFEST)
        counts = _verify(database)

        safety = create(app, suffix="-before-restore")
        kept = _move_aside(app.config.data_dir, _label_of(archive.name))
        _promote(staging, app.config.data_dir)
        app.db.reopen()
        app.db.migrate()
        # A copy made before the first-run window existed has no user row: after
        # putting it back, the instance owes that window an answer again.
        app.refresh_setup_state()
        log.info("library restored from %s, previous state kept in %s", archive.name, kept.name)
        return {"from": archive.name, "counts": counts, "manifest": manifest, "kept": kept.name, "safety": safety.name}
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _restore_covers_the_whole_library(app) -> None:
    """A restore writes into the data directory only, so everything must live there."""
    root = app.config.data_dir.resolve()
    outside = []
    for path in (
        app.config.database_path,
        app.config.originals_dir,
        app.config.thumbnails_dir,
        app.config.previews_dir,
        app.config.uploads_dir,
    ):
        resolved = path.resolve()
        if resolved != root and root not in resolved.parents:
            outside.append(str(resolved))
    if outside:
        raise ValidationError(
            "part of the library lives outside the data directory, so this restore would leave it stale: "
            "use scripts/restore.sh instead (" + ", ".join(outside) + ")"
        )


def _extract(archive: Path, staging: Path) -> None:
    try:
        with tarfile.open(archive, "r:gz") as bundle:
            bundle.extractall(staging, filter="data")
    except (tarfile.TarError, OSError) as exc:
        raise ValidationError(f"the archive cannot be read: {exc}") from None


def _read_manifest(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _verify(database: Path) -> dict:
    conn = sqlite3.connect(str(database))
    try:
        report = conn.execute("PRAGMA integrity_check").fetchone()
        if not report or report[0] != "ok":
            raise ValidationError(f"the archived database reports: {report}")
        known = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        return {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] if table in known else 0
            for table in COUNTED_TABLES
        }
    finally:
        conn.close()


def _move_aside(data_dir: Path, label: str) -> Path:
    """The live directory keeps its name; its contents move next to it."""
    kept = data_dir.parent / f"{data_dir.name}.before-restore.{label}"
    if data_dir.exists():
        os.replace(data_dir, kept)
    return kept


def _promote(staging: Path, data_dir: Path) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    for entry in staging.iterdir():
        shutil.move(str(entry), str(data_dir / entry.name))


# ------------------------------------------------------------------ schedule
def due(app, now: datetime | None = None) -> date | None:
    """The day that still owes a copy, or None.

    The wall clock is the server's local time, because that is the clock the
    person reading the interface uses. Starting the app later than the scheduled
    moment runs the copy once for the day and never twice, which is what an
    unattended library needs; a day that passed while the app was down is simply
    skipped rather than back-filled.
    """
    if not auto_enabled(app):
        return None
    minutes = schedule(app)
    if minutes is None:
        return None

    now = now or datetime.now()
    if now.hour * 60 + now.minute < minutes:
        return None
    today = now.date()
    if app.db.get_setting(SETTING_LAST_DAY) == today.isoformat():
        return None
    return today


def next_run(app) -> str:
    """When the next daily copy is expected, for display."""
    pending = due(app)
    if pending is not None:
        return pending.isoformat()
    minutes = schedule(app)
    if minutes is None or not auto_enabled(app):
        return ""
    now = datetime.now()
    if now.hour * 60 + now.minute >= minutes:
        return (now.date() + timedelta(days=1)).isoformat()
    return now.date().isoformat()


class Watchdog(Thread):
    """Runs the daily copy without cron: the schedule lives in the library itself."""

    def __init__(self, app, *, interval: float = WATCHDOG_INTERVAL):
        super().__init__(name="promptdb-backups", daemon=True)
        self.app = app
        self.interval = interval
        self._stopping = Event()

    def run(self) -> None:
        while not self._stopping.wait(self.interval):
            try:
                self.tick()
            except Exception:  # pragma: no cover - a copy must never take the thread down
                log.exception("the scheduled copy crashed")

    def stop(self) -> None:
        self._stopping.set()

    def tick(self, now: datetime | None = None) -> str | None:
        """One look at the schedule; returns the archive name when a copy ran."""
        day = due(self.app, now)
        if day is None:
            return None
        if not self.app.backup_lock.acquire(blocking=False):
            # A manual copy or a restore is underway: leave the slot unserved and
            # pick it up on the next look instead of racing with it.
            return None

        served = day.isoformat()
        try:
            archive = create(self.app)
        except Exception as exc:
            log.error("scheduled backup failed: %s", exc)
            self.app.db.set_setting(SETTING_LAST_DAY, served)
            self.app.db.set_setting(SETTING_LAST_RUN, now_iso())
            self.app.db.set_setting(SETTING_LAST_FILE, "")
            self.app.db.set_setting(SETTING_LAST_STATUS, f"failed: {exc}")
            return None
        finally:
            self.app.backup_lock.release()

        self.app.db.set_setting(SETTING_LAST_DAY, served)
        self.app.db.set_setting(SETTING_LAST_RUN, now_iso())
        self.app.db.set_setting(SETTING_LAST_FILE, archive.name)
        self.app.db.set_setting(SETTING_LAST_STATUS, "scheduled")
        log.info("scheduled backup written: %s", archive.name)
        return archive.name


@contextmanager
def library_lock(app):
    """One copy or restore at a time — the manual button and the schedule share it."""
    if not app.backup_lock.acquire(blocking=False):
        raise Conflict("a backup or a restore is already running")
    try:
        yield
    finally:
        app.backup_lock.release()
