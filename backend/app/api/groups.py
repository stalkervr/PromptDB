"""Group CRUD and group membership (spec §6)."""

from __future__ import annotations

from .. import fields, queries, relations
from ..errors import BadRequest, Conflict, NotFound, ValidationError
from ..web.response import Response, json_response, no_content
from . import items as items_api


def register(app) -> None:
    app.router.add("GET", "/api/groups", list_groups)
    app.router.add("POST", "/api/groups", create_group)
    app.router.add("GET", "/api/groups/{id}", get_group)
    app.router.add("PATCH", "/api/groups/{id}", update_group)
    app.router.add("PUT", "/api/groups/{id}", update_group)
    app.router.add("DELETE", "/api/groups/{id}", delete_group)
    app.router.add("GET", "/api/groups/{id}/items", group_items)


def list_groups(app, request, params) -> Response:
    limit = request.int_query("limit", 200, minimum=1, maximum=1000)
    offset = request.int_query("offset", 0, minimum=0, maximum=1_000_000_000)
    sort = request.query("sort") or "name"
    if sort not in queries.GROUP_SORTS:
        raise BadRequest(f"sort must be one of: {', '.join(sorted(queries.GROUP_SORTS))}")
    groups, total = queries.group_list(app.db, limit, offset, search=request.query("q", "") or "", sort=sort)
    return json_response({"groups": groups, "total": total, "limit": limit, "offset": offset})


def create_group(app, request, params) -> Response:
    payload = request.json()
    name = fields.text_field(payload, "name", max_length=120, required=True)
    description = fields.text_field(payload, "description", max_length=2000)
    if relations.find_group(app.db, name) is not None:
        raise Conflict(f"a group named \"{name}\" already exists")
    group = relations.create_group(app.db, name, description)
    cover = _cover_from_payload(app, payload, int(group["id"]))
    if cover is not relations.UNSET:
        relations.update_group(app.db, int(group["id"]), cover=cover)
    return json_response(queries.group_row(app.db, int(group["id"])), status=201)


def get_group(app, request, params) -> Response:
    group = _group_or_404(app, params["id"])
    return json_response(queries.group_row(app.db, int(group["id"])))


def update_group(app, request, params) -> Response:
    group = _group_or_404(app, params["id"])
    payload = request.json()

    name = fields.text_field(payload, "name", max_length=120) or None
    if name is not None:
        clash = relations.find_group(app.db, name)
        if clash is not None and int(clash["id"]) != int(group["id"]):
            raise Conflict(f"a group named \"{name}\" already exists")
    description = fields.text_field(payload, "description", max_length=2000) if "description" in payload else None
    cover = _cover_from_payload(app, payload, int(group["id"]))

    if name is None and description is None and cover is relations.UNSET:
        raise BadRequest("nothing to update")
    relations.update_group(app.db, int(group["id"]), name=name, description=description, cover=cover)
    return json_response(queries.group_row(app.db, int(group["id"])))


def delete_group(app, request, params) -> Response:
    group = _group_or_404(app, params["id"])
    relations.delete_group(app.db, int(group["id"]))
    return no_content()


def group_items(app, request, params) -> Response:
    group = _group_or_404(app, params["id"])
    filters = items_api.filters_from_request(app, request, force_group=int(group["id"]))
    return items_api.feed_response(app, request, filters)


# ------------------------------------------------------------------ internals
def _group_or_404(app, raw_id: str):
    try:
        group_id = int(raw_id)
    except ValueError:
        raise NotFound("group not found") from None
    group = app.db.query_one("SELECT * FROM groups WHERE id = ?", (group_id,))
    if group is None:
        raise NotFound("group not found")
    return group


def _cover_from_payload(app, payload: dict, group_id: int):
    if "cover_media_id" not in payload:
        return relations.UNSET
    value = payload["cover_media_id"]
    if value is None or value == 0:
        return None
    try:
        media_id = int(value)
    except (TypeError, ValueError):
        raise ValidationError("cover_media_id must be a media id or null") from None
    if app.db.query_one("SELECT id FROM media_items WHERE id = ?", (media_id,)) is None:
        raise NotFound("cover media item not found")
    return media_id
