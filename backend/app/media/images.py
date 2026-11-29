"""Thumbnail generation with Pillow. Originals are never modified (spec §11.4)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from ..errors import ValidationError

log = logging.getLogger("promptdb.images")

try:  # Pillow is the only third-party runtime dependency
    from PIL import Image, ImageOps, UnidentifiedImageError
except ImportError:  # pragma: no cover - image support becomes optional
    Image = None  # type: ignore[assignment]
    ImageOps = None  # type: ignore[assignment]
    UnidentifiedImageError = Exception  # type: ignore[assignment]

THUMBNAIL_QUALITY = 82
MAX_SOURCE_PIXELS = 260_000_000


@dataclass
class RasterResult:
    width: int
    height: int
    extension: str
    generated: bool


def available() -> bool:
    return Image is not None


def read_size(path: Path) -> tuple[int, int] | None:
    if not available():
        return None
    try:
        with Image.open(path) as image:
            return image.size
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        log.info("could not read image size for %s: %s", path, exc)
        return None


def make_thumbnail(source: Path, target: Path, max_edge: int, force_extension: str | None = None) -> RasterResult:
    """Write a proportion-preserving thumbnail; returns the chosen extension."""
    if not available():
        raise ValidationError("image processing (Pillow) is not available on this server")
    Image.MAX_IMAGE_PIXELS = MAX_SOURCE_PIXELS
    try:
        with Image.open(source) as image:
            source_width, source_height = image.size
            image = ImageOps.exif_transpose(image)
            image.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
            extension = _preferred_extension(force_extension or target.suffix, image, strict=bool(force_extension))
            save_path = target.with_suffix(extension)
            image.load()
            if extension == ".jpg" and image.mode not in ("RGB", "L"):
                flattened = Image.new("RGB", image.size, (255, 255, 255))
                mask = image.getchannel("A") if "A" in image.getbands() else None
                flattened.paste(image, (0, 0), mask)
                image = flattened
            image.save(save_path, quality=THUMBNAIL_QUALITY, method=6) if extension == ".webp" else image.save(
                save_path, quality=THUMBNAIL_QUALITY
            )
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ValidationError(f"cannot process image: {exc}") from exc
    return RasterResult(width=image.width, height=image.height, extension=extension, generated=True)


def _preferred_extension(preferred: str, image, *, strict: bool = False) -> str:
    """Pick the best writable format, degrading when Pillow lacks a codec."""
    del image
    formats = {".webp": "WEBP", ".png": "PNG", ".jpg": "JPEG"}
    preferred = preferred if preferred in formats else ".webp"
    try:
        Image.preinit()
        writable = set(getattr(Image, "SAVE", {})) | set(getattr(Image, "SAVE_ALL", {}))
    except Exception:  # pragma: no cover - defensive
        writable = set()
    if strict:
        if formats[preferred] in writable:
            return preferred
        return ".png" if formats["PNG"] in writable else ".jpg"
    for candidate in (preferred, ".webp", ".png", ".jpg"):
        if formats[candidate] in writable:
            return candidate
    return ".png"
