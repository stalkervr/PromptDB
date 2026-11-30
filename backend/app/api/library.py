"""Clearing the library from the settings page: everything, or chosen groups.

Groups and tags themselves survive a clear — only materials and the files on disk
go away, so the structure the user built stays in place. A safety copy is written
before anything is removed, and the whole purge runs under the backup lock so it
can never overlap a copy or a restore.

Handler signature across the whole API: ``handler(app, request, params)``.
"""

from __future__ import annotations

from .. import backups, fields
from ..errors import ValidationError
from ..web.response import Response, json_response

#: a group entry in the request that means "materials the user never filed"
NO_GROUP = "none"


def register(app) -> None:
    app.router.add("POST", "/api/library/clear", clear_library)


def clear_library(app, request, params) -> Response:
    payload = request.json()
    everything = fields.bool_field(payload, "all", default=False)
    want_copy = fields.bool_field(payload, "backup", default=True)
    requested = [] if everything else fields.string_list_field(payload, "group_ids")

    if not everything and not requested:
        raise ValidationError('choose what to clear: all, or group_ids ("none" for materials without a group)')

    group_ids, no_group = _resolve(app, requested)
    if not everything and not group_ids and not no_group:
        raise ValidationError("none of those groups exists")

    with backups.library_lock(app):
        if _count(app, everything=everything, group_ids=group_ids, no_group=no_group) == 0:
            raise ValidationError("there is nothing to clear in the library")

        archive = backups.create(app) if want_copy else None
        victims = _matching(app, everything=everything, group_ids=group_ids, no_group=no_group)
        clause, params_sql = _clause(everything=everything, group_ids=group_ids, no_group=no_group)
        with app.db.transaction():
            app.db.execute(f"DELETE FROM media_items WHERE {clause}", params_sql)
        for row in victims:
            for relative in (row["file_path"], row["thumb_path"], row["preview_path"]):
                app.storage.remove(relative)
        if everything:
            # a purge is the moment an abandoned upload is definitely unwanted
            app.storage.cleanup_uploads(0)
        kept = int(app.db.query_one("SELECT COUNT(*) FROM media_items")[0])

    return json_response(
        {
            "removed": len(victims),
            "kept": kept,
            "all": everything,
            "groups": _names(app, group_ids),
            "no_group": no_group,
            "backup": archive.name if archive else None,
        }
    )


def _resolve(app, requested: list) -> tuple[list[int], bool]:
    """Turn request entries into existing group ids plus the "no group" flag."""
    ids: list[int] = []
    no_group = False
    for entry in requested:
        if isinstance(entry, str) and entry.strip().lower() == NO_GROUP:
            no_group = True
            continue
        try:
            ids.append(int(entry))
        except (TypeError, ValueError):
            raise ValidationError(f'"{entry}" is not a group id ("none" means materials without a group)') from None
    unique = sorted(set(ids))
    if not unique:
        return [], no_group
    placeholders = ",".join("?" * len(unique))
    found = {int(row["id"]) for row in app.db.query(f"SELECT id FROM groups WHERE id IN ({placeholders})", tuple(unique))}
    missing = [str(value) for value in unique if value not in found]
    if missing:
        raise ValidationError(f"no such group: {', '.join(missing)}")
    return unique, no_group


def _clause(*, everything: bool, group_ids: list[int], no_group: bool) -> tuple[str, tuple]:
    """One predicate used for both counting and deleting, so they cannot diverge."""
    if everything:
        return "1 = 1", ()
    pieces: list[str] = []
    params: list[object] = []
    if group_ids:
        placeholders = ",".join("?" * len(group_ids))
        pieces.append(
            "EXISTS (SELECT 1 FROM media_groups mg WHERE mg.media_id = media_items.id"
            f" AND mg.group_id IN ({placeholders}))"
        )
        params.extend(group_ids)
    if no_group:
        pieces.append("NOT EXISTS (SELECT 1 FROM media_groups mg WHERE mg.media_id = media_items.id)")
    return "(" + " OR ".join(pieces) + ")", tuple(params)


def _count(app, **kwargs) -> int:
    clause, params = _clause(**kwargs)
    return int(app.db.query_one(f"SELECT COUNT(*) FROM media_items WHERE {clause}", params)[0])


def _matching(app, **kwargs) -> list:
    clause, params = _clause(**kwargs)
    return app.db.query(
        "SELECT id, file_path, thumb_path, preview_path FROM media_items WHERE " + clause + " ORDER BY id",
        params,
    )


def _names(app, group_ids: list[int]) -> list[str]:
    if not group_ids:
        return []
    placeholders = ",".join("?" * len(group_ids))
    rows = app.db.query(f"SELECT id, name FROM groups WHERE id IN ({placeholders})", tuple(group_ids))
    by_id = {int(row["id"]): row["name"] for row in rows}
    return [by_id[value] for value in group_ids if value in by_id]
