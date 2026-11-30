"""Delivery of originals, thumbnails and video previews.

Paths always come from the database row, never from the URL, so path traversal is
structurally impossible. Range requests are supported for video seeking.
"""

from __future__ import annotations

import mimetypes
from pathlib import Path

from ..errors import NotFound
from ..media.formats import display_name_or_none
from ..web.response import Response

_CHUNK = 256 * 1024

KIND_COLUMNS = {"file": "file_path", "thumb": "thumb_path", "preview": "preview_path"}


def register(app) -> None:
    app.router.add("GET", "/api/items/{id}/file", lambda a, r, p: serve(a, r, p, "file"))
    app.router.add("HEAD", "/api/items/{id}/file", lambda a, r, p: serve(a, r, p, "file"))
    app.router.add("GET", "/api/items/{id}/thumb", lambda a, r, p: serve(a, r, p, "thumb"))
    app.router.add("GET", "/api/items/{id}/preview", lambda a, r, p: serve(a, r, p, "preview"))


def load_row(app, raw_id: str):
    try:
        media_id = int(raw_id)
    except ValueError:
        raise NotFound("media item not found") from None
    row = app.db.query_one("SELECT * FROM media_items WHERE id = ?", (media_id,))
    if row is None:
        raise NotFound("media item not found")
    return row


def serve(app, request, params, kind: str) -> Response:
    row = load_row(app, params["id"])
    relative = row[KIND_COLUMNS[kind]]
    if not relative:
        raise NotFound(f"no {kind} available for this item")
    path = app.storage.absolute(relative)

    try:
        stat = path.stat()
    except OSError:
        raise NotFound(f"{kind} file is missing on disk") from None

    content_type = _content_type(path, row, kind)
    etag = f'"{row["id"]}-{file_version(row)}-{kind}-{stat.st_size}"'
    cache = "public, max-age=31536000, immutable" if kind in ("thumb", "preview") else "private, max-age=0, must-revalidate"
    headers = {
        "Content-Type": content_type,
        "Accept-Ranges": "bytes",
        "ETag": etag,
        "Cache-Control": cache,
        "Last-Modified": _http_date(stat.st_mtime),
    }
    if request.header("if-none-match", "").strip('"') == etag.strip('"'):
        return Response(status=304, headers={"ETag": etag, "Cache-Control": cache})

    if request.query("download") == "1":
        filename = display_name_or_none(row["file_name"]) or f"item-{row['id']}{path.suffix}"
        headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{_quote(filename)}"

    range_header = request.header("range")
    span = _parse_range(range_header, stat.st_size) if range_header else None
    if span is None and range_header and range_header.strip().lower() != "bytes=0-":
        return Response(
            status=416,
            headers={**headers, "Content-Range": f"bytes */{stat.st_size}", "Content-Length": "0"},
        )
    start, end = span if span else (0, stat.st_size - 1)
    length = max(0, end - start + 1)
    headers["Content-Length"] = str(length)
    status = 206 if span else 200
    if span:
        headers["Content-Range"] = f"bytes {start}-{end}/{stat.st_size}"

    return Response(status=status, headers=headers, body=_stream(path, start, length))


def _stream(path: Path, start: int, length: int):
    with path.open("rb") as handle:
        handle.seek(start)
        remaining = length
        while remaining > 0:
            chunk = handle.read(min(_CHUNK, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


def _content_type(path: Path, row, kind: str) -> str:
    if kind == "file" and row["mime_type"]:
        return row["mime_type"]
    guessed = mimetypes.guess_type(path.name)[0]
    return guessed or ("image/webp" if kind == "thumb" else "application/octet-stream")


def _parse_range(header: str, size: int) -> tuple[int, int] | None:
    unit, _, spec = header.strip().partition("=")
    if unit.strip().lower() != "bytes" or "," in spec:
        return None
    start_text, _, end_text = spec.partition("-")
    try:
        if not start_text:
            suffix = int(end_text)
            if suffix <= 0:
                return None
            return max(0, size - suffix), size - 1
        start = int(start_text)
        end = int(end_text) if end_text else size - 1
    except ValueError:
        return None
    if start >= size or end < start:
        return None
    return start, min(end, size - 1)


def file_version(row) -> str:
    """Cache key fragment that changes whenever the row was touched."""
    return str(row["updated_at"]).replace(":", "").replace("-", "")


def _quote(value: str) -> str:
    from urllib.parse import quote

    return quote(value, safe="")


def _http_date(timestamp: float) -> str:
    from email.utils import formatdate

    return formatdate(timestamp, usegmt=True)
