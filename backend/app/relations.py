"""Group and tag linking helpers (many-to-many, spec §6.2 / §7)."""

from __future__ import annotations

import sqlite3

from .db import now_iso
from .errors import NotFound, ValidationError

_MAX_NAME = 120
UNSET = object()


def clean_name(value: object) -> str:
    name = str(value or "").strip()
    if not name:
        raise ValidationError("name must not be empty")
    if len(name) > _MAX_NAME:
        raise ValidationError(f"name must be { _MAX_NAME } characters or fewer")
    return name


def resolve_group_ids(db, values: list) -> list[int]:
    """Accept ids or names; names are created on demand."""
    resolved: list[int] = []
    for value in values:
        group = _find_group(db, value)
        if group is None:
            if isinstance(value, (int,)) or (isinstance(value, str) and value.isdigit()):
                raise NotFound(f"group {value} does not exist")
            group = create_group(db, clean_name(value))
        resolved.append(int(group["id"]))
    return sorted(set(resolved))


def resolve_tag_ids(db, values: list) -> list[int]:
    resolved: list[int] = []
    for value in values:
        tag = _find_tag(db, value)
        if tag is None:
            tag = create_tag(db, clean_name(value))
        resolved.append(int(tag["id"]))
    return sorted(set(resolved))


def _find_group(db, value) -> sqlite3.Row | None:
    if isinstance(value, bool):
        raise ValidationError("invalid group reference")
    if isinstance(value, int) or (isinstance(value, str) and value.isdigit()):
        return db.query_one("SELECT id FROM groups WHERE id = ?", (int(value),))
    return db.query_one("SELECT id FROM groups WHERE name = ? COLLATE NOCASE", (clean_name(value),))


def _find_tag(db, value) -> sqlite3.Row | None:
    if isinstance(value, bool):
        raise ValidationError("invalid tag reference")
    if isinstance(value, int) or (isinstance(value, str) and value.isdigit() and not str(value).startswith("0")):
        return db.query_one("SELECT id FROM tags WHERE id = ?", (int(value),))
    return db.query_one("SELECT id FROM tags WHERE name = ? COLLATE NOCASE", (clean_name(value),))


def create_group(db, name: str, description: str = "") -> sqlite3.Row:
    """A group the user creates starts off the home page (spec: Settings decides)."""
    existing = db.query_one("SELECT id FROM groups WHERE name = ? COLLATE NOCASE", (name,))
    if existing:
        return existing
    now = now_iso()
    group_id = db.insert(
        "INSERT INTO groups (name, description, created_at, updated_at) VALUES (?, ?, ?, ?)",
        (name, description, now, now),
    )
    return db.query_one("SELECT * FROM groups WHERE id = ?", (group_id,))


def create_tag(db, name: str) -> sqlite3.Row:
    existing = db.query_one("SELECT id FROM tags WHERE name = ? COLLATE NOCASE", (name,))
    if existing:
        return existing
    tag_id = db.insert("INSERT INTO tags (name, created_at) VALUES (?, ?)", (name, now_iso()))
    return db.query_one("SELECT * FROM tags WHERE id = ?", (tag_id,))


def set_item_groups(db, media_id: int, group_ids: list[int]) -> None:
    current = {row["group_id"] for row in db.query("SELECT group_id FROM media_groups WHERE media_id = ?", (media_id,))}
    wanted = set(group_ids)
    for group_id in current - wanted:
        db.execute("DELETE FROM media_groups WHERE media_id = ? AND group_id = ?", (media_id, group_id))
    for group_id in wanted - current:
        db.execute("INSERT INTO media_groups (media_id, group_id, created_at) VALUES (?, ?, ?)", (media_id, group_id, now_iso()))


def set_item_tags(db, media_id: int, tag_ids: list[int]) -> None:
    current = {row["tag_id"] for row in db.query("SELECT tag_id FROM media_tags WHERE media_id = ?", (media_id,))}
    wanted = set(tag_ids)
    for tag_id in current - wanted:
        db.execute("DELETE FROM media_tags WHERE media_id = ? AND tag_id = ?", (media_id, tag_id))
    for tag_id in wanted - current:
        db.execute("INSERT INTO media_tags (media_id, tag_id, created_at) VALUES (?, ?, ?)", (media_id, tag_id, now_iso()))


def add_group_to_item(db, media_id: int, group_id: int) -> None:
    db.execute(
        "INSERT OR IGNORE INTO media_groups (media_id, group_id, created_at) VALUES (?, ?, ?)", (media_id, group_id, now_iso())
    )


def remove_group_from_item(db, media_id: int, group_id: int) -> None:
    db.execute("DELETE FROM media_groups WHERE media_id = ? AND group_id = ?", (media_id, group_id))


# --------------------------------------------------------------- management
def find_group(db, name: str) -> sqlite3.Row | None:
    return db.query_one("SELECT * FROM groups WHERE name = ? COLLATE NOCASE", (clean_name(name),))


def find_tag(db, name: str) -> sqlite3.Row | None:
    return db.query_one("SELECT * FROM tags WHERE name = ? COLLATE NOCASE", (clean_name(name),))


def update_group(db, group_id: int, *, name: str | None = None, description: str | None = None, cover: object = UNSET) -> None:
    updates: dict[str, object] = {"updated_at": now_iso()}
    if name is not None:
        updates["name"] = clean_name(name)
    if description is not None:
        updates["description"] = description
    if cover is not UNSET:
        updates["cover_media_id"] = cover
    assignments = ", ".join(f"{key} = ?" for key in updates)
    db.execute(f"UPDATE groups SET {assignments} WHERE id = ?", (*updates.values(), group_id))


def set_home_groups(db, group_ids: list[int]) -> list[int]:
    """Make exactly these groups visible on the home page."""
    wanted = sorted({int(value) for value in group_ids})
    stamp = now_iso()
    if wanted:
        placeholders = ",".join("?" * len(wanted))
        db.execute(f"UPDATE groups SET show_on_home = 0, updated_at = ? WHERE show_on_home = 1 AND id NOT IN ({placeholders})", (stamp, *wanted))
        db.execute(f"UPDATE groups SET show_on_home = 1, updated_at = ? WHERE show_on_home = 0 AND id IN ({placeholders})", (stamp, *wanted))
    else:
        db.execute("UPDATE groups SET show_on_home = 0, updated_at = ? WHERE show_on_home = 1", (stamp,))
    return wanted


def delete_group(db, group_id: int) -> None:
    """Links disappear (ON DELETE CASCADE), media never does (spec §6.2)."""
    db.execute("DELETE FROM groups WHERE id = ?", (group_id,))


def rename_tag(db, tag_id: int, name: str) -> int:
    """Rename a tag, merging into an existing tag of that name instead of failing."""
    target = clean_name(name)
    existing = db.query_one("SELECT id FROM tags WHERE name = ? COLLATE NOCASE", (target,))
    if existing and int(existing["id"]) != int(tag_id):
        merge_tags(db, int(tag_id), int(existing["id"]))
        return int(existing["id"])
    db.execute("UPDATE tags SET name = ? WHERE id = ?", (target, tag_id))
    return int(tag_id)


def merge_tags(db, source_id: int, target_id: int) -> None:
    db.execute(
        "INSERT OR IGNORE INTO media_tags (media_id, tag_id, created_at) "
        "SELECT media_id, ?, ? FROM media_tags WHERE tag_id = ?",
        (target_id, now_iso(), source_id),
    )
    db.execute("DELETE FROM media_tags WHERE tag_id = ?", (source_id,))
    db.execute("DELETE FROM tags WHERE id = ?", (source_id,))


def delete_tag(db, tag_id: int) -> None:
    db.execute("DELETE FROM tags WHERE id = ?", (tag_id,))


def add_tag_to_item(db, media_id: int, tag_id: int) -> None:
    db.execute("INSERT OR IGNORE INTO media_tags (media_id, tag_id, created_at) VALUES (?, ?, ?)", (media_id, tag_id, now_iso()))


def remove_tag_from_item(db, media_id: int, tag_id: int) -> None:
    db.execute("DELETE FROM media_tags WHERE media_id = ? AND tag_id = ?", (media_id, tag_id))
