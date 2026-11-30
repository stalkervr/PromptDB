"""Feed queries: full text search, filters, sorting and server side pagination."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field

FTS_TOKEN = re.compile(r"[^\s\"]+")
LIKE_ESCAPE = "\\"

SORTS = {
    "created_desc": "m.created_at DESC, m.id DESC",
    "created_asc": "m.created_at ASC, m.id ASC",
    "updated_desc": "m.updated_at DESC, m.id DESC",
    "updated_asc": "m.updated_at ASC, m.id ASC",
    "title_asc": "m.title COLLATE NOCASE ASC, m.id ASC",
    "title_desc": "m.title COLLATE NOCASE DESC, m.id DESC",
    "id_desc": "m.id DESC",
}


@dataclass
class Filters:
    search: str = ""
    media_type: str | None = None
    favorite_only: bool = False
    group_ids: list[int] = field(default_factory=list)
    tag_ids: list[int] = field(default_factory=list)
    group_match: str = "any"
    tag_match: str = "any"
    model_name: str | None = None
    with_prompt_only: bool = False
    sort: str = "created_desc"
    #: home page curation: only these groups are on the home feed; None keeps
    #: every material (an explicit group filter, a group/tag listing, ?home=all)
    home_group_ids: list[int] | None = None
    #: only materials that belong to no group at all (the "No group" listing)
    no_group_only: bool = False
    #: a filter was requested but resolved to nothing (e.g. unknown tag name)
    match_nothing: bool = False

    @property
    def is_empty(self) -> bool:
        return not (
            self.search
            or self.media_type
            or self.favorite_only
            or self.group_ids
            or self.tag_ids
            or self.model_name
            or self.with_prompt_only
            or self.no_group_only
        )


@dataclass
class Page:
    rows: list[sqlite3.Row]
    total: int
    limit: int
    offset: int

    @property
    def has_more(self) -> bool:
        return self.offset + len(self.rows) < self.total


def build_fts_expression(search: str) -> str:
    """Turn free text into a safe FTS5 expression (prefix match per token)."""
    tokens: list[str] = []
    for raw in FTS_TOKEN.findall(search):
        token = raw.strip('"*^:-()').strip()
        if not token:
            continue
        tokens.append('"' + token.replace('"', '""') + '"*')
    return " ".join(tokens)


class FeedQuery:
    """Single place that assembles SELECT/COUNT for the feed."""

    def __init__(self, db, filters: Filters, *, fts_available: bool):
        self.db = db
        self.filters = filters
        self.fts_available = fts_available

    # ------------------------------------------------------------------ where
    def where(self) -> tuple[list[str], dict[str, object]]:
        clauses: list[str] = []
        params: dict[str, object] = {}
        filters = self.filters

        if filters.match_nothing:
            clauses.append("1 = 0")
        if filters.media_type:
            clauses.append("m.media_type = @media_type")
            params["media_type"] = filters.media_type
        if filters.favorite_only:
            clauses.append("m.is_favorite = 1")
        if filters.with_prompt_only:
            clauses.append("m.prompt <> ''")
        if filters.model_name:
            clauses.append("m.model_name = @model_name")
            params["model_name"] = filters.model_name
        if filters.group_ids:
            clauses.extend(_link_clauses("media_groups", "group_id", filters.group_ids, "group", filters.group_match, params))
        if filters.home_group_ids is not None:
            # The home page shows the materials of the groups picked in Settings;
            # an empty selection means an empty home page.
            if not filters.home_group_ids:
                clauses.append("1 = 0")
            else:
                clauses.extend(_link_clauses("media_groups", "group_id", filters.home_group_ids, "home", "any", params))
        if filters.tag_ids:
            clauses.extend(_link_clauses("media_tags", "tag_id", filters.tag_ids, "tag", filters.tag_match, params))
        if filters.no_group_only:
            # Materials the user never put into a group. Without this listing they
            # would be reachable nowhere: the home page is curated by group, and the
            # Groups page lists groups, not materials.
            clauses.append("NOT EXISTS (SELECT 1 FROM media_groups mg WHERE mg.media_id = m.id)")

        search = filters.search.strip()
        if search:
            params["like"] = f"%{_escape_like(search)}%"
            pieces = ["m.title LIKE @like ESCAPE '\\'", "m.prompt LIKE @like ESCAPE '\\'",
                      "m.negative_prompt LIKE @like ESCAPE '\\'", "m.description LIKE @like ESCAPE '\\'",
                      "m.model_name LIKE @like ESCAPE '\\'"]
            if self.fts_available:
                expression = build_fts_expression(search)
                if expression:
                    params["fts"] = expression
                    pieces.insert(0, "m.id IN (SELECT rowid FROM media_search WHERE media_search MATCH @fts)")
            pieces.append(
                "EXISTS (SELECT 1 FROM media_tags mt JOIN tags t ON t.id = mt.tag_id "
                f"WHERE mt.media_id = m.id AND t.name LIKE @like ESCAPE '\\')"
            )
            pieces.append(
                "EXISTS (SELECT 1 FROM media_groups mg JOIN groups g ON g.id = mg.group_id "
                f"WHERE mg.media_id = m.id AND g.name LIKE @like ESCAPE '\\')"
            )
            clauses.append("(" + " OR ".join(pieces) + ")")

        return clauses, params

    def _sql(self, columns: str, clauses: list[str], params: dict) -> tuple[str, dict]:
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        return f"SELECT {columns} FROM media_items m{where}", params

    # ------------------------------------------------------------------ fetch
    def fetch(self, limit: int, offset: int) -> Page:
        clauses, params = self.where()
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        order = SORTS.get(self.filters.sort, SORTS["created_desc"])
        rows = self.db.query(
            f"SELECT m.* FROM media_items m{where} ORDER BY {order} LIMIT @limit OFFSET @offset",
            {**params, "limit": limit, "offset": offset},
        )
        total_row = self.db.query_one(f"SELECT COUNT(*) FROM media_items m{where}", params)
        return Page(rows=rows, total=int(total_row[0]) if total_row else 0, limit=limit, offset=offset)

    def ids(self) -> list[int]:
        clauses, params = self.where()
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        return [row["id"] for row in self.db.query(f"SELECT m.id FROM media_items m{where} ORDER BY m.id", params)]


def _escape_like(value: str) -> str:
    return value.replace(LIKE_ESCAPE, LIKE_ESCAPE * 2).replace("%", LIKE_ESCAPE + "%").replace("_", LIKE_ESCAPE + "_")


def _link_clauses(
    link_table: str,
    column: str,
    ids: list[int],
    prefix: str,
    match: str,
    params: dict[str, object],
) -> list[str]:
    """``any`` = at least one of the ids (union), ``all`` = every id (intersection)."""
    params.update({f"{prefix}{index}": value for index, value in enumerate(ids)})
    if match == "all":
        return [
            f"EXISTS (SELECT 1 FROM {link_table} l WHERE l.media_id = m.id AND l.{column} = @{prefix}{index})"
            for index in range(len(ids))
        ]
    placeholders = ",".join(f"@{prefix}{index}" for index in range(len(ids)))
    return [f"EXISTS (SELECT 1 FROM {link_table} l WHERE l.media_id = m.id AND l.{column} IN ({placeholders}))"]


# ------------------------------------------------------------------ aggregates
def relations_for(db, ids: list[int]) -> dict[int, dict]:
    """Batch load groups/tags for a page of items (avoids N+1 queries)."""
    if not ids:
        return {}
    placeholders = ",".join("?" * len(ids))
    result: dict[int, dict] = {item_id: {"groups": [], "tags": []} for item_id in ids}
    for row in db.query(
        f"""
        SELECT mg.media_id AS media_id, g.id AS id, g.name AS name
        FROM media_groups mg JOIN groups g ON g.id = mg.group_id
        WHERE mg.media_id IN ({placeholders})
        ORDER BY g.name COLLATE NOCASE
        """,
        tuple(ids),
    ):
        result[row["media_id"]]["groups"].append({"id": row["id"], "name": row["name"]})
    for row in db.query(
        f"""
        SELECT mt.media_id AS media_id, t.id AS id, t.name AS name
        FROM media_tags mt JOIN tags t ON t.id = mt.tag_id
        WHERE mt.media_id IN ({placeholders})
        ORDER BY t.name COLLATE NOCASE
        """,
        tuple(ids),
    ):
        result[row["media_id"]]["tags"].append({"id": row["id"], "name": row["name"]})
    return result


def item_relations(db, media_id: int) -> tuple[list[dict], list[dict]]:
    groups = [
        {"id": row["id"], "name": row["name"]}
        for row in db.query(
            "SELECT g.id, g.name FROM media_groups mg JOIN groups g ON g.id = mg.group_id "
            "WHERE mg.media_id = ? ORDER BY g.name COLLATE NOCASE",
            (media_id,),
        )
    ]
    tags = [
        {"id": row["id"], "name": row["name"]}
        for row in db.query(
            "SELECT t.id, t.name FROM media_tags mt JOIN tags t ON t.id = mt.tag_id "
            "WHERE mt.media_id = ? ORDER BY t.name COLLATE NOCASE",
            (media_id,),
        )
    ]
    return groups, tags


GROUP_SORTS = {
    "name": "g.name COLLATE NOCASE ASC",
    "created_desc": "g.created_at DESC, g.id DESC",
    "created_asc": "g.created_at ASC, g.id ASC",
    "items_desc": "item_count DESC, g.name COLLATE NOCASE ASC",
}

TAG_SORTS = {
    "name": "t.name COLLATE NOCASE ASC",
    "popular": "count DESC, t.name COLLATE NOCASE ASC",
    "created_desc": "t.created_at DESC, t.id DESC",
}

_GROUP_SELECT = """
    SELECT g.id, g.name, g.description, g.show_on_home, g.created_at, g.updated_at,
           COALESCE(g.cover_media_id, (
               SELECT mg.media_id FROM media_groups mg JOIN media_items mi ON mi.id = mg.media_id
               WHERE mg.group_id = g.id ORDER BY mi.created_at DESC, mi.id DESC LIMIT 1
           )) AS cover_media_id,
           (SELECT COUNT(*) FROM media_groups mg WHERE mg.group_id = g.id) AS item_count
    FROM groups g
"""


def visible_group_ids(db) -> list[int]:
    """Groups the home feed is limited to (Settings → Home page)."""
    return [int(row["id"]) for row in db.query("SELECT id FROM groups WHERE show_on_home = 1 ORDER BY id")]


def group_list(db, limit: int = 200, offset: int = 0, *, search: str = "", sort: str = "name") -> tuple[list[dict], int]:
    clauses: list[str] = []
    params: dict[str, object] = {}
    if search.strip():
        clauses.append("(g.name LIKE @like ESCAPE '\\' OR g.description LIKE @like ESCAPE '\\')")
        params["like"] = f"%{_escape_like(search.strip())}%"
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    total_row = db.query_one(f"SELECT COUNT(*) FROM groups g{where}", params)
    order = GROUP_SORTS.get(sort, GROUP_SORTS["name"])
    rows = db.query(f"{_GROUP_SELECT}{where} ORDER BY {order} LIMIT @limit OFFSET @offset", {**params, "limit": limit, "offset": offset})
    groups = [dict(row) for row in rows]
    _attach_covers(db, groups)
    return groups, int(total_row[0]) if total_row else 0


def group_row(db, group_id: int) -> dict | None:
    row = db.query_one(f"{_GROUP_SELECT} WHERE g.id = ?", (group_id,))
    if row is None:
        return None
    group = dict(row)
    _attach_covers(db, [group])
    return group


def _attach_covers(db, groups: list[dict]) -> None:
    """Resolve cover thumbnails in one query instead of one per group."""
    ids = sorted({group["cover_media_id"] for group in groups if group["cover_media_id"]})
    thumbs: dict[int, str] = {}
    if ids:
        placeholders = ",".join("?" * len(ids))
        for row in db.query(f"SELECT id, thumb_path, updated_at FROM media_items WHERE id IN ({placeholders})", tuple(ids)):
            if row["thumb_path"]:
                thumbs[row["id"]] = f"/api/items/{row['id']}/thumb?v={row['updated_at']}"
    for group in groups:
        group["cover_thumb_url"] = thumbs.get(group["cover_media_id"])


def tag_list(
    db,
    limit: int = 200,
    offset: int = 0,
    *,
    search: str = "",
    sort: str = "popular",
    with_counts: bool = True,
) -> tuple[list[dict], int]:
    clauses: list[str] = []
    params: dict[str, object] = {}
    if search.strip():
        clauses.append("t.name LIKE @like ESCAPE '\\'")
        params["like"] = f"%{_escape_like(search.strip())}%"
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    total_row = db.query_one(f"SELECT COUNT(*) FROM tags t{where}", params)
    if with_counts:
        sql = f"""
            SELECT t.id, t.name, t.created_at, COUNT(mt.media_id) AS count
            FROM tags t LEFT JOIN media_tags mt ON mt.tag_id = t.id
            {where} GROUP BY t.id ORDER BY {TAG_SORTS.get(sort, TAG_SORTS['popular'])} LIMIT @limit OFFSET @offset
        """
    else:
        sql = f"""
            SELECT t.id, t.name, t.created_at, 0 AS count FROM tags t
            {where} ORDER BY {TAG_SORTS.get(sort, TAG_SORTS['name'])} LIMIT @limit OFFSET @offset
        """
    rows = db.query(sql, {**params, "limit": limit, "offset": offset})
    tags = [
        {"id": row["id"], "name": row["name"], "created_at": row["created_at"], "count": row["count"]} for row in rows
    ]
    return tags, int(total_row[0]) if total_row else 0


def tag_row(db, tag_id: int) -> dict | None:
    return db.query_one(
        "SELECT t.id, t.name, t.created_at, (SELECT COUNT(*) FROM media_tags mt WHERE mt.tag_id = t.id) AS count "
        "FROM tags t WHERE t.id = ?",
        (tag_id,),
    )


def model_names(db) -> list[dict]:
    return [
        {"name": row["model_name"], "count": row["count"]}
        for row in db.query(
            "SELECT model_name, COUNT(*) AS count FROM media_items WHERE model_name <> '' "
            "GROUP BY model_name ORDER BY count DESC, model_name COLLATE NOCASE"
        )
    ]
