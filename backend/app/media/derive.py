"""Rebuild derived media (thumbnails, video preview frames) for stored items.

Generation at upload time is best effort: Pillow or ffmpeg may be missing, or an
item may predate them. ``regenerate`` walks the library and repairs whatever is
absent, so the feed never stays stuck with empty tiles.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from ..db import now_iso
from ..errors import NotFound, ValidationError
from . import images, videos

log = logging.getLogger("promptdb.derive")

#: derived file column per media type
COLUMNS = {"image": "thumb_path", "video": "preview_path"}


@dataclass
class DeriveReport:
    scanned: int = 0
    thumbs: int = 0
    previews: int = 0
    skipped: int = 0
    missing_source: int = 0

    def as_text(self) -> str:
        return (
            f"scanned {self.scanned}, thumbnails {self.thumbs}, previews {self.previews}, "
            f"skipped {self.skipped}, missing originals {self.missing_source}"
        )


def regenerate(app, *, force: bool = False) -> DeriveReport:
    report = DeriveReport()
    max_edge = app.setting_int("thumbnail_max_edge", app.config.thumbnail_max_edge)
    for row in app.db.query("SELECT * FROM media_items ORDER BY id"):
        column = COLUMNS.get(row["media_type"])
        if column is None:
            continue
        report.scanned += 1
        if not force and _is_present(app, row[column]):
            continue
        source = _original(app, row)
        if source is None:
            report.missing_source += 1
            log.warning("item %s has no original on disk: %s", row["id"], row["file_path"])
            continue
        if row["media_type"] == "image":
            relative = _thumbnail(app, row, source, max_edge)
            if relative:
                report.thumbs += 1
            else:
                report.skipped += 1
        else:
            relative = _preview(app, row, source, max_edge * 2)
            if relative:
                report.previews += 1
            else:
                report.skipped += 1
    return report


def missing_tool_hint() -> str:
    return "skipped items need a tool the server is missing: ffmpeg for video frames, Pillow for thumbnails"


def _thumbnail(app, row, source: Path, max_edge: int) -> str | None:
    if not images.available():
        log.info("Pillow is not installed; skipping thumbnail for item %s", row["id"])
        return None
    target = app.storage.allocate("thumbs", int(row["id"]), ".webp")
    try:
        result = images.make_thumbnail(source, target, max_edge)
    except (OSError, ValidationError) as exc:
        log.warning("thumbnail for item %s failed: %s", row["id"], exc)
        return None
    return _remember(app, row, "thumb_path", target.with_suffix(result.extension), "thumbs")


def _preview(app, row, source: Path, max_edge: int) -> str | None:
    target = app.storage.allocate("previews", int(row["id"]), ".jpg")
    if not videos.make_preview(app.config, source, target, max_edge=max_edge):
        return None
    return _remember(app, row, "preview_path", target, "previews")


def _remember(app, row, column: str, path: Path, kind: str) -> str:
    relative = app.storage.relative(path, kind)
    app.db.execute(
        f"UPDATE media_items SET {column} = ?, updated_at = ? WHERE id = ?",
        (relative, now_iso(), int(row["id"])),
    )
    previous = row[column]
    if previous and previous != relative:
        app.storage.remove(previous)
    return relative


def _is_present(app, relative: str | None) -> bool:
    if not relative:
        return False
    try:
        path = app.storage.absolute(relative)
    except NotFound:
        return False
    return path.is_file()


def _original(app, row) -> Path | None:
    if not row["file_path"]:
        return None
    try:
        path = app.storage.absolute(row["file_path"])
    except NotFound:
        return None
    return path if path.is_file() else None
