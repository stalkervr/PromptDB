"""Health, session, login and settings endpoints.

Handler signature across the whole API: ``handler(app, request, params)``.
"""

from __future__ import annotations

from ..auth import SESSION_COOKIE
from .. import __version__, fields, queries, relations, setup
from ..db import now_iso
from ..errors import BadRequest, Unauthorized, ValidationError
from ..web.response import Response, json_response

#: the numbers the Settings page edits; the first-run window offers the same two,
#: and both read this table so a range cannot be right in one place and wrong in the other
EDITABLE_SETTINGS = setup.LIBRARY_RANGES

#: which groups the home feed shows; stored as groups.show_on_home
HOME_GROUPS_KEY = "home_group_ids"


def register(app) -> None:
    app.router.add("GET", "/api/health", health)
    app.router.add("GET", "/api/session", session)
    app.router.add("POST", "/api/login", login)
    app.router.add("POST", "/api/logout", logout)
    app.router.add("GET", "/api/stats", stats)
    app.router.add("GET", "/api/settings", get_settings)
    app.router.add("PUT", "/api/settings", put_settings)


def health(app, request, params) -> Response:
    return json_response(
        {
            "status": "ok",
            "version": __version__,
            "time": now_iso(),
            "search_engine": "fts5" if app.db.fts_enabled() else "like",
        }
    )


def session(app, request, params) -> Response:
    return json_response(
        {
            "authenticated": app.is_authenticated(request),
            "auth_enabled": app.auth.enabled,
            "username": app.accounts.username() if app.auth.enabled else None,
            "setup_required": app.setup_required,
        }
    )


def login(app, request, params) -> Response:
    """Exchange Basic credentials for a session cookie (media needs it, see §13 notes)."""
    payload = request.json()
    username = fields.text_field(payload, "username", max_length=120, required=True)
    password = fields.text_field(payload, "password", max_length=512, required=True)
    if not app.auth.enabled:
        return json_response({"authenticated": True, "username": app.accounts.username(), "cookie": False})
    if not app.auth.check((username, password)):
        raise Unauthorized("invalid username or password", realm=app.config.auth_realm)
    token = app.sessions.issue(username)
    return json_response(
        {"authenticated": True, "username": username, "cookie": True},
        headers={"Set-Cookie": app.sessions.cookie(token, secure=app.config.cookie_secure)},
    )


def logout(app, request, params) -> Response:
    app.sessions.revoke(request.cookies().get(SESSION_COOKIE))
    return json_response(
        {"authenticated": not app.auth.enabled, "username": None},
        headers={"Set-Cookie": app.sessions.cleared_cookie(secure=app.config.cookie_secure)},
    )


def stats(app, request, params) -> Response:
    db = app.db
    counts = {
        "items": _scalar(db, "SELECT COUNT(*) FROM media_items"),
        "images": _scalar(db, "SELECT COUNT(*) FROM media_items WHERE media_type = 'image'"),
        "videos": _scalar(db, "SELECT COUNT(*) FROM media_items WHERE media_type = 'video'"),
        "favorites": _scalar(db, "SELECT COUNT(*) FROM media_items WHERE is_favorite = 1"),
        "with_prompt": _scalar(db, "SELECT COUNT(*) FROM media_items WHERE prompt <> ''"),
        "groups": _scalar(db, "SELECT COUNT(*) FROM groups"),
        "tags": _scalar(db, "SELECT COUNT(*) FROM tags"),
        "ungrouped": _scalar(db, "SELECT COUNT(*) FROM media_items WHERE NOT EXISTS (SELECT 1 FROM media_groups mg WHERE mg.media_id = media_items.id)"),
    }
    usage = app.storage.usage()
    counts["storage"] = {
        "total_bytes": sum(entry["bytes"] for entry in usage.values()),
        "kinds": usage,
        "database_bytes": _file_size(app.db.path),
    }
    return json_response(counts)


def get_settings(app, request, params) -> Response:
    return json_response(settings_payload(app))


def put_settings(app, request, params) -> Response:
    """Save settings; every value is checked before anything is written."""
    payload = request.json()
    keys = [key for key in EDITABLE_SETTINGS if key in payload]
    wants_groups = HOME_GROUPS_KEY in payload
    if not keys and not wants_groups:
        raise BadRequest("no editable settings provided")

    numbers: dict[str, int] = {}
    for key in keys:
        minimum, maximum = EDITABLE_SETTINGS[key]
        try:
            value = int(payload[key])
        except (TypeError, ValueError):
            raise ValidationError(f"{key} must be an integer") from None
        if not minimum <= value <= maximum:
            raise ValidationError(f"{key} must be between {minimum} and {maximum}")
        numbers[key] = value
    group_ids = _home_group_ids(app, payload[HOME_GROUPS_KEY]) if wants_groups else None

    for key, value in numbers.items():
        app.db.set_setting(key, str(value))
    if group_ids is not None:
        with app.db.transaction():
            relations.set_home_groups(app.db, group_ids)
    return json_response(settings_payload(app))


def _home_group_ids(app, value) -> list[int]:
    if not isinstance(value, list):
        raise ValidationError("home_group_ids must be a list of group ids")
    ids: set[int] = set()
    for entry in value:
        try:
            ids.add(int(entry))
        except (TypeError, ValueError):
            raise ValidationError(f"home_group_ids must be group ids, not {entry!r}") from None
    known = {int(row["id"]) for row in app.db.query("SELECT id FROM groups")}
    unknown = sorted(ids - known)
    if unknown:
        raise ValidationError(f"no such group: {', '.join(str(item) for item in unknown)}")
    return sorted(ids)


def settings_payload(app) -> dict:
    stored = app.db.all_settings()
    return {
        "thumbnail_max_edge": int(stored.get("thumbnail_max_edge", app.config.thumbnail_max_edge)),
        "items_per_page": int(stored.get("items_per_page", app.config.items_per_page)),
        "max_upload_mb": app.config.max_upload_mb,
        "home_group_ids": queries.visible_group_ids(app.db),
        "auth_enabled": app.auth.enabled,
        "username": app.accounts.username() if app.auth.enabled else None,
        "version": __version__,
        "search_engine": "fts5" if app.db.fts_enabled() else "like",
    }


def _scalar(db, sql: str) -> int:
    row = db.query_one(sql)
    return int(row[0]) if row else 0


def _file_size(path) -> int:
    try:
        return path.stat().st_size
    except OSError:  # pragma: no cover - defensive
        return 0
