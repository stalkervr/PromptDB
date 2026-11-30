"""Row -> JSON serializers. Keeps list payloads small and detail payloads full."""

from __future__ import annotations

import json
import sqlite3

from .media.formats import display_name_or_none

LIST_FIELDS = (
    "id",
    "title",
    "media_type",
    "mime_type",
    "file_size",
    "width",
    "height",
    "duration",
    "is_favorite",
    "model_name",
    "created_at",
    "updated_at",
)

DETAIL_EXTRA = (
    "description",
    "prompt",
    "negative_prompt",
    "model_name",
    "seed",
    "sampler",
    "steps",
    "cfg_scale",
    "extra_parameters",
    "file_name",
)


def _flag(value) -> bool:
    return bool(value)


def thumbnail_url(row: sqlite3.Row, version: str = "") -> str | None:
    if not row["thumb_path"]:
        return None
    suffix = f"?v={version}" if version else ""
    return f"/api/items/{row['id']}/thumb{suffix}"


def list_item(row: sqlite3.Row, relations: dict[int, dict] | None = None) -> dict:
    version = str(row["updated_at"])
    payload = {
        "id": row["id"],
        "title": row["title"] or None,
        "media_type": row["media_type"],
        "mime_type": row["mime_type"],
        "file_size": row["file_size"],
        "width": row["width"],
        "height": row["height"],
        "duration": row["duration"],
        "is_favorite": _flag(row["is_favorite"]),
        "has_prompt": bool(row["prompt"]),
        "model_name": row["model_name"] or None,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "thumb_url": thumbnail_url(row, version),
        "preview_url": (f"/api/items/{row['id']}/preview?v={version}" if row["preview_path"] else None),
        "file_url": f"/api/items/{row['id']}/file",
        "aspect_ratio": round(row["width"] / row["height"], 6) if row["width"] and row["height"] else None,
    }
    if relations is not None:
        payload.update(relations.get(payload["id"], {"groups": [], "tags": []}))
    return payload


def detail_item(row: sqlite3.Row, groups: list[dict], tags: list[dict]) -> dict:
    payload = list_item(row)
    payload["preview_url"] = f"/api/items/{row['id']}/preview" if row["preview_path"] else None
    payload["file_name"] = display_name_or_none(row["file_name"])
    payload["description"] = row["description"]
    payload["prompt"] = row["prompt"]
    payload["negative_prompt"] = row["negative_prompt"]
    payload["seed"] = row["seed"]
    payload["sampler"] = row["sampler"]
    payload["steps"] = row["steps"]
    payload["cfg_scale"] = row["cfg_scale"]
    payload["has_thumb"] = bool(row["thumb_path"])
    payload["has_preview"] = bool(row["preview_path"])
    try:
        payload["extra_parameters"] = json.loads(row["extra_parameters"]) if row["extra_parameters"] else None
    except json.JSONDecodeError:  # pragma: no cover - defensive
        payload["extra_parameters"] = {"text": row["extra_parameters"]}
    payload["groups"] = groups
    payload["tags"] = tags
    return payload
