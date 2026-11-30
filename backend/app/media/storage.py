"""On-disk layout for originals, thumbnails, video previews and temp uploads.

Paths are stored in the database *relative* to their kind root (for example
``originals/2a/1042.jpg``), so the whole data directory can be moved or restored
and independently configured directories keep working.
"""

from __future__ import annotations

import logging
import os
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

from ..config import Config
from ..errors import NotFound

log = logging.getLogger("promptdb.storage")

KINDS = ("originals", "thumbs", "previews")

#: sidecar next to a pending upload, holding the filename the client sent
UPLOAD_NAME_SUFFIX = ".name"


@dataclass
class MediaStorage:
    config: Config

    def __post_init__(self) -> None:
        self._roots = {
            "originals": self.config.originals_dir,
            "thumbs": self.config.thumbnails_dir,
            "previews": self.config.previews_dir,
        }
        self.ensure_dirs()

    def ensure_dirs(self) -> None:
        for root in list(self._roots.values()) + [self.config.uploads_dir]:
            root.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ paths
    def allocate(self, kind: str, media_id: int, extension: str) -> Path:
        if kind not in self._roots:
            raise ValueError(f"unknown media kind: {kind}")
        shard = f"{media_id & 0xFF:02x}"
        target_dir = self._roots[kind] / shard
        target_dir.mkdir(parents=True, exist_ok=True)
        return target_dir / f"{media_id}{extension}"

    def relative(self, path: Path, kind: str) -> str:
        root = self._roots[kind].resolve()
        resolved = path.resolve()
        return f"{kind}/{resolved.relative_to(root).as_posix()}"

    def absolute(self, relative_path: str) -> Path:
        kind, _, rest = relative_path.partition("/")
        if kind not in self._roots or not rest:
            raise NotFound("unknown media path")
        root = self._roots[kind].resolve()
        candidate = (root / rest).resolve()
        if not candidate.is_relative_to(root):
            raise NotFound("unknown media path")
        if not candidate.is_file():
            raise NotFound("media file is missing on disk")
        return candidate

    def exists(self, relative_path: str | None) -> bool:
        if not relative_path:
            return False
        try:
            return self.absolute(relative_path).is_file()
        except NotFound:
            return False

    # ----------------------------------------------------------------- writes
    def move_into_place(self, source: Path, kind: str, media_id: int, extension: str) -> str:
        target = self.allocate(kind, media_id, extension)
        self._move(source, target)
        return self.relative(target, kind)

    def remove(self, relative_path: str | None) -> None:
        if not relative_path:
            return
        kind = relative_path.partition("/")[0]
        try:
            path = self.absolute(relative_path)
        except NotFound:
            return
        try:
            path.unlink()
        except OSError as exc:  # pragma: no cover - filesystem specific
            log.warning("could not remove %s: %s", path, exc)
            return
        self._prune_empty(path.parent, self._roots[kind])

    @staticmethod
    def _prune_empty(directory: Path, root: Path) -> None:
        """Drop now-empty shard directories so the tree stays tidy."""
        while directory != root and directory.is_dir():
            try:
                directory.rmdir()
            except OSError:  # not empty (or already gone)
                break
            directory = directory.parent

    @staticmethod
    def _move(source: Path, target: Path) -> None:
        try:
            os.replace(source, target)
            return
        except OSError:
            shutil.move(str(source), str(target))

    # ---------------------------------------------------------------- uploads
    def upload_path(self, upload_id: str, extension: str) -> Path:
        self.config.uploads_dir.mkdir(parents=True, exist_ok=True)
        return self.config.uploads_dir / f"{upload_id}{extension}"

    def upload_name_path(self, upload_id: str) -> Path:
        """Sidecar carrying the client filename while the upload is pending."""
        self.config.uploads_dir.mkdir(parents=True, exist_ok=True)
        return self.config.uploads_dir / f"{upload_id}{UPLOAD_NAME_SUFFIX}"

    def find_upload(self, upload_id: str) -> Path | None:
        if not _is_upload_id(upload_id):
            return None
        bare = self.config.uploads_dir / upload_id
        if bare.is_file():  # a raw upload whose name carried no extension
            return bare
        for path in self.config.uploads_dir.glob(f"{upload_id}.*"):
            if path.suffix != UPLOAD_NAME_SUFFIX and path.is_file():
                return path
        return None

    def cleanup_uploads(self, max_age_seconds: int = 6 * 3600) -> int:
        """Drop abandoned uploads (created but never attached to an item).

        The name sidecars live in the same directory and expire with the file
        they belong to.
        """
        cutoff = time.time() - max_age_seconds
        removed = 0
        for path in self.config.uploads_dir.glob("*"):
            try:
                if path.is_file() and path.stat().st_mtime < cutoff:
                    path.unlink()
                    removed += 1
            except OSError:  # pragma: no cover
                continue
        if removed:
            log.info("removed %s stale upload(s)", removed)
        return removed

    # ------------------------------------------------------------------ stats
    def usage(self) -> dict[str, dict[str, int]]:
        """Disk usage per kind.

        Pending uploads are counted as well: they occupy the data directory
        until they are attached to an item or expire, so the storage figure the
        settings panel shows must include them.
        """
        stats = {kind: _directory_usage(root) for kind, root in self._roots.items()}
        stats["uploads"] = _directory_usage(self.config.uploads_dir)
        return stats


def _is_upload_id(value: str) -> bool:
    return len(value) == 32 and all(char in "0123456789abcdef" for char in value)


def _directory_usage(root: Path) -> dict[str, int]:
    files = 0
    size = 0
    if root.exists():
        for path in root.rglob("*"):
            if path.is_file():
                files += 1
                size += path.stat().st_size
    return {"files": files, "bytes": size}
