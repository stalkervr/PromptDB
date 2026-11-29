"""Tag CRUD, counters and tag item listings (spec §7)."""

from __future__ import annotations

from .. import fields, queries, relations
from ..errors import BadRequest, Conflict, NotFound
from ..web.response import Response, json_response, no_content
from . import items as items_api


def register(app) -> None:
    app.router.add("GET", "/api/tags", list_tags)
    # registered before /api/tags/{id} on purpose: the router matches in order
    app.router.add("GET", "/api/tags/popular", popular_tags)
    app.router.add("POST", "/api/tags", create_tag)
    app.router.add("GET", "/api/tags/{id}", get_tag)
    app.router.add("PATCH", "/api/tags/{id}", update_tag)
    app.router.add("PUT", "/api/tags/{id}", update_tag)
    app.router.add("DELETE", "/api/tags/{id}", delete_tag)
    app.router.add("GET", "/api/tags/{id}/items", tag_items)


def list_tags(app, request, params) -> Response:
    limit = request.int_query("limit", 200, minimum=1, maximum=1000)
    offset = request.int_query("offset", 0, minimum=0, maximum=1_000_000_000)
    sort = request.query("sort") or "popular"
    if sort not in queries.TAG_SORTS:
        raise BadRequest(f"sort must be one of: {', '.join(sorted(queries.TAG_SORTS))}")
    tags, total = queries.tag_list(app.db, limit, offset, search=request.query("q", "") or "", sort=sort)
    return json_response({"tags": tags, "total": total, "limit": limit, "offset": offset})


def popular_tags(app, request, params) -> Response:
    limit = request.int_query("limit", 40, minimum=1, maximum=1000)
    tags, _ = queries.tag_list(app.db, limit, 0, search=request.query("q", "") or "", sort="popular")
    return json_response({"tags": tags})


def create_tag(app, request, params) -> Response:
    payload = request.json()
    name = fields.text_field(payload, "name", max_length=120, required=True)
    if relations.find_tag(app.db, name) is not None:
        raise Conflict(f"a tag named \"{name}\" already exists")
    tag = relations.create_tag(app.db, name)
    return json_response(dict(queries.tag_row(app.db, int(tag["id"]))), status=201)


def get_tag(app, request, params) -> Response:
    tag = _tag_or_404(app, params["id"])
    return json_response(dict(tag))


def update_tag(app, request, params) -> Response:
    tag = _tag_or_404(app, params["id"])
    payload = request.json()
    name = fields.text_field(payload, "name", max_length=120) or None
    merge_into = payload.get("merge_into")
    if name is None and merge_into is None:
        raise BadRequest("nothing to update")

    tag_id = int(tag["id"])
    if name is not None:
        # renaming onto an existing tag merges them instead of failing (tags are cheap)
        tag_id = relations.rename_tag(app.db, tag_id, name)
    if merge_into is not None:
        target = _tag_or_404(app, str(merge_into))
        if int(target["id"]) != tag_id:
            relations.merge_tags(app.db, tag_id, int(target["id"]))
            tag_id = int(target["id"])
    return json_response(dict(queries.tag_row(app.db, tag_id)))


def delete_tag(app, request, params) -> Response:
    tag = _tag_or_404(app, params["id"])
    relations.delete_tag(app.db, int(tag["id"]))
    return no_content()


def tag_items(app, request, params) -> Response:
    tag = _tag_or_404(app, params["id"])
    filters = items_api.filters_from_request(app, request, force_tag=int(tag["id"]))
    return items_api.feed_response(app, request, filters)


def _tag_or_404(app, raw_id: str):
    try:
        tag_id = int(raw_id)
    except ValueError:
        raise NotFound("tag not found") from None
    tag = queries.tag_row(app.db, tag_id)
    if tag is None:
        raise NotFound("tag not found")
    return tag
