"""Backup endpoints: make a copy, list them, keep them, take one away (spec §15).

Handler signature across the whole API: ``handler(app, request, params)``.
"""

from __future__ import annotations

from .. import backups, fields
from ..db import now_iso
from ..errors import ValidationError
from ..web.response import Response, json_response

_CHUNK = 256 * 1024


def register(app) -> None:
    app.router.add("GET", "/api/backups", listing)
    app.router.add("POST", "/api/backups", create_backup)
    app.router.add("PUT", "/api/backups/settings", put_settings)
    app.router.add("POST", "/api/backups/restore", restore_backup)
    app.router.add("GET", "/api/backups/{name}/download", download)
    app.router.add("HEAD", "/api/backups/{name}/download", download)
    app.router.add("DELETE", "/api/backups/{name}", remove_backup)


def listing(app, request, params) -> Response:
    return json_response(backups.summary(app))


def create_backup(app, request, params) -> Response:
    payload = request.json()
    changes = _settings_from(payload)
    with backups.library_lock(app):
        backups.apply_settings(app, changes)
        out = backups.directory(app)
        before = {archive.name for archive in backups.list_archives(out)}
        archive = backups.create(app)
        pruned = sorted(before - {item.name for item in backups.list_archives(out)})
        note_run(app, archive.name, "ok")
    return json_response({**backups.summary(app), "archive": archive.public(), "pruned": pruned}, status=201)


def put_settings(app, request, params) -> Response:
    changes = _settings_from(request.json())
    if not changes:
        raise ValidationError("nothing to change — expected dir, keep, auto_enabled or auto_time")
    with backups.library_lock(app):
        backups.apply_settings(app, changes)
        # A smaller retention is a request to prune now, not on the next copy.
        if "keep" in changes:
            backups.prune(backups.directory(app), backups.keep(app))
    return json_response(backups.summary(app))


def remove_backup(app, request, params) -> Response:
    with backups.library_lock(app):
        name = backups.remove(app, params["name"])
    return json_response({"removed": name, **backups.summary(app)})


def restore_backup(app, request, params) -> Response:
    """Replace the running library with an archived one, in place."""
    name = fields.text_field(request.json(), "name", max_length=140, required=True)
    with backups.library_lock(app):
        result = backups.restore(app, name)
        note_run(app, result["from"], "restored")
        headers = {}
        if app.auth.enabled:
            # The sessions table came out of the archive with everything else, so
            # the caller would otherwise be logged out mid-click.
            token = app.sessions.issue(app.auth.username)
            headers["Set-Cookie"] = app.sessions.cookie(token, secure=app.config.cookie_secure)
    return json_response({**result, **backups.summary(app)}, headers=headers)


def download(app, request, params) -> Response:
    path = backups.archive_path(app, params["name"])
    try:
        size = path.stat().st_size
    except OSError:
        raise ValidationError("the copy disappeared while it was being read") from None

    def chunks():
        with open(path, "rb") as handle:
            while block := handle.read(_CHUNK):
                yield block

    headers = {
        "Content-Type": "application/gzip",
        "Content-Length": str(size),
        "Content-Disposition": f'attachment; filename="{path.name}"',
        "Cache-Control": "private, no-store",
    }
    if request.method == "HEAD":
        return Response(status=200, headers=headers)
    return Response(status=200, headers=headers, body=chunks())


def note_run(app, name: str, status: str) -> None:
    app.db.set_setting(backups.SETTING_LAST_RUN, now_iso())
    app.db.set_setting(backups.SETTING_LAST_FILE, name)
    app.db.set_setting(backups.SETTING_LAST_STATUS, status)


def _settings_from(payload: dict) -> dict:
    """Validate the request body into the shape the service understands."""
    changes: dict = {}
    raw_dir = fields.optional_text(payload, "dir", max_length=512)
    if raw_dir is not None:
        changes["dir"] = raw_dir
    keep = fields.int_field(payload, "keep", minimum=0, maximum=backups.MAX_KEEP)
    if keep is not None:
        changes["keep"] = keep
    if payload.get("auto_enabled") is not None:
        changes["auto_enabled"] = fields.bool_field(payload, "auto_enabled")
    raw_time = fields.optional_text(payload, "auto_time", max_length=5)
    if raw_time is not None:
        changes["auto_time"] = raw_time
    return changes

