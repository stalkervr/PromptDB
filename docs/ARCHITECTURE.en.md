# PromptDB architecture

[Русский](ARCHITECTURE.md) · **English**

## 1. Process model

One process, one acceptor thread + a pool of worker threads (`ThreadingHTTPServer` from the
stdlib). No external services: the database is a SQLite file, the files are a local folder.

```
Browser (ES modules, no bundler)
   │ JSON API · HTTP Basic + session cookie · Range for video/files
   ▼
backend/app/web      server, router, request/response, multipart, static serving
backend/app/api      items · groups · tags · uploads · system · media_files · backups · library
backend/app/queries  SQL: search, filters, sorting, pagination
backend/app/media    file storage, thumbnails, metadata, upload, video
backend/app/db.py    connections, pragmas, migrations, settings
backend/app/backups.py SQLite snapshot → tar.gz, retention, schedule, rollback
backend/app/auth.py  HTTP Basic, scrypt, session tokens
backend/app/config.py environment variables
   ▼
data/  (one volume)
   library.db · originals/<xx>/<id>.<ext> · thumbs/<xx>/<id>.webp
   previews/<xx>/<id>.jpg · uploads/ (temporary files)
```

Dependencies point inwards only: `api → queries|media → db|config`. The `api` layer knows
neither about paths on disk nor about HTTP parsing.

Every endpoint handler has one signature: `handler(app, request, params)`, where `app` is the
aggregate (`config`, `db`, `auth`, `sessions`, `storage`, `uploads`, `router`,
`setting_int`, `is_authenticated`, `require_auth`), `request` is the parsed request, `params`
are the router's path parameters. That keeps the API modules thin and identical, and the tests
run the production handler without a network.

## 2. Handling a request

1. `PromptDBHandler` reads the request line, the headers, the body (with a hard
   `Content-Length` limit and a check for a truncated body).
2. The common security headers (`CSP`, `nosniff`, `SAMEORIGIN`, `no-referrer`,
   `Cache-Control: no-store`) are attached to the response centrally.
3. The middleware chain: the CSRF check for mutations (`X-Requested-With`, otherwise `403`),
   authentication (Basic **or** a cookie session), then `router.match(method, path)`.
4. The public paths are `/api/health` and `/api/session`; `POST /api/login` is deliberately
   protected by Basic and only exchanges credentials for a cookie session.
5. Errors are exceptions from `app/errors.py`, serialized into
   `{"error": {"code": ..., "message": ...}}`.

The codes: `400 bad_request`, `403 forbidden`, `401 unauthorized`, `404 not_found`,
`405 method_not_allowed`, `409 conflict`, `413 payload_too_large`,
`415 unsupported_media_type`, `422 validation_error`, `500 internal_error`.

## 3. The database

SQLite in WAL, `foreign_keys = ON`, `busy_timeout = 30 s`, `synchronous = NORMAL`, a 20 MB
cache. One connection is opened per application; migrations are numbered `.sql` files from
`backend/migrations` with a `schema_migrations` table (idempotent).

| Table | Purpose |
|---|---|
| `media_items` | the material: path, type, mime, dimensions, duration, prompt, negative, model, seed, sampler, steps, cfg, `extra_parameters` (JSON), favorite, timestamps |
| `groups`, `tags` | entities with unique `NOCASE` names; a group has `show_on_home` — whether it is visible on the home page |
| `media_groups`, `media_tags` | M:N links with `ON DELETE CASCADE` |
| `app_settings` | key-value: the thumbnail and feed sizes, overriding env |
| `app_config` | the instance settings chosen by the initial setup window: `auth_enabled`, `host`, `port`, `data_dir`, when the window was answered |
| `users` | the library's single account: name and scrypt password hash |
| `auth_sessions` | cookie session tokens with a lifetime |
| `media_search` | a virtual FTS5 table (`content='media_items'`, `content_rowid='id'`) |
| `schema_migrations` | the applied migrations |

The indexes cover the typical sorts (`created_at DESC`, `updated_at DESC`,
`title COLLATE NOCASE`), the filters (`media_type`, `is_favorite`, `model_name COLLATE
NOCASE`, `prompt`) and the links (`group_id`, `tag_id`). The triggers
`media_items_fts_ai/ad/au` keep the FTS index in sync.

Search: the query first tries FTS5 (`MATCH` with correct escaping); without FTS5 or on a
syntax error, the `LIKE` branch with `%` and `_` escaped through `ESCAPE`. Search is
case-insensitive and works for non-Latin text (unicode61). `GET /api/health` reports which
engine is active (`fts5` / `like`).

Timestamps are stored in UTC with millisecond precision — otherwise "Recently edited" and the
thumbnail cache key (`?v=<updated_at>`) lose their order inside a single second.

The home page is curated by a list of groups rather than a list of materials: the flag lives
in `groups.show_on_home`, so a new material of a ticked group reaches the home page on its
own, without editing settings. Migration `0004_home_groups.sql` adds the column and seeds
`Persons` / `Environment` / `Style` with the flag `1` (`INSERT OR IGNORE` + `UPDATE`, so an
existing group with that name is not duplicated and becomes visible too). The filter is built
by one `_link_clauses("media_groups", …)`: an empty set of groups gives `1 = 0`, that is an
empty home page, while `None` (an explicit `?group=`, a group/tag feed, `?home=all`) means the
whole library. The settings write the flag inside a single transaction.

## 4. The file storage

Paths are stored in the database **relative** to the root of their own kind
(`thumbs/2a/1042.webp`), so the data folder can be moved or restored whole, and individual
kinds can be moved to another disk. The folder is split into 256 subfolders by
`media_id & 0xFF` — otherwise tens of thousands of files sit in one directory.

- `MediaStorage.allocate()` is the path for writing, `absolute()` the safe read (it drops
  anything that leaves the root of the kind, i.e. path traversal).
- Uploading and creating an item are two steps: the file lands in `uploads/`, then it is moved
  atomically into `originals/` together with generating the thumbnail. Orphaned uploads older
  than 6 hours are deleted at start (`cleanup_uploads`).
- In `uploads/` the file sits under an internal id, so the name from the client is written
  next to it in a side file `<upload_id>.name` — `revalidate()` takes `file_name` from it when
  the item is created. The side file is deleted along with the upload (`discard`, TTL).
- Thumbnails: Pillow, WEBP by default; if the codec is missing, a writable codec is chosen
  from the available ones (`PNG` → `JPEG`), the degradation is invisible to the client.
- Video: `ffprobe` reads the dimensions and duration, `ffmpeg` makes the preview frame.
  Without those binaries there is no preview frame, but the feed draws the first frame itself:
  `feed.js` attaches a `muted <video>` with `#t=0.1`, and the serving supports `Range`.
- `app/media/workflow.py` extracts the ComfyUI graph (`workflow`, or `prompt` when there is no
  workflow) from PNG text chunks or from video container metadata. The atoms of MP4/MOV are
  read by `app/media/containers.py` — the same layer `videos.probe` relies on without
  `ffprobe`, so the graph is available on a host without ffmpeg as well. Tag names live in
  `keys` while the values in `ilst` reference them by index, so the two halves have to be
  glued by hand.
- `app/media/metadata.py` assembles the generation hints from what the file says about its own
  run, and every source fills only empty fields — in ascending order of trust: the A1111 text
  (`parameters`) → the ComfyUI graph → the custom node block. For video the same texts sit in
  the container tags, so clips get hints too.
- `app/media/graph.py` parses both graph shapes. It looks for a node with `positive` /
  `negative` inputs (the sampler) and the text coming into it; a widget of a node whose input
  is connected by a link is not read at all — those are leftovers of a previous run. If the
  sampler lives inside a subgraph, the text is taken from the instance node's widgets through
  the definition pins (`positive_prompt` → `value`). A prompt assembled during the run (an
  LLM node higher up in the graph) is not written into the file: the field stays empty
  instead, and the custom node block fills it in.
- The `comfy_metadata` block is written by the user's save node: a walk over key names at any
  depth (`text_encoder.positive` → prompt, `sampler.cfg` → CFG), everything else goes into
  `extra_parameters` under its own path.
- `app/media/derive.py` rebuilds missing derived files (`previews` in the CLI): it helps when
  Pillow or `ffmpeg` appeared after the files were uploaded.
- Files are served from the database, not from a path in the request:
  `/api/items/{id}/file|thumb|preview`.
- Clearing the library (`POST /api/library/clear`) takes the material's original, thumbnail
  and preview, and a full clear also empties `uploads/`: the freed space is visible in the
  storage counter right away. The groups and tags themselves stay.
  `HEAD` and `Range` (206) are supported for streaming video playback.
  `/api/items/{id}/workflow` is the exception: it is not a file on disk but a text read from
  the original on request and served as `application/json` (ETag + `must-revalidate`), so it
  cannot drift away from the file.
- Only env says where to look at start, while where the library actually lies is the
  `data_dir` row in `app_config` and the pointer file `.library-location` next to the database
  that was found (`setup.startup_config()` reads it before opening the database). That is why
  the initial setup window can move the library to another disk, and the next command —
  `serve`, `stats`, `previews` — opens exactly that one.

## 5. Authentication

The account lives inside the library: the `users` table (one row — the library is
single-user) and the `auth_enabled` row in `app_config`. The initial setup window fills them
([DEPLOYMENT.en.md](DEPLOYMENT.en.md)), so neither a restart nor a recreated container
changes the login.

After that it is as it was: HTTP Basic (the name from `users` + the password,
`PROMPTDB_USERNAME` remains a suggestion for the window) and signing into the interface
through `POST /api/login`, which issues the `promptdb_session` cookie (HttpOnly,
SameSite=Strict, 30 days, `Secure` when `PROMPTDB_COOKIE_SECURE=true`). The cookie is needed
because `<img>` and `<video>` will not send a Basic header: without a session the thumbnails in
the feed would be unauthorized. The hash is compared with `hmac.compare_digest`, the hash
itself is `hashlib.scrypt`, and the password has neither a minimum length nor composition
requirements (only a 512-character ceiling: beyond that the Basic header does not fit).

The variables `PROMPTDB_PASSWORD_HASH` / `PROMPTDB_PASSWORD` are the scripted-start path: they
become a `users` row once, at start, and only while there is no user yet. A saved account
always matters more than the variables, otherwise a restart would bring back a password the
owner had already changed in the interface. A forgotten password is rewritten by
`./start.py reset-password`. While `users` is empty the instance waits for the window's
answer: every endpoint except `/api/health`, `/api/session` and `/api/setup` answers
`409 setup_required`, and the frontend shows that window instead of the feed.

## 6. The frontend

Vanilla JS, ES modules, no bundler and no dependencies; the CSS is one file.

| Module | Responsibility |
|---|---|
| `api.js` | a fetch wrapper: the CSRF header, one place for error handling |
| `bus.js`, `state.js`, `dom.js` | events, the filter/feed state, building the DOM |
| `router.js` | hash routes: `#/`, `#/favorites`, `#/groups[/{id}\|none]`, `#/tags[/{id}]`, `#/items/{id}`, `#/settings` |
| `feed.js` | masonry columns, IntersectionObserver, infinite scroll, filters |
| `viewer.js` | the viewer modal: copying the prompt, metadata, edits, deleting, groups/tags |
| `upload.js` | dropzone, the file queue, prefill from metadata (the values stay with their own file), publishing |
| `panels.js` | the groups and tags panels, covers, tag merges, settings, the server card |
| `theme.js`, `toast.js`, `modal.js`, `main.js` | themes, notifications, modals, routing and assembly |

The frame is a grid of three rows (`topbar` / `main` / `footer`), with a menu rail on the left
running the full height: every entry is an icon in a tile (`--rail-tile`, `--rail-radius`), the
open section only gets a lighter icon colour (the tile is not filled in), the labels are never
removed from the markup (they are the accessible link names) and reappear in a wide drawer on
screens 900px and wider. The rail has neither a logo nor a title: Home is the first element.
What scrolls is not the feed panel itself but the `.main-scroll` nested inside it: the panel
stays in place, and it gets a shading layer (below) that cannot live inside a scrolling
container.
The tile size is set by the grid, not by the preview file: the feed divides its width into
`floor(width / --column-target)` columns (no more than `--max-columns`), and a card takes a
whole column — so `--column-target` is the tile width. The `thumbnail_max_edge` setting only
changes the resolution of the generated WebP.

The home page feed is limited to the groups ticked in the settings: `feed.js` knows nothing
about that, the limit is on the `/api/items` side, and the "Home page" card in `panels.js`
simply builds a list of checkboxes and saves it through `api.saveSettings({home_group_ids})`,
then asks the feed to reload.
Favorites (`#/favorites`) pass `home=all`: it is a separate showcase, and materials of hidden
groups have to stay reachable there and on the groups page. The asymmetry of curation is
closed by the "No group" tile on the groups page (`#/groups/none`, `?no_group=1`): a material
without a group lands on no group page, so without such an entry it would become unreachable;
the `ungrouped` counter in `/api/stats` says how many there are, and the same number stands on
the tile. An empty feed caused by curation differs from an empty library: an empty set of
ticked groups offers to open the settings, not to "add the first material".

The dialogs are built like the page: `.modal`, `.login` and `.viewer` are a wall of the
`--rail-bg` color with an `--panel-radius` rounding (the viewer uses `--viewer-radius`), and
all the content lies on nested cards rounded with `--dialog-inner-radius` and inset
`--dialog-frame` from the edge. The frame is the container's background, not a `box-shadow`: a
shadow leaves the content's corners square, and a header row painted with the wall color shows
a strip of card color where it crosses the frame. That is why each dialog's content is
assembled into one block — `.modal-body` (in windows with a list, `.modal-scroll`) — while
`.modal-head` and `.modal-actions` stay part of the wall: the "top bar" and the "basement" (in
the login card, its own `h2` plays the role of the header). The viewer trims both panes with
one number, `--viewer-frame` (20px): it sets both the wall's margins and the groove between the
scene and the column (the grid `gap`), so the picture and the parameter card stand at the same
distance from the top, the right side and the bottom of the window, and the column itself has
no margins of its own. The window's rounding is `--viewer-radius` (`--viewer-frame` +
`--dialog-inner-radius`) so that the wall's outer corner and the card's inner corner stay
concentric. On the right the column itself acts as the wall, its heading runs directly on the
wall (the text is shifted by the frame width plus the card's margin), and the parameters are a
card inside it, which is why the parameter block's corners are rounded. No thin border lines
are left inside the dialogs: the divider by the Additional block is a strip of wall color. The
darkening under a dialog is a separate token `--scrim`, not `--overlay`: the latter stays the
surface of badges and the scene panel.

The color of the framing panels (the rail, the top bar, the footer and the narrow stripe on
the right) is set by the theme through `--rail-*`: in the light theme it is a light gray
`#e6e9ee` — one tone darker than the feed's `#f4f5f7`; in the dark one it is nearly black
`#0b0d10`, one tone darker than the feed's `#1c2027`. The panels have no border lines, but a
single tone step (no less than 1.1 in relative luminance: 1.12 in the light theme, 1.19 in the
dark one — a test checks this) is not enough for the edge, so the depth comes from a shadow
ring inside the feed panel itself: `.main::after` — a layer above the cards with
`box-shadow: inset 0 0 var(--shade-blur) var(--shade-spread) var(--shade)`, repeated with the
panel's corner rounding. This is one ring, not a shadow of each panel: panel shadows inevitably
fall onto the neighbouring panel at the joint and read as a boundary between the rail and the
top bar. The ring lies above the cards (a z-index higher than `.card:hover`), so a tile
visibly slides under the frame. The mobile drawer has its own shadow (`--shadow-strong`),
because it lies on top of the page.
The fields and the pressed chips at the top use `--rail-field` and `--rail-brand`, and the
`color-scheme` of dropdowns comes from `--rail-scheme`.
Mockups and screenshots of the visual references are not part of the repository — every
decision above is described in words and in variable values.

Rules made mandatory by the CSP (`style-src 'self'`, no `'unsafe-inline'`): no `style=""`
attributes in the markup — dynamic sizes are set through the CSSOM; text is rendered only
through `textContent`, so user text cannot become HTML. The icons are one SVG sprite in
`index.html`.

Static assets are served with an `ETag` and `Cache-Control: no-cache` for CSS/JS (revalidate →
updates apply immediately) and `max-age=300` for images.

## 7. Degradation and failures

| Condition | Behavior |
|---|---|
| SQLite without FTS5 | search through `LIKE`, `search_engine: "like"` in `/api/health` |
| Pillow not installed | image uploads work, but no thumbnail and no dimensions are created (`has_thumb: false`, the feed shows the original) |
| No WEBP codec | thumbnails in PNG/JPEG |
| No `ffmpeg`/`ffprobe` | video metadata may not be read; instead of a preview frame the feed uses the first frame the browser draws itself, and after installing `ffmpeg` run `python3 -m app previews` |
| A file on disk is lost | 404 on serving, a line in the log; the database is not silently "repaired" |
| An interrupted upload | the file stays in `uploads/` and is removed by the TTL or by `DELETE /api/uploads/{id}` |

## 8. Tests as part of the architecture

`backend/tests/support.py` builds a `PromptDBHandler.__new__` and feeds it raw request bytes
in `rfile`, taking the answer from `wfile`. No port is opened (sockets are unavailable in the
sandbox), but request parsing, routing, middleware, authentication, framing and keep-alive are
all checked. Separate suites: the edges of search and pagination, upload limits and `413`, a
full end-to-end pass, the deploy scripts (they really run), the contracts of the frontend
assets, the curation of the home page, clearing the library, and upgrading the database from an
older schema (migration 0004 is run against an existing database).
