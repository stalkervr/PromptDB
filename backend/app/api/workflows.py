"""Delivery of the ComfyUI workflow stored inside an original file.

The graph is never a second copy on disk: it is read out of the material on
request, so it cannot drift from the file it belongs to and a re-import needs no
migration. Two entry points share one handler — the viewer copies the text to the
clipboard, and `?download=1` saves it as a `.json` file.
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

from ..errors import NotFound
from ..media import workflow
from ..media.formats import display_name_or_none, safe_display_name
from ..web.response import Response
from . import media_files


def register(app) -> None:
    app.router.add("GET", "/api/items/{id}/workflow", lambda a, r, p: serve(a, r, p))
    app.router.add("HEAD", "/api/items/{id}/workflow", lambda a, r, p: serve(a, r, p))


def serve(app, request, params) -> Response:
    row = media_files.load_row(app, params["id"])
    if not row["file_path"]:
        raise NotFound("no original file for this item")

    path = app.storage.absolute(row["file_path"])
    if not path.is_file():
        raise NotFound("original file is missing on disk")

    found = workflow.extract(path)
    if found is None:
        raise NotFound("this material does not carry a stored workflow")

    body = found.text.encode("utf-8")
    summary = found.summary()
    etag = f'"{row["id"]}-{media_files.file_version(row)}-workflow-{summary["bytes"]}"'
    cache = "private, max-age=0, must-revalidate"
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Content-Length": str(len(body)),
        "ETag": etag,
        "Cache-Control": cache,
    }
    if request.header("if-none-match", "").strip('"') == etag.strip('"'):
        return Response(status=304, headers={"ETag": etag, "Cache-Control": cache})

    if request.query("download") == "1":
        headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(_filename(row, found.kind))}"

    return Response(status=200, headers=headers, body=body)


def summary_for(app, row) -> dict | None:
    """What the detail payload says about the workflow: kind and size only.

    The graph itself is left out — it runs to hundreds of kilobytes, and the
    viewer only needs it once the user asks for a copy or a download.
    """
    if not row["file_path"]:
        return None
    try:
        path = app.storage.absolute(row["file_path"])
    except (OSError, ValueError):
        return None
    found = workflow.extract(path)
    return found.summary() if found else None


def _filename(row, kind: str) -> str:
    stored = display_name_or_none(row["file_name"])
    stem = Path(safe_display_name(stored)).stem if stored else ""
    base = stem or f"item-{row['id']}"
    return f"{base}-{kind}.json"
