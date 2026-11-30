"""Upload handling: validation, temp storage and derived metadata."""

from __future__ import annotations

import logging
import secrets
from dataclasses import dataclass
from pathlib import Path

from ..config import Config
from ..errors import PayloadTooLarge, ValidationError
from . import images, metadata, videos
from .formats import (
    SniffResult,
    extension_matches,
    is_allowed_extension,
    normalize_extension,
    safe_display_name,
    sniff,
)
from .storage import MediaStorage

log = logging.getLogger("promptdb.uploads")

_CHUNK = 64 * 1024


@dataclass
class StoredUpload:
    upload_id: str
    path: Path
    media_type: str
    mime_type: str
    extension: str
    size: int
    width: int | None
    height: int | None
    duration: float | None
    original_name: str
    hints: metadata.PromptHints

    def public(self) -> dict:
        return {
            "upload_id": self.upload_id,
            "media_type": self.media_type,
            "mime_type": self.mime_type,
            "file_size": self.size,
            "width": self.width,
            "height": self.height,
            "duration": self.duration,
            "original_name": self.original_name,
            "metadata_hints": {
                "prompt": self.hints.prompt,
                "negative_prompt": self.hints.negative_prompt,
                "model_name": self.hints.model_name,
                "seed": self.hints.seed,
                "sampler": self.hints.sampler,
                "steps": self.hints.steps,
                "cfg_scale": self.hints.cfg_scale,
            },
        }


@dataclass
class UploadStore:
    config: Config
    storage: MediaStorage

    # ------------------------------------------------------------------ write
    def save_stream(self, stream, *, original_name: str, claimed_mime: str, max_bytes: int) -> StoredUpload:
        upload_id = secrets.token_hex(16)
        extension = normalize_extension(Path(original_name).suffix)
        temp_path = self.storage.upload_path(upload_id, extension)
        written = 0
        try:
            with temp_path.open("wb") as handle:
                while True:
                    chunk = stream.read(_CHUNK)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > max_bytes:
                        raise PayloadTooLarge(f"file exceeds the {self.config.max_upload_mb} MB limit")
                    handle.write(chunk)
        except BaseException:
            temp_path.unlink(missing_ok=True)
            raise
        return self._adopt(temp_path, upload_id, original_name=original_name, claimed_mime=claimed_mime, size=written)

    def adopt_temp_file(self, path: Path, *, original_name: str, claimed_mime: str, max_bytes: int) -> StoredUpload:
        size = path.stat().st_size
        if size > max_bytes:
            path.unlink(missing_ok=True)
            raise PayloadTooLarge(f"file exceeds the {self.config.max_upload_mb} MB limit")
        upload_id = secrets.token_hex(16)
        target = self.storage.upload_path(upload_id, normalize_extension(Path(original_name).suffix))
        try:
            path.replace(target)
        except OSError:  # different filesystem
            target.write_bytes(path.read_bytes())
            path.unlink(missing_ok=True)
        return self._adopt(target, upload_id, original_name=original_name, claimed_mime=claimed_mime, size=size)

    # --------------------------------------------------------------- validation
    def _adopt(self, path: Path, upload_id: str, *, original_name: str, claimed_mime: str, size: int) -> StoredUpload:
        if size == 0:
            path.unlink(missing_ok=True)
            raise ValidationError("uploaded file is empty")

        display_name = safe_display_name(original_name)
        requested_extension = normalize_extension(Path(display_name).suffix)
        if requested_extension and not is_allowed_extension(requested_extension):
            path.unlink(missing_ok=True)
            raise ValidationError(f"unsupported file extension {requested_extension}")

        detected: SniffResult | None = sniff(path)
        if detected is None:
            path.unlink(missing_ok=True)
            raise ValidationError("file content is not a supported image or video")
        if requested_extension and not extension_matches(requested_extension, detected.mime_type):
            path.unlink(missing_ok=True)
            raise ValidationError(f"file extension {requested_extension} does not match its content")
        if claimed_mime and claimed_mime not in ("application/octet-stream", "", detected.mime_type):
            path.unlink(missing_ok=True)
            raise ValidationError(f"declared MIME type {claimed_mime} does not match file content")

        width = height = None
        duration = None
        if detected.media_type == "image":
            size_read = images.read_size(path)
            if size_read:
                width, height = size_read
        else:
            info = videos.probe(self.config, path)
            width, height, duration = info.width, info.height, info.duration

        hints = metadata.extract(path)
        self._remember_name(upload_id, display_name)
        return StoredUpload(
            upload_id=upload_id,
            path=path,
            media_type=detected.media_type,
            mime_type=detected.mime_type,
            extension=normalize_extension(detected.extension),
            size=size,
            width=width,
            height=height,
            duration=duration,
            original_name=display_name,
            hints=hints,
        )

    # ------------------------------------------------------------------ lookup
    def find(self, upload_id: str) -> Path | None:
        return self.storage.find_upload(upload_id)

    def revalidate(self, path: Path) -> StoredUpload:
        """Re-validate an already stored upload (used when creating an item).

        The temp area stores files under their upload id, so the filename the
        client sent is read back from the sidecar written at upload time;
        ``path.name`` alone would put that id into the library.
        """
        return self._adopt(
            path,
            path.stem,
            original_name=self._recall_name(path.stem),
            claimed_mime="",
            size=path.stat().st_size,
        )

    def discard(self, upload_id: str) -> int:
        path = self.storage.find_upload(upload_id)
        self.storage.upload_name_path(upload_id).unlink(missing_ok=True)
        if path is None:
            return 0
        path.unlink(missing_ok=True)
        return 1

    # ------------------------------------------------------- name sidecar
    def _remember_name(self, upload_id: str, display_name: str) -> None:
        """Keep the client filename next to the file until the item is created."""
        try:
            self.storage.upload_name_path(upload_id).write_text(display_name, encoding="utf-8")
        except OSError as exc:  # pragma: no cover - filesystem specific
            log.warning("could not store the original name of %s: %s", upload_id, exc)

    def _recall_name(self, upload_id: str) -> str:
        try:
            stored = self.storage.upload_name_path(upload_id).read_text(encoding="utf-8").strip()
        except OSError:
            stored = ""
        return safe_display_name(stored)
