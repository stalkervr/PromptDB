"""Allowed formats and content sniffing (spec §5.1, §13)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

IMAGE_FORMATS: dict[str, str] = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".avif": "image/avif",
}

VIDEO_FORMATS: dict[str, str] = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
}

_EXT_FOR_MIME = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/avif": ".avif",
    "video/mp4": ".mp4",
    "video/webm": ".webm",
    "video/quicktime": ".mov",
}


@dataclass(frozen=True)
class SniffResult:
    media_type: str  # "image" | "video"
    mime_type: str
    extension: str
    width: int | None = None
    height: int | None = None


def allowed(media_type: str) -> dict[str, str]:
    return IMAGE_FORMATS if media_type == "image" else VIDEO_FORMATS


def is_allowed_extension(extension: str) -> bool:
    return extension.lower() in IMAGE_FORMATS or extension.lower() in VIDEO_FORMATS


def expected_mime(extension: str) -> str | None:
    """MIME type a client extension claims, or None when the extension is unknown."""
    ext = normalize_extension(extension)
    return IMAGE_FORMATS.get(ext) or VIDEO_FORMATS.get(ext)


def extension_matches(extension: str, mime_type: str) -> bool:
    """True when the extension is any accepted alias of the sniffed MIME type.

    Extensions are aliases, not identities: .jpg/.jpeg and .mp4/.m4v describe the
    same bytes, so they are compared through their MIME type instead of a string.
    """
    return expected_mime(extension) == mime_type


def normalize_extension(extension: str) -> str:
    extension = (extension or "").lower().strip(".")
    return f".{extension}" if extension else ""


def safe_display_name(filename: str) -> str:
    """Strip any path components and control characters from a client filename."""
    name = (filename or "").replace("\\", "/").split("/")[-1]
    name = "".join(char for char in name if char.isprintable() and char not in '<>:"|?*\x00')
    name = name.strip(" .")
    if not name:
        return "upload"
    return name[:180]


#: an upload lands in the temp area under a random 32-char id, so a "filename"
#: that is exactly that id means the real client name was never kept
_UPLOAD_ID_NAME = re.compile(r"[0-9a-f]{32}(?:\.[A-Za-z0-9]{1,8})?\Z")


def display_name_or_none(name: str | None) -> str:
    """The filename a client sent, or "" when only the upload id survived.

    Items created before uploads kept their name (and copies restored from such
    a backup) carry the temp-area id in ``file_name``; showing or downloading
    that is worse than showing nothing.
    """
    if not name or _UPLOAD_ID_NAME.match(name):
        return ""
    return name


def sniff(path: Path) -> SniffResult | None:
    """Identify real content from magic bytes; extension alone is never trusted."""
    with path.open("rb") as handle:
        header = handle.read(32)

    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return _png_result(path)
    if header.startswith(b"\xff\xd8\xff"):
        return SniffResult("image", "image/jpeg", ".jpg")
    if header.startswith(b"GIF87a") or header.startswith(b"GIF89a"):
        return SniffResult("image", "image/gif", ".gif")
    if header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return SniffResult("image", "image/webp", ".webp")
    if header[4:8] == b"ftyp":
        brand = header[8:12]
        if brand in (b"avif", b"avis", b"mif1", b"msf1"):
            return SniffResult("image", "image/avif", ".avif")
        if brand in (b"qt  ",):
            return SniffResult("video", "video/quicktime", ".mov")
        if brand in (b"isom", b"iso2", b"iso4", b"iso5", b"mp41", b"mp42", b"avc1", b"M4V ", b"dash", b"mmp4"):
            return SniffResult("video", "video/mp4", ".mp4")
        compatible = path.open("rb").read(48)[16:48]
        if b"qt  " in compatible:
            return SniffResult("video", "video/quicktime", ".mov")
        if any(brand.startswith(prefix) for prefix in (b"mp4", b"isom")):
            return SniffResult("video", "video/mp4", ".mp4")
        return None
    if header[:4] == b"\x1a\x45\xdf\xa3":
        return SniffResult("video", "video/webm", ".webm")
    return None


def _png_result(path: Path) -> SniffResult:
    width = height = None
    with path.open("rb") as handle:
        handle.read(16)
        chunk = handle.read(8)
        if chunk.startswith(b"IHDR"):
            raw = handle.read(8)
            width = int.from_bytes(raw[0:4], "big")
            height = int.from_bytes(raw[4:8], "big")
    return SniffResult("image", "image/png", ".png", width, height)
