# JSON API

[Русский](API.md) · **English**

Every endpoint lives under `/api`. The format is JSON in UTF-8; responses contain no HTML.
The examples below assume `http://127.0.0.1:8765`.

## Ground rules

**Authentication.** Two equal ways:

- HTTP Basic: `PROMPTDB_USERNAME` + password (what scripts and `curl` need).
- The `promptdb_session` cookie — issued by `POST /api/login`; required for `<img>`/`<video>`
  in a browser, which cannot send a Basic header.

`AUTH_ENABLED=false` — authentication is required nowhere.

**CSRF.** Every mutation (`POST`, `PUT`, `PATCH`, `DELETE`) under `/api` and `/media`
requires the `X-Requested-With` header (any value). Without it — `403 forbidden`.

**Errors.** One shape:

```json
{"error": {"code": "validation_error", "message": "steps must be an integer"}}
```

| Code | HTTP | When |
|---|---|---|
| `bad_request` | 400 | a malformed request, broken multipart, an invalid `limit`/`sort` |
| `forbidden` | 403 | a mutation without the `X-Requested-With` header |
| `unauthorized` | 401 | missing or wrong credentials |
| `not_found` | 404 | no item, group, tag, upload, or file on disk |
| `method_not_allowed` | 405 | the path exists, the method does not |
| `conflict` | 409 | a duplicate group/tag name |
| `payload_too_large` | 413 | the file is larger than `PROMPTDB_MAX_UPLOAD_MB`, the body larger than the limit |
| `unsupported_media_type` | 415 | a format outside the allowlist |
| `validation_error` | 422 | the fields fail validation |

**Pagination.** One `limit`/`offset` pair and a response carrying `total`, `has_more`.
The feed `limit` is 1…500 (the default comes from the settings), `offset` up to
1,000,000,000; past the end you get an empty `items` with a correct `200`.

## Service endpoints

| Method | Purpose |
|---|---|
| `GET /api/health` | `{status, version, time, search_engine}` — public, used by the healthcheck |

Only `/api/health` and `/api/session` are public; everything else under `/api` requires
authentication.
While the instance is not configured (no row in `users`), the rules are different: only
`/api/health`, `/api/session` and `/api/setup` are reachable, the rest answer
`409 setup_required`.
| `GET /api/session` | `{authenticated, auth_enabled, username}` — public |
| `GET /api/setup` | `{setup_required, version, suggestions}` — public; `suggestions` are the current values the initial setup window starts from, plus `writable_roots` (the folders this process can write into) and `fixed_folders` (the folders are set by the layout, the window does not ask for them) |
| `POST /api/setup` | the window's answers: `{username, password, password_confirm, auth_enabled, data_dir, backup_dir, backup_auto_enabled, backup_time, backup_keep, items_per_page, thumbnail_max_edge, host, port}` → the saved values plus `moved` and `listen.restart_required`. Public only while the instance is unconfigured; afterwards — `409` |
| `POST /api/login` | `{username, password}` → `{authenticated, username, cookie: true}` + `Set-Cookie`. It requires Basic credentials in the header: the endpoint turns Basic into a cookie session |
| `POST /api/logout` | resets the cookie |
| `GET /api/stats` | counters (including `ungrouped` — materials without a group) and storage size |
| `GET /api/settings` | the effective settings, including `home_group_ids` |
| `PUT /api/settings` | changes `thumbnail_max_edge` (64–2048), `items_per_page` (1–500) and `home_group_ids` (the list of group ids visible on the home page; `[]` — the home page is empty) |
| `GET /api/backups` | the copy folder, the retention settings, when the next automatic copy is due |
| `POST /api/backups` | a copy now; an optional body `{dir, keep}` → `201` |
| `PUT /api/backups/settings` | `{dir, keep, auto_enabled, auto_time}` — at least one field |
| `POST /api/backups/restore` | `{"name": "…"}` — the live library is replaced by the copy |
| `GET /api/backups/{name}/download` | the archive itself, `application/gzip` |
| `DELETE /api/backups/{name}` | delete the archive without touching the library |
| `POST /api/library/clear` | delete the materials wholesale or those of chosen groups → `{removed, kept, backup}` |

Values saved through `PUT /api/settings` are stored in the database and take priority over
environment variables. `home_group_ids` is not a numeric setting but the way groups are
viewed: `PUT` sets the `show_on_home` flag on the listed groups and clears it on the rest.
An unknown id, or something that is not a list — `422`; validation runs before writing, so a
rejected request changes neither the numbers nor any group.

`POST /api/setup` validates every field before the first write — a typo in the last one does
not leave the first twelve saved. The password has neither a minimum length nor composition
requirements (the ceiling is 512 characters — beyond that it no longer fits into a Basic
header). `data_dir` moves the library to another disk only while it is empty, which is why
the window is offered at the very first run; `host` and `port` apply after a restart.

`data_dir` and `backup_dir` are optional: without them the current ones stay. When the layout
declared the folders fixed (`PROMPTDB_FIXED_FOLDERS`, and inside a container they are the
mounted folders anyway), an answer that tries to move one of them gets `422` naming where to
change it: in the `x-folders:` block inside `docker-compose.yml`, or through
`PROMPTDB_DATA_DIR` / `PROMPTDB_BACKUP_DIR` on the host.

`GET /api/stats`:

```json
{"items": 1284, "images": 1200, "videos": 84, "favorites": 61, "with_prompt": 1198,
 "groups": 12, "tags": 340, "ungrouped": 7,
 "storage": {"total_bytes": 4123456789,
             "kinds": {"originals": {"files": 1284, "bytes": 3900000000},
                       "thumbs": {"files": 1284, "bytes": 120000000},
                       "previews": {"files": 84, "bytes": 21000000},
                       "uploads": {"files": 0, "bytes": 0}},
             "database_bytes": 1048576}}
```

## Backups

A copy is a single `promptdb-<UTC>.tar.gz`: `library.db`, `originals/`, `thumbs/`,
`previews/` and `manifest.json`. The format matches `scripts/backup.sh`, so the archives are
interchangeable.

```json
{"dir": "/srv/promptdb/backups", "keep": 2, "auto_enabled": true,
 "auto_time": "03:15", "next_run": "2026-11-30",
 "last": {"run": "2026-11-29T03:15:04+00:00",
          "file": "promptdb-20261129-031500Z.tar.gz", "status": "ok"},
 "max_keep": 60, "exists": true,
 "archives": [{"name": "promptdb-20261129-031500Z.tar.gz", "bytes": 1048576,
               "modified_at": "2026-11-29T03:15:04+00:00"}]}
```

- `keep` — 0…60, `0` means "keep everything"; when lowered, the surplus is deleted at once.
- `auto_time` — `HH:MM` in the server's local time, one copy per day.
- `PUT /api/backups/settings` with an empty body gives `422`; an empty `dir` does too.
- `POST /api/backups` adds `archive` and `pruned` to the response — which archives the
  retention rule deleted.
- `POST /api/backups/restore` adds `from`, `counts`, `manifest`, `kept` and `safety` — the
  archive of the live library written before the rollback. The live folder moves to
  `<data>.before-restore.<UTC>`.
- `name` — only a file name from the copy folder: a path from the request is never used, a
  foreign path gives `422`, a missing archive `404`.
- While a copy or a rollback is running, other requests give `409`.
- With authentication enabled, `restore` returns a new `Set-Cookie`: the session table came
  from the archive too.

## Clearing the library

`POST /api/library/clear` deletes materials and their files on disk. Groups and tags stay —
only what lies inside them goes, so the structure built in the settings does not have to be
rebuilt.

```json
{"all": true, "backup": true}
{"group_ids": [3, 7, "none"], "backup": true}
```

- `all: true` — the whole library; `group_ids` — a list of group ids, `"none"` meaning
  materials without a group. Neither of the two — `422`.
- A material can belong to several groups: clearing any of them deletes it.
- `backup` (`true` by default) — a safety copy of the whole library is written before the
  delete, and its name comes back in the response; it can be restored from the same page.
  `backup: false` — without a copy.
- Response: `{"removed": 12, "kept": 40, "all": false, "groups": ["Persons"],
  "no_group": false, "backup": "promptdb-20261130-041500Z.tar.gz"}`.
- A nonexistent group id — `422` (nothing is deleted), an empty selection — `422`.
- Clearing runs under the same lock as a copy or a rollback: only one of the three works at a
  time, the other requests get `409`.

## Uploading a file → creating an item

Uploading and creating are two steps, so the metadata can be shown and edited before the item
appears in the feed.

```bash
curl -u admin:secret -H 'X-Requested-With: fetch' \
     -F file=@image.png http://127.0.0.1:8765/api/uploads
```

`201` →

```json
{"upload_id": "6f2c…", "media_type": "image", "mime_type": "image/png",
 "file_size": 2048576, "width": 1024, "height": 1024, "duration": null,
 "original_name": "image.png",
 "metadata_hints": {"prompt": "a red fox in the snow", "negative_prompt": "blurry",
                    "model_name": "dreamlike-xl", "seed": "41526899484532",
                    "sampler": "DPM++ 2M Karras", "steps": 28, "cfg_scale": 7.5}}
```

`metadata_hints` is what the file tells about its own run: the A1111 text, the ComfyUI graph
(PNG chunks or the tags of a video container) and the JSON block of a custom save node. What
was read is applied to empty fields when the item is created and never overwrites what was
sent explicitly; `scheduler` and LoRA go into `extra_parameters`.

The format is decided by the magic bytes; the extension and the claimed MIME only confirm the
choice; a file that does not match its extension — `415`. Instead of multipart you can send
the file body (`Content-Type: image/png`), with the name in `?name=` or in
`Content-Disposition`.

`GET /api/uploads/{upload_id}` checks that the upload is still alive;
`DELETE /api/uploads/{upload_id}` cancels it (`204`). Unused uploads are deleted
automatically after 6 hours.

Creating the item:

```bash
curl -u admin:secret -H 'X-Requested-With: fetch' -H 'Content-Type: application/json' \
  -d '{"upload_id":"6f2c…","title":"Fox","use_metadata_hints":true,
       "tags":["animals","snow"],"groups":["Winter"],"is_favorite":true}' \
  http://127.0.0.1:8765/api/items
```

`201` → the full item object. Fields: `upload_id` (required), `title`, `description`,
`prompt`, `negative_prompt`, `model_name`, `seed`, `sampler`, `steps`, `cfg_scale`,
`extra_parameters` (an object), `is_favorite`, `use_metadata_hints` (fill in values from
`metadata_hints` when a field was not sent explicitly), `groups[]` and `tags[]` — names
**or** numeric ids; unknown names create the group/tag.

## The feed and search

`GET /api/items`

| Parameter | Values |
|---|---|
| `q` | the full-text query (FTS5, `LIKE` when FTS5 is missing); non-Latin text is supported |
| `type` | `image` \| `video` \| `all` |
| `favorite` | `1` — favorites only |
| `group`, `tag` | ids; may be repeated |
| `no_group` | `1` — only materials in no group (the "No group" page) |
| `group_match`, `tag_match` | `any` (default) \| `all` |
| `home` | `all` — do not limit the feed to the home page groups (by default it is limited) |
| `model` | an exact model name, case-insensitive |
| `has_prompt` | `1` — only with a non-empty prompt |
| `sort` | `created_desc` (default), `created_asc`, `updated_desc`, `updated_asc`, `title_asc`, `title_desc`, `id_desc` |
| `limit`, `offset` | pagination |

The response: `{items, total, limit, offset, has_more, filters}`; `filters` carries
`home_only` — `true` when the feed is limited to the home page groups.

The home page is curated: without `home=all` and without an explicit `?group=` /
`/api/groups/{id}/items` / `?no_group=1`, only the materials of groups ticked in the settings
are visible (`groups.show_on_home`). Zero groups ticked — the feed is empty. Search, the type
filter and favorites narrow that set further; in the frontend favorites open with `home=all`.

`?no_group=1` is the list of materials without a group. Curation does not limit it (by
definition such materials are in no group), and the other filters work as usual. At the SQL
level this is a `NOT EXISTS` over `media_groups`.

A feed item:

```json
{"id": 1042, "title": "Fox", "media_type": "image", "mime_type": "image/png",
 "file_size": 2048576, "width": 1024, "height": 1024, "duration": null,
 "is_favorite": true, "has_prompt": true, "model_name": "dreamlike-xl",
 "created_at": "2026-11-29T10:00:00.000+00:00", "updated_at": "2026-11-29T10:05:12.000+00:00",
 "thumb_url": "/api/items/1042/thumb?v=2026-11-29T10:05:12.000%2B00:00",
 "preview_url": null, "file_url": "/api/items/1042/file", "aspect_ratio": 1.0,
 "groups": [{"id": 3, "name": "Winter", "item_count": 12}],
 "tags": [{"id": 7, "name": "animals", "count": 40}]}
```

`?v=` is the thumbnail cache key; it changes when the item is edited.

## The item

| Method | What it does |
|---|---|
| `GET /api/items/{id}` | the full object |
| `PATCH`/`PUT /api/items/{id}` | a partial update of the same fields as on creation; `upload_id` replaces the file (an image cannot be replaced by a video) |
| `DELETE /api/items/{id}` | `204`; deletes the file, the thumbnail and the preview |
| `POST /api/items/{id}/favorite` | `{is_favorite: true\|false}` |
| `POST /api/items/{id}/groups` · `DELETE /api/items/{id}/groups/{group_id}` | group links |
| `POST /api/items/{id}/tags` · `DELETE /api/items/{id}/tags/{tag_id}` | tag links |

The detail adds `description`, `prompt`, `negative_prompt`, `seed`, `sampler`, `steps`,
`cfg_scale`, `file_name`, `extra_parameters` (an object or `null`), `has_thumb`,
`has_preview` and `workflow` — `{kind: "workflow"|"prompt", bytes: N}` or `null`.
`file_name` is the name the file was uploaded with; for older records where it was not saved
it is empty (the internal id of the temporary storage is never exposed). The graph itself is
not put into the detail: it weighs hundreds of kilobytes and is needed only when the user
presses "copy" or "download".

## Files

| Path | Note |
|---|---|
| `GET`/`HEAD /api/items/{id}/file` | the original; `?download=1` — `Content-Disposition: attachment` |
| `GET /api/items/{id}/thumb` | the thumbnail; `Cache-Control: public, max-age=31536000, immutable` |
| `GET /api/items/{id}/preview` | the video preview frame |
| `GET`/`HEAD /api/items/{id}/workflow` | the ComfyUI graph taken from the original, as `application/json`; `?download=1` — an attachment named `<name>-workflow.json`; `404` if the file does not contain one |

The path on disk comes from the database row, so path traversal is structurally impossible.
`ETag`/`If-None-Match` (`304`), `Accept-Ranges: bytes` and `Range` → `206` are supported (for
`bytes=0-` a `200` is returned, a bad range — `416`).

## Groups

| Method | What it does |
|---|---|
| `GET /api/groups` | `?limit&offset&sort=name\|items_desc\|created_desc\|created_asc&q` → `{groups, total, limit, offset}` |
| `POST /api/groups` | `{name, description?, cover_media_id?}` → `201`; a duplicate name — `409` |
| `GET /api/groups/{id}` | the group row |
| `PATCH`/`PUT /api/groups/{id}` | `{name?, description?, cover_media_id? \| null}` — the cover |
| `DELETE /api/groups/{id}` | `204`; the materials are **not** deleted |
| `GET /api/groups/{id}/items` | the group feed with the same filters and pagination as `/api/items` |

A group row: `{id, name, description, show_on_home, cover_media_id, cover_thumb_url,
item_count, created_at, updated_at}`. `show_on_home` says whether the group takes part in the
home page feed; new groups have the flag `0`, and only the settings change it.

## Tags

| Method | What it does |
|---|---|
| `GET /api/tags` | `?limit&sort=popular\|name\|created_desc&q` → `{tags, total}` |
| `GET /api/tags/popular` | `{tags}` — the most used tags (`?limit=40&q=`) |
| `POST /api/tags` | `{name}` → `201` |
| `GET /api/tags/{id}` | `{id, name, created_at, count}` |
| `PATCH`/`PUT /api/tags/{id}` | `{name}` — a rename; a match with an existing tag (case-insensitive) **merges** the tags, the original spelling stays. `{merge_into: <id>}` — an explicit merge |
| `DELETE /api/tags/{id}` | `204`; the materials lose the tag |
| `GET /api/tags/{id}/items` | the feed of materials carrying the tag |

## Example: uploading a video with Range playback

```bash
curl -u admin:secret -H 'X-Requested-With: fetch' -F file=@clip.mp4 \
  http://127.0.0.1:8765/api/uploads
# → media_type: "video", duration, width/height from ffprobe
curl -u admin:secret -H 'X-Requested-With: fetch' -H 'Content-Type: application/json' \
  -d '{"upload_id":"…","title":"Clip"}' http://127.0.0.1:8765/api/items
curl -u admin:secret -H 'Range: bytes=0-1023' \
  -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8765/api/items/1043/file
# 206
```
