"""Static file serving for the frontend with path traversal protection."""

from __future__ import annotations

import mimetypes
import os
from pathlib import Path

from ..errors import Forbidden, NotFound
from .response import Response

_CACHE_TYPES = {".css": "no-cache", ".js": "no-cache"}  # ETag revalidation: updates apply at once


def serve_static(static_dir: Path, url_path: str, *, if_none_match: str | None = None) -> Response:
    root = static_dir.resolve()
    relative = url_path.strip("/") or "index.html"
    candidate = (root / relative).resolve()

    if not str(candidate).startswith(str(root) + os.sep) and candidate != root:
        raise Forbidden("access denied")
    if candidate.is_dir():
        candidate = candidate / "index.html"
    if not candidate.is_file():
        raise NotFound("file not found")

    try:
        stat = candidate.stat()
    except OSError:
        raise NotFound("file not found") from None

    extension = candidate.suffix.lower()
    content_type = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
    if content_type.startswith(("text/", "application/javascript")) or extension in (".css", ".js"):
        content_type = f"{content_type.split(';')[0]}; charset=utf-8"

    etag = f'W/"{stat.st_size:x}-{int(stat.st_mtime):x}"'
    headers = {
        "Content-Type": content_type,
        "ETag": etag,
        "Last-Modified": _http_date(stat.st_mtime),
        "Cache-Control": _CACHE_TYPES.get(extension, "public, max-age=300"),
    }
    if if_none_match and if_none_match.strip('"') == etag.strip('"'):
        return Response(status=304, headers={"ETag": etag, "Cache-Control": headers["Cache-Control"]})

    headers["Content-Length"] = str(stat.st_size)
    return Response(status=200, headers=headers, body=_chunks(candidate))


def _chunks(path: Path, size: int = 64 * 1024):
    with path.open("rb") as handle:
        while chunk := handle.read(size):
            yield chunk


def _http_date(timestamp: float) -> str:
    from email.utils import formatdate

    return formatdate(timestamp, usegmt=True)
