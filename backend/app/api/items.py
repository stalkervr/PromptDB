"""Media item CRUD, feed queries, favorites and group links."""

from __future__ import annotations

from pathlib import Path

from .. import fields, queries, relations
from ..db import now_iso
from ..errors import BadRequest, NotFound, ValidationError
from ..media import images, videos
from ..queries import FeedQuery, Filters
from ..serializers import detail_item, list_item
from ..web.response import Response, json_response, no_content
from . import media_files, workflows


def register(app) -> None:
    app.router.add("GET", "/api/items", list_items)
    app.router.add("POST", "/api/items", create_item)
    app.router.add("GET", "/api/items/{id}", get_item)
    app.router.add("PATCH", "/api/items/{id}", update_item)
    app.router.add("PUT", "/api/items/{id}", update_item)
    app.router.add("DELETE", "/api/items/{id}", delete_item)
    app.router.add("POST", "/api/items/{id}/favorite", favorite)
    app.router.add("POST", "/api/items/{id}/groups", add_group)
    app.router.add("DELETE", "/api/items/{id}/groups/{group_id}", remove_group)
    app.router.add("POST", "/api/items/{id}/tags", add_tag)
    app.router.add("DELETE", "/api/items/{id}/tags/{tag_id}", remove_tag)
    media_files.register(app)
    workflows.register(app)


# ----------------------------------------------------------------------- list
def list_items(app, request, params) -> Response:
    return feed_response(app, request, filters_from_request(app, request))


def feed_response(app, request, filters: Filters) -> Response:
    """Shared by the feed and by group/tag item listings (same filters and paging)."""
    limit = request.int_query("limit", app.setting_int("items_per_page", app.config.items_per_page), minimum=1, maximum=500)
    offset = request.int_query("offset", 0, minimum=0, maximum=1_000_000_000)
    page = FeedQuery(app.db, filters, fts_available=app.db.fts_enabled()).fetch(limit, offset)
    relations_map = queries.relations_for(app.db, [row["id"] for row in page.rows])
    return json_response(
        {
            "items": [list_item(row, relations_map) for row in page.rows],
            "total": page.total,
            "limit": page.limit,
            "offset": page.offset,
            "has_more": page.has_more,
            "filters": {
                "search": filters.search,
                "media_type": filters.media_type,
                "favorite_only": filters.favorite_only,
                "group_ids": filters.group_ids,
                "tag_ids": filters.tag_ids,
                "model_name": filters.model_name,
                "sort": filters.sort,
                "home_only": filters.home_group_ids is not None,
            },
        }
    )


def filters_from_request(app, request, *, force_group: int | None = None, force_tag: int | None = None) -> Filters:
    media_type = request.query("type")
    if media_type in ("", "all"):
        media_type = None
    if media_type not in (None, "image", "video"):
        raise BadRequest("type must be image or video")

    sort = request.query("sort") or "created_desc"
    if sort not in queries.SORTS:
        raise BadRequest(f"sort must be one of: {', '.join(sorted(queries.SORTS))}")

    no_group = request.query("no_group") in ("1", "true", "yes")

    return Filters(
        search=request.query("q", "") or "",
        media_type=media_type,
        favorite_only=request.query("favorite") in ("1", "true", "yes"),
        group_ids=[force_group] if force_group is not None else _filter_ids(app, request, "group"),
        tag_ids=[force_tag] if force_tag is not None else _filter_ids(app, request, "tag"),
        group_match=_match_mode(request, "group"),
        tag_match=_match_mode(request, "tag"),
        model_name=(request.query("model") or None),
        with_prompt_only=request.query("has_prompt") in ("1", "true", "yes"),
        sort=sort,
        no_group_only=no_group,
        home_group_ids=_home_scope(app, request, force_group=force_group, force_tag=force_tag, no_group=no_group),
        match_nothing=_requested_but_unresolved(app, request, skip_group=force_group, skip_tag=force_tag),
    )


def _home_scope(app, request, *, force_group: int | None, force_tag: int | None, no_group: bool) -> list[int] | None:
    """Limit the feed to the groups picked for the home page (Settings → Home page).

    Navigating somewhere on purpose keeps everything visible: a group/tag
    listing, an explicit ``?group=`` filter, or the "No group" listing (which by
    definition holds materials of no group at all). ``?home=all`` is how the
    Favorites page asks for the whole library.
    """
    if (request.query("home") or "").strip().lower() in ("all", "any", "off", "0"):
        return None
    if no_group or force_group is not None or force_tag is not None or request.query_list("group"):
        return None
    return queries.visible_group_ids(app.db)


def _requested_but_unresolved(app, request, *, skip_group: int | None = None, skip_tag: int | None = None) -> bool:
    """``?tag=unknown`` must return nothing instead of silently ignoring the filter."""
    if skip_group is None and request.query_list("group") and not _filter_ids(app, request, "group"):
        return True
    if skip_tag is None and request.query_list("tag") and not _filter_ids(app, request, "tag"):
        return True
    return False


def _match_mode(request, kind: str) -> str:
    value = (request.query(f"{kind}_match") or "any").strip().lower()
    if value not in ("any", "all"):
        raise BadRequest(f"{kind}_match must be any or all")
    return value


def _filter_ids(app, request, kind: str) -> list[int]:
    values = request.query_list(kind)
    if not values:
        return []
    table = "groups" if kind == "group" else "tags"
    ids: list[int] = []
    names: list[str] = []
    for value in values:
        if value.isdigit():
            ids.append(int(value))
        else:
            names.append(value)
    found: list[int] = []
    if ids:
        placeholders = ",".join("?" * len(ids))
        found.extend(row["id"] for row in app.db.query(f"SELECT id FROM {table} WHERE id IN ({placeholders})", tuple(ids)))
    if names:
        placeholders = ",".join("?" * len(names))
        found.extend(
            row["id"]
            for row in app.db.query(f"SELECT id FROM {table} WHERE name COLLATE NOCASE IN ({placeholders})", tuple(names))
        )
    return sorted(set(found))


# ------------------------------------------------------------------- mutation
def create_item(app, request, params) -> Response:
    payload = request.json()
    upload_id = fields.text_field(payload, "upload_id", max_length=64, required=True)
    upload_path = app.uploads.find(upload_id)
    if upload_path is None:
        raise ValidationError("upload_id is unknown or expired, upload the file again")
    upload = app.uploads.revalidate(upload_path)

    metadata_hints = fields.bool_field(payload, "use_metadata_hints", default=True)
    values = _collect_fields(payload, hints=upload.hints if metadata_hints else None)

    now = now_iso()
    with app.db.transaction():
        cursor = app.db.execute(
            """
            INSERT INTO media_items (
                title, description, file_path, file_name, media_type, mime_type, file_size,
                width, height, duration, prompt, negative_prompt, model_name, seed, sampler,
                steps, cfg_scale, extra_parameters, is_favorite, created_at, updated_at
            ) VALUES (?, ?, '', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                values["title"],
                values["description"],
                upload.original_name,
                upload.media_type,
                upload.mime_type,
                upload.size,
                upload.width,
                upload.height,
                upload.duration,
                values["prompt"],
                values["negative_prompt"],
                values["model_name"],
                values["seed"],
                values["sampler"],
                values["steps"],
                values["cfg_scale"],
                values["extra_parameters"],
                1 if values["is_favorite"] else 0,
                now,
                now,
            ),
        )
        media_id = cursor.lastrowid
        try:
            generated = _generate_derived_files(app, upload, media_id, upload_path)
            original_rel = app.storage.move_into_place(upload_path, "originals", media_id, upload.extension)
            app.db.execute(
                """
                UPDATE media_items
                SET file_path = ?, thumb_path = ?, preview_path = ?, updated_at = ?
                WHERE id = ?
                """,
                (original_rel, generated.get("thumb"), generated.get("preview"), now_iso(), media_id),
            )
            _apply_relations(app, media_id, payload)
        except BaseException:
            for key in ("thumb", "preview", "original"):
                if generated.get(key):
                    app.storage.remove(generated[key])
            raise

    app.uploads.discard(upload_id)
    return json_response(fetch_detail(app, media_id), status=201)


def update_item(app, request, params) -> Response:
    row = _row_or_404(app, params["id"])
    payload = request.json()
    values = _collect_fields(payload, hints=None, partial=True, existing=row)

    updates: dict[str, object] = {}
    for key in (
        "title",
        "description",
        "prompt",
        "negative_prompt",
        "model_name",
        "seed",
        "sampler",
        "steps",
        "cfg_scale",
        "extra_parameters",
    ):
        if key in values:
            updates[key] = values[key]
    if "is_favorite" in values:
        updates["is_favorite"] = 1 if values["is_favorite"] else 0

    new_upload_id = payload.get("upload_id")
    if new_upload_id:
        upload_path = app.uploads.find(str(new_upload_id))
        if upload_path is None:
            raise ValidationError("upload_id is unknown or expired, upload the file again")
        upload = app.uploads.revalidate(upload_path)
        if upload.media_type != row["media_type"]:
            raise ValidationError(f"cannot replace a {row['media_type']} with a {upload.media_type} file")
        updates.update(
            {
                "file_name": upload.original_name,
                "mime_type": upload.mime_type,
                "file_size": upload.size,
                "width": upload.width,
                "height": upload.height,
                "duration": upload.duration,
            }
        )
        generated = _generate_derived_files(app, upload, int(row["id"]), upload_path)
        updates["file_path"] = app.storage.move_into_place(upload_path, "originals", int(row["id"]), upload.extension)
        if generated.get("thumb"):
            updates["thumb_path"] = generated["thumb"]
        if generated.get("preview"):
            updates["preview_path"] = generated["preview"]
        app.uploads.discard(str(new_upload_id))

    if "groups" in payload or "tags" in payload:
        _apply_relations(app, int(row["id"]), payload)

    if updates:
        updates["updated_at"] = now_iso()
        assignments = ", ".join(f"{key} = ?" for key in updates)
        app.db.execute(f"UPDATE media_items SET {assignments} WHERE id = ?", (*updates.values(), row["id"]))
        _cleanup_replaced_files(app, row, updates)

    return json_response(fetch_detail(app, int(row["id"])))


def delete_item(app, request, params) -> Response:
    row = _row_or_404(app, params["id"])
    app.db.execute("DELETE FROM media_items WHERE id = ?", (row["id"],))
    for relative in (row["file_path"], row["thumb_path"], row["preview_path"]):
        app.storage.remove(relative)
    return no_content()


def favorite(app, request, params) -> Response:
    row = _row_or_404(app, params["id"])
    payload = request.json()
    wanted = fields.bool_field(payload, "is_favorite", default=not bool(row["is_favorite"]))
    app.db.execute(
        "UPDATE media_items SET is_favorite = ?, updated_at = ? WHERE id = ?",
        (1 if wanted else 0, now_iso(), row["id"]),
    )
    return json_response({"id": row["id"], "is_favorite": wanted})


def add_group(app, request, params) -> Response:
    row = _row_or_404(app, params["id"])
    payload = request.json()
    values = payload.get("group_ids")
    if not values and payload.get("group_id") is not None:
        values = [payload["group_id"]]
    group_ids = relations.resolve_group_ids(app.db, values if isinstance(values, list) else values or [])
    if not group_ids:
        raise BadRequest("group_id or group_ids is required")
    for group_id in group_ids:
        relations.add_group_to_item(app.db, int(row["id"]), group_id)
    return json_response(fetch_detail(app, int(row["id"])))


def remove_group(app, request, params) -> Response:
    row = _row_or_404(app, params["id"])
    try:
        group_id = int(params["group_id"])
    except ValueError:
        raise NotFound("group not found") from None
    relations.remove_group_from_item(app.db, int(row["id"]), group_id)
    return json_response(fetch_detail(app, int(row["id"])))


def get_item(app, request, params) -> Response:
    row = _row_or_404(app, params["id"])
    return json_response(fetch_detail(app, int(row["id"])))


def add_tag(app, request, params) -> Response:
    row = _row_or_404(app, params["id"])
    payload = request.json()
    values = payload.get("tag_ids")
    if not values and payload.get("tag_id") is not None:
        values = [payload["tag_id"]]
    tag_ids = relations.resolve_tag_ids(app.db, values if isinstance(values, list) else values or [])
    if not tag_ids:
        raise BadRequest("tag_id or tag_ids is required")
    for tag_id in tag_ids:
        relations.add_tag_to_item(app.db, int(row["id"]), tag_id)
    return json_response(fetch_detail(app, int(row["id"])))


def remove_tag(app, request, params) -> Response:
    row = _row_or_404(app, params["id"])
    try:
        tag_id = int(params["tag_id"])
    except ValueError:
        raise NotFound("tag not found") from None
    relations.remove_tag_from_item(app.db, int(row["id"]), tag_id)
    return json_response(fetch_detail(app, int(row["id"])))


# ------------------------------------------------------------------ internals
def fetch_detail(app, media_id: int) -> dict:
    row = app.db.query_one("SELECT * FROM media_items WHERE id = ?", (media_id,))
    if row is None:
        raise NotFound("media item not found")
    groups, tags = queries.item_relations(app.db, media_id)
    detail = detail_item(row, groups, tags)
    detail["workflow"] = workflows.summary_for(app, row)
    return detail


def _row_or_404(app, raw_id: str):
    try:
        media_id = int(raw_id)
    except ValueError:
        raise NotFound("media item not found") from None
    row = app.db.query_one("SELECT * FROM media_items WHERE id = ?", (media_id,))
    if row is None:
        raise NotFound("media item not found")
    return row


def _collect_fields(payload: dict, *, hints=None, partial: bool = False, existing=None) -> dict:
    values: dict[str, object] = {}

    def current(key: str):
        if existing is not None:
            return existing[key]
        return None

    text_specs = {
        "title": 200,
        "description": 8000,
        "prompt": 32000,
        "negative_prompt": 32000,
        "model_name": 120,
    }
    for key, max_length in text_specs.items():
        if key in payload:
            values[key] = fields.text_field(payload, key, max_length=max_length)
        elif not partial:
            hint = getattr(hints, key, "") if hints is not None else ""
            values[key] = hint or (current(key) or "")

    if "seed" in payload:
        values["seed"] = fields.optional_text(payload, "seed", max_length=64)
    elif not partial:
        values["seed"] = (getattr(hints, "seed", "") if hints else "") or current("seed")

    if "sampler" in payload:
        values["sampler"] = fields.optional_text(payload, "sampler", max_length=64)
    elif not partial:
        values["sampler"] = (getattr(hints, "sampler", "") if hints else "") or current("sampler")

    if "steps" in payload:
        values["steps"] = fields.int_field(payload, "steps", minimum=0, maximum=10_000)
    elif not partial:
        values["steps"] = (getattr(hints, "steps", None) if hints else None) or current("steps")

    if "cfg_scale" in payload:
        values["cfg_scale"] = fields.float_field(payload, "cfg_scale", minimum=0, maximum=1000)
    elif not partial:
        values["cfg_scale"] = (getattr(hints, "cfg_scale", None) if hints else None) or current("cfg_scale")

    if "extra_parameters" in payload:
        values["extra_parameters"] = fields.json_field(payload, "extra_parameters")
    elif not partial:
        hinted = hints.as_json() if hints is not None else ""
        values["extra_parameters"] = hinted or (current("extra_parameters") or None)

    if "is_favorite" in payload:
        values["is_favorite"] = fields.bool_field(payload, "is_favorite")
    elif not partial:
        values["is_favorite"] = bool(current("is_favorite"))

    return values


def _apply_relations(app, media_id: int, payload: dict) -> None:
    if "groups" in payload:
        group_ids = relations.resolve_group_ids(app.db, fields.string_list_field(payload, "groups"))
        relations.set_item_groups(app.db, media_id, group_ids)
    if "tags" in payload:
        tag_ids = relations.resolve_tag_ids(app.db, fields.string_list_field(payload, "tags"))
        relations.set_item_tags(app.db, media_id, tag_ids)


def _generate_derived_files(app, upload, media_id: int, source: Path) -> dict:
    generated: dict[str, str] = {}
    if upload.media_type == "image" and images.available():
        max_edge = app.setting_int("thumbnail_max_edge", app.config.thumbnail_max_edge)
        target = app.storage.allocate("thumbs", media_id, ".webp")
        result = images.make_thumbnail(source, target, max_edge)
        generated["thumb"] = app.storage.relative(target.with_suffix(result.extension), "thumbs")
    elif upload.media_type == "video":
        preview_target = app.storage.allocate("previews", media_id, ".jpg")
        if videos.make_preview(app.config, source, preview_target, max_edge=app.setting_int("thumbnail_max_edge", 640) * 2):
            generated["preview"] = app.storage.relative(preview_target, "previews")
    return generated


def _cleanup_replaced_files(app, old_row, updates: dict) -> None:
    for column in ("file_path", "thumb_path", "preview_path"):
        old_value = old_row[column]
        new_value = updates.get(column)
        if new_value and old_value and old_value != new_value:
            app.storage.remove(old_value)
