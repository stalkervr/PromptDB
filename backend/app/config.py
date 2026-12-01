"""Environment driven configuration. Every path is configurable (spec §14)."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

from . import paths

log = logging.getLogger("promptdb.config")


TRUTHY = {"1", "true", "yes", "on", "y"}


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    if value is None:
        return default
    value = value.strip()
    return value if value else default


def _env_bool(name: str, default: bool) -> bool:
    value = _env(name)
    if value is None:
        return default
    return value.lower() in TRUTHY


def _env_int(name: str, default: int, *, minimum: int = 0, maximum: int | None = None) -> int:
    raw = _env(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from exc
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {value}")
    if maximum is not None and value > maximum:
        raise ValueError(f"{name} must be <= {maximum}, got {value}")
    return value


def _env_path(name: str, default: Path, base: Path) -> Path:
    raw = _env(name)
    if raw is None:
        path = default
    else:
        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = base / path
    return path.resolve()


@dataclass(frozen=True)
class Config:
    data_dir: Path
    originals_dir: Path
    thumbnails_dir: Path
    previews_dir: Path
    uploads_dir: Path
    backup_dir: Path
    migrations_dir: Path
    static_dir: Path
    database_path: Path

    host: str
    port: int
    public_base_url: str

    max_upload_bytes: int
    items_per_page: int
    thumbnail_max_edge: int

    auth_enabled: bool
    username: str
    password_hash: str
    auth_realm: str

    ffmpeg_path: str
    ffprobe_path: str
    log_level: str
    version: str = field(default="", repr=False)
    cookie_secure: bool = False
    # Plain password from the environment, hashed at start. A convenience for people who
    # do not want to keep a scrypt hash around; PROMPTDB_PASSWORD_HASH still wins.
    password: str = ""
    # The two folders the first-run window would otherwise ask for. A container cannot
    # honour an answer here — its library and its copies are the mounted folders — so the
    # window shows them read only and says where they are really chosen.
    fixed_folders: bool = False

    @classmethod
    def from_env(cls, data_dir: Path | None = None) -> "Config":
        """Build the configuration, optionally rooted at another data directory.

        The first-run window can put the library on another disk; every path below is
        still read from the environment, so ``PROMPTDB_ORIGINALS_DIR`` and friends keep
        their meaning and only the root they hang under changes.
        """
        from . import __version__

        base = Path(_env("PROMPTDB_HOME", ".") or ".").expanduser().resolve()
        if data_dir is not None:
            data_dir = Path(data_dir).expanduser().resolve()
        else:
            data_dir = _env_path("PROMPTDB_DATA_DIR", base / "data", base)

        max_upload_mb = _env_int("PROMPTDB_MAX_UPLOAD_MB", 100, minimum=1, maximum=1024)
        config = cls(
            data_dir=data_dir,
            originals_dir=_env_path("PROMPTDB_ORIGINALS_DIR", data_dir / "originals", base),
            thumbnails_dir=_env_path("PROMPTDB_THUMBS_DIR", data_dir / "thumbs", base),
            previews_dir=_env_path("PROMPTDB_PREVIEWS_DIR", data_dir / "previews", base),
            uploads_dir=_env_path("PROMPTDB_UPLOADS_DIR", data_dir / "uploads", base),
            backup_dir=_env_path("PROMPTDB_BACKUP_DIR", base / "backups", base),
            migrations_dir=(Path(__file__).resolve().parent.parent / "migrations"),
            static_dir=_env_path("PROMPTDB_STATIC_DIR", Path(__file__).resolve().parent.parent.parent / "web", base),
            database_path=_env_path("PROMPTDB_DB_PATH", data_dir / "library.db", base),
            host=_env("PROMPTDB_HOST", "0.0.0.0"),
            port=_env_int("PROMPTDB_PORT", 8765, minimum=1, maximum=65535),
            public_base_url=_env("PROMPTDB_BASE_URL", "") or "",
            max_upload_bytes=max_upload_mb * 1024 * 1024,
            items_per_page=_env_int("PROMPTDB_ITEMS_PER_PAGE", 60, minimum=1, maximum=500),
            thumbnail_max_edge=_env_int("PROMPTDB_THUMBNAIL_MAX_EDGE", 480, minimum=64, maximum=2048),
            auth_enabled=_env_bool("AUTH_ENABLED", True),
            username=_env("PROMPTDB_USERNAME", "admin"),
            password_hash=_env("PROMPTDB_PASSWORD_HASH", "") or "",
            auth_realm=_env("PROMPTDB_AUTH_REALM", "PromptDB"),
            cookie_secure=_env_bool("PROMPTDB_COOKIE_SECURE", False),
            password=_env("PROMPTDB_PASSWORD", "") or "",
            ffmpeg_path=_env("PROMPTDB_FFMPEG_PATH", "ffmpeg"),
            ffprobe_path=_env("PROMPTDB_FFPROBE_PATH", "ffprobe"),
            log_level=_env("PROMPTDB_LOG_LEVEL", "info").lower(),
            version=__version__,
            fixed_folders=_env_bool("PROMPTDB_FIXED_FOLDERS", paths.in_container()),
        )
        config.ensure_dirs()
        return config

    def ensure_dirs(self) -> list[tuple[Path, OSError]]:
        """Create the storage tree and report the folders this process may not create.

        The plain ``mkdir()`` used to raise straight out of ``from_env()``, so a data
        directory owned by another uid — the normal result of a Docker bind mount — ended
        the run in a traceback that named neither the owner nor the fix. Building the tree
        is best effort: a command that really has to write decides whether the missing
        folder is fatal, which is what ``cli.writable()`` is for.
        """
        problems: list[tuple[Path, OSError]] = []
        for path in (
            self.data_dir,
            self.originals_dir,
            self.thumbnails_dir,
            self.previews_dir,
            self.uploads_dir,
            self.database_path.parent,
        ):
            try:
                path.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                problems.append((path, exc))
                log.warning("cannot create %s: %s", path, exc.strerror or exc)
        return problems

    @property
    def max_upload_mb(self) -> int:
        return self.max_upload_bytes // (1024 * 1024)
