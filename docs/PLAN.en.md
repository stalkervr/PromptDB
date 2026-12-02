# Development plan — AI Prompt Library

[Русский](PLAN.md) · **English**

This document records the chosen stack, the architecture and the staged plan for
implementing the `PROMPT_LIBRARY_SPEC.md` specification. Every stage ends with a commit.

## 1. Choosing the technology stack

The criteria from the specification (§11): a simple self-hosted deployment with one
`docker compose up -d`, reliable storage, performance at 10,000+ images, an easy backup, no
external clouds and no mandatory external APIs, room to grow.

| Layer | Decision | Why |
|---|---|---|
| Backend | Python 3.12+ (stdlib: `http.server`, `sqlite3`, `hashlib`, `mimetypes`) | One monolithic process, zero runtime dependencies → the smallest attack surface, instant start, simple image updates |
| Images | Pillow (the only external dependency) | A mature library: JPG/PNG/WEBP/GIF/AVIF, thumbnail generation |
| Video | `ffmpeg` / `ffprobe` (tools in the image) | Metadata and the preview frame; without the binary the application degrades cleanly |
| Database | SQLite (WAL) + FTS5 | A single file → one-click backups; FTS5 is full-text search over prompts; migrations are plain `.sql` |
| Frontend | Vanilla JS (ES modules) + CSS, no bundler | No `node_modules` in the image, no build step, ETag caching; Masonry, IntersectionObserver and theme switching are all implemented natively anyway |
| Deploy | Docker (multi-stage) + docker-compose, volumes | Requirement §14 |

Dropping an SPA framework is deliberate: the application serves one user on their own server,
renders on the client from plain modules, and a Vite/React toolchain would add a build chain
with no gain against the specification's requirements.

## 2. Architecture

```
Browser (vanilla JS: masonry feed, viewer modal, upload form)
   │  JSON API + HTTP Basic auth + Range for video
   ▼
backend/app
   ├── web/        HTTP server, router, request/response, multipart, static
   ├── api/        items, groups, tags, uploads, settings (a thin layer)
   ├── queries.py  SQL: search, filtering, sorting, pagination
   ├── media/      file storage, thumbnails, video metadata, uploads
   ├── auth.py     HTTP Basic + the scrypt password hash
   ├── db.py       connections, migrations, pragmas
   └── config.py   environment variables
   ▼
data/  (one volume)
   ├── library.db          SQLite
   ├── originals/<yy>/<id>.<ext>
   ├── thumbs/<yy>/<id>.webp
   ├── previews/<yy>/<id>.jpg     (video previews)
   └── uploads/                   temporary uploads
```

Modules depend inwards only: `api → queries/media → db/config`. The frontend knows nothing
about paths on disk: files are served by `/api/items/{id}/file|thumb|preview`, and the path is
always taken from the database rather than from the request (path traversal protection).

## 3. The data model (§12)

`media_items`, `groups`, `tags`, `media_groups`, `media_tags`, `app_settings`,
`schema_migrations`; the FTS5 table `media_search` with external content and synchronization
triggers. Many-to-many links with `ON DELETE CASCADE`, unique group/tag names (NOCASE),
indexes on the sorting, search, filtering and favorite fields. Deleting a group does not
delete materials.

## 4. API (§12.1)

| Method | Purpose |
|---|---|
| `GET /api/health` | readiness, version |
| `GET/POST /api/items` | the feed with filters/sorting/pagination; creation |
| `GET/PATCH/DELETE /api/items/{id}` | viewing, editing, deleting |
| `POST /api/items/{id}/favorite` | favorites |
| `POST/DELETE /api/items/{id}/groups/{gid}` | group membership |
| `GET /api/items/{id}/file\|thumb\|preview` | media serving with Range/ETag |
| `POST /api/uploads` | multipart/range-safe upload into temporary storage |
| `GET/POST/PATCH/DELETE /api/groups` | groups |
| `GET/POST/PATCH/DELETE /api/tags` | tags (popular, counters) |
| `GET/PUT /api/settings` | settings (thumbnail size, page size) |
| `GET /api/stats` | counters for the sidebar |

Lists: `limit`/`offset` + `total` (server-side pagination for infinite scroll).

## 5. Security (§13)

HTTP Basic (switchable with `AUTH_ENABLED=false`), the password is `hashlib.scrypt` with a
constant-time comparison. Because the browser does not send an `Authorization` header for
`<img>`/`<video>`, a successful login also issues an HttpOnly cookie `promptdb_session` with an
opaque token (the database stores only the SHA-256 of the token, 30-day lifetime, revoked on
logout); media requests pass with Basic **or** with this cookie. Every write request to the
API requires the `X-Requested-With` header. An allowlist of extensions and MIME types, a magic
bytes check, a size limit; generated file names (`<id>.<ext>`), never a user-supplied path on
disk; SQL parameters only through placeholders; HTML is escaped on the client
(`textContent`); `X-Content-Type-Options`, `Content-Disposition` for originals, no CORS for
write operations plus the mandatory `X-Requested-With` header (CSRF protection); static files
are served from an allowlist with path normalization.

## 6. Stages

Status: ✅ done (commit), ⏳ in progress, ⬜ expected.

| # | Stage | Result | Commit | Status |
|---|---|---|---|---|
| 0 | Initialization | `.gitignore`, the plan | `chore: initialize repository and development plan` | ✅ |
| 1 | Backend skeleton | config, db, migrations, schema | `feat(db): configuration, sqlite schema and migrations` | ✅ |
| 2 | HTTP layer | server, router, request/response, multipart, static, auth | `feat(web): http server, router, multipart and basic auth` | ✅ |
| 3 | Media layer | upload, validation, thumbnails, video metadata | `feat(media): upload store, thumbnails and video metadata` | ✅ |
| 4 | Item API | CRUD, filters, search, pagination | `feat(api): items CRUD with search, filters and pagination` | ✅ |
| 5 | Groups/tags API | CRUD, links, favorites, statistics | `feat(api): groups, tags, favorites and stats endpoints` | ✅ |
| 5.1 | Sessions | a cookie session so media requests stay authorized | `feat(auth): session cookie so media subresources stay authorized` | ✅ |
| 6 | Frontend: overview | the shell, themes, login, masonry + infinite scroll, favorites, group/tag feeds, read-only viewer, a quick "Add" | `feat(web): pinterest-style masonry feed with infinite scroll` | ✅ |
| 7 | Frontend: viewer/upload | viewer: editing, delete with confirmation, zoom, groups/tags right in the modal; the full upload form §5.1–§5.3 (file queue, dropzone, prefill from the file's metadata) | `feat(web): viewer modal, prompt copy and upload form` | ✅ |
| 8 | Frontend: organization | group/tag CRUD, covers, tag merge, settings, counters | `feat(web): groups, tags, favorites, settings and theming` | ✅ |
| 9 | Tests | 149 tests: unit + end-to-end through the real handler | `test: unit and end-to-end coverage of core flows` | ✅ |
| 10 | Deploy | multi-stage Dockerfile, compose with a healthcheck and non-root, `.env.example`, `Makefile`, `scripts/backup.sh`, `scripts/restore.sh`, `scripts/seed_demo.py` | `build: docker compose deployment and backup scripts` | ✅ |
| 11 | Documentation | README (quick start, configuration, security) + `docs/ARCHITECTURE.md`, `docs/API.md`, `docs/DEPLOYMENT.md`, `docs/BACKUP.md` | `docs: installation, configuration, backup and restore guides` | ✅ |
| 12 | Shell design | one tone for the menu panel, the sidebar and the footer, the feed inside a frame with an inner shadow, identical radii and control heights, modals in the same frame, smaller feed tiles | `style(settings): four compact cards in one row…`, `fix(web): …` | ✅ |
| 13 | The workflow from the file | a "download / copy workflow" button: the ComfyUI graph is read from PNG and from the video container (MP4/MOV without `ffprobe`) | `feat(workflow): hand back the ComfyUI graph stored inside the original` | ✅ |
| 14 | Generation parameters | hints in ascending trust: A1111 → the ComfyUI graph → the custom node block; in the modal the run stands apart, the rest in collapsible lists | `feat(metadata): read generation parameters out of the graph itself` | ✅ |
| 15 | Copies from the application | a copy by button, keeping the last N, a daily schedule, restoring, clearing the library wholesale or per group | `feat(backup): …`, `feat(library): clear the whole library or chosen groups from Settings` | ✅ |
| 16 | Groups on the home page | group visibility is configured in Settings, materials without a group are in the "No group" tile | `feat(home): let Settings decide which groups reach the home page` | ✅ |
| 17 | The initial setup window | the account and the instance settings in `users` / `app_config`, one window in the browser on first run, moving the library to another disk, `reset-password` instead of a generated password | `feat(setup): …`, `fix(auth): keep the password a restart used to throw away` | ✅ |
| 18 | Deployment without setup | `start.py` in the root and a clean Ctrl+C stop, `docker compose build` → `docker compose up` with no `.env`, the healthcheck passes before the window is answered | `feat(deploy): two commands from a clone to a running library` | ✅ |
| 19 | Settings in one file | `.env` and `.env.example` removed, every value a literal in `docker-compose.yml`, the host library and copy folders mounted in both services, the `Makefile` repeating the same pair | `refactor(deploy): keep every setting in one compose file` | ✅ |
| 20 | One source for the path | the host folders are written in one place in the file — the `x-folders:` block, which the container mounts through `<<: *folders`; `scripts/compose-folders.py` prints them for `make dirs/backup/restore/previews/perms`, the `Makefile` no longer has its own path | `refactor(deploy): read the host folders out of the compose file` | ✅ |
| 21 | One container | the `perms` service is gone from the stack: the operator creates the folders (`make dirs`) and changes the owner the same way — `make perms` or `docker compose run --rm --user root --entrypoint /app/docker/perms.sh promptdb` | `refactor(deploy): leave the folder ownership to the operator` | ✅ |
| 22 | Documentation in two languages | every document has an English twin (`README.en.md`, `docs/*.en.md`), Russian stays the primary file and every page links both languages; `test_docs.py` checks that a twin exists for each document and that the two languages do not drift apart | `docs(i18n): mirror every document in English` | ✅ |

The frontend rule (important for the CSP `style-src 'self'` without `'unsafe-inline'`):
templates never generate `style=""` attributes, dynamic sizes are set through the CSSOM
(`element.style.…`); data is rendered only through `textContent`.

## 7. The verification strategy

The tests (`backend/tests`, the standard `unittest`) run requests through the **real**
`PromptDBHandler` (request parsing, router, middleware, response) with a temporary `data/`:
upload → thumbnail → feed → search → edit → groups/tags → delete, plus pagination, Range
requests for video, auth 401, path traversal, the CSRF header, the idempotence of migrations
and the safety of data after a "restart" (reopening the database). Sockets are unavailable in
the development sandbox, so no port is opened — the transport is replaced by in-memory
streams, while the server logic stays the production one.

Three files were added at stage 9: `test_feed_edges.py` (the edges of search: the LIKE branch
without FTS5, escaping `%`/`_`, non-Latin text, invalid `limit`/`offset`, the page size coming
from the settings, the uniqueness of `?v=` in thumbnails), `test_upload_limits.py` (the size
ceiling in multipart and in raw body, a truncated/broken multipart, no leftovers in `uploads/`
after a refusal) and `test_end_to_end.py` (a full pass: uploader → feed → search → edit →
groups/tags → statistics → delete → restart). It found two real defects: timestamps with
one-second precision broke "Recently edited" sorting and the thumbnail cache key, and the
storage statistics ignored unfinished uploads.

`backend/tests/test_frontend_assets.py` checks the frontend contracts without a JS runner: the
shell and all of its assets are served, ES imports resolve, every `getElementById` and every
sprite icon is declared in `index.html`, no module prints `style=""`, every `api.…` call
exists, and the file picker's `accept` matches the server's list of formats. This is the check
that found the lost `api.tag()`.

`backend/tests/test_deployment.py` (18 tests) runs the scripts themselves against a real
library: `backup.sh` snapshots a running database (the online backup API) and checks
`integrity_check`, the archive contains `library.db`, `manifest.json`, the originals and the
thumbnails; after wiping the folder, `restore.sh` brings back the materials, and an
application opened again sees 2 items, their prompt, tags, groups, thumbnail and original
file. Separately it checks that a restore without `--force` does not touch the live library,
that old archives are trimmed to `--keep`, and that the demo files from `seed_demo.py` carry
`parameters` the application really extracts. These tests found three real defects: `$work/db`
was not created before the snapshot, `grep -q` in a pipeline killed `tar` with SIGPIPE (a wrong
"this is not a backup" verdict), and an archive label with one-second precision merged several
backups into one file.

`backend/tests/test_docs.py` (8 tests) keeps the documentation in step with the tree:
relative links point at files that exist, the `make` targets mentioned are declared in the
`Makefile`, the scripts mentioned exist and are executable, every variable named is really read
by `app/config.py` (or belongs to the host), a link from the interface always leads to an
existing file, and every Russian document has an English twin.

The Docker build is verified by the user in an environment with network access:
`docker compose up -d` (in the development sandbox the Docker daemon is unavailable).

## 8. The acceptance checklist (§19) and where each item is closed

| Criterion | Implementation | Verification |
|---|---|---|
| A Pinterest feed with infinite scrolling | `web/js/feed.js`: masonry columns + `IntersectionObserver` | `test_items_api.py`, `test_feed_edges.py` |
| Light and dark themes | `web/js/theme.js` (+ `prefers-color-scheme`), variables in `app.css` | `test_frontend_assets.py` |
| A responsive interface | breakpoints 1180/900/560 px, `prefers-reduced-motion` | visually; the CSS is served — `test_frontend_assets.py` |
| Side navigation and search | `web/index.html`, the feed filters → `GET /api/items?q=` | `test_items_api.py`, `test_feed_edges.py` |
| Uploading images and video | `POST /api/uploads` (multipart/raw), an allowlist by magic bytes | `test_media.py`, `test_upload_limits.py`, `test_end_to_end.py` |
| Prompt and Negative Prompt, editing, deleting | `POST/PATCH/DELETE /api/items…` | `test_items_api.py`, `test_viewer_actions.py`, `test_end_to_end.py` |
| Downloading the original | `GET /api/items/{id}/file?download=1` | `test_end_to_end.py` |
| Copying the prompt | `viewer.js` (the Clipboard API and a fallback) | `test_viewer_actions.py`, the `api.*` contract in `test_frontend_assets.py` |
| Favorites | `POST /api/items/{id}/favorite`, the `?favorite=1` filter | `test_items_api.py`, `test_end_to_end.py` |
| Creating, renaming and deleting groups; several groups per material | [API.en.md](API.en.md) → Groups, `cover_media_id` | `test_groups_tags.py`, `test_viewer_actions.py` |
| Tags and filtering by groups/tags | `group_match`/`tag_match` = `any`/`all`, tag merging | `test_groups_tags.py`, `test_feed_edges.py` |
| Media on the server and thumbnails | `app/media/storage.py` (256 subfolders), Pillow | `test_media.py`, `test_end_to_end.py` |
| The database survives restarts | SQLite WAL, migrations on open | `test_end_to_end.py` (a second application over the same folder) |
| Server-side pagination | `limit`/`offset`, `total`, `has_more` | `test_feed_edges.py` |
| A backup guide | [BACKUP.en.md](BACKUP.en.md), `scripts/backup.sh`, `scripts/restore.sh` | `test_deployment.py` (a real backup → restore) |
| Running through Docker Compose | `Dockerfile`, `docker-compose.yml`, `Makefile` | the contract of the image and the variables in `test_deployment.py`; the build itself — in an environment with Docker |
| Configuration in one file | the values are written literally in `docker-compose.yml` → `app/config.py`, the host folders are read from the `x-folders:` block by `scripts/compose-folders.py` | `test_config.py`, the compose contract in `test_deployment.py` |
| Data survives a container restart | the bind mount `/mnt/data_2/PromptDB/data:/data` | the compose contract + `test_deployment.py` |
| Documentation in two languages | `README.md` + `README.en.md`, `docs/*.md` + `docs/*.en.md`, a language switch on every page | `test_docs.py` (twins, links, `make` targets, variables) |

Result: 22 stages done and committed, `cd backend && python3 -m unittest discover -s tests -t
.` — 402 tests, all green.

Stages 12–19 came after the specification: the customer asked for them as the work went on, and
each is closed by tests — `test_setup_window.py`, `test_setup_location.py` and
`test_accounts.py` hold the initial setup window (409 before the answer, moving the library,
the saved account outranking environment variables), `test_viewer_actions.py` the graph and its
collapsing, `test_backups.py` and `test_library_clear.py` the copies and the clearing,
`test_home_groups.py` and `test_ungrouped.py` the visibility of groups.

A story of its own is the permissions on the mounted folders. `docker compose up` on a fresh
clone failed with `PermissionError: [Errno 13] … '/data/originals'`: a bind mount carries the
host's owner, and the application container runs without root, so it could not fix that itself.
Now `ensure_dirs()` does not crash the start, and the CLI checks writability before SQLite for
every command (`cli.writable()`); the stack had a `perms` service (`docker/perms.sh`) that, as
root, once gave `/data` and `/backups` to the uid/gid the library runs as. This is held by
`test_config.py`, `test_startup.py` and the compose contract in `test_deployment.py`. It later
turned out that the service solved a problem that did not exist: folders on the host are created
ahead of time and given the container's uid/gid, and a second container for a single
`chown -R` only got in the way — stage 21 removed the service and kept the script as a manual
command.

The second half of the same story is the initial setup window. The process sees the paths with
its own eyes, not the browser's: a path invented in the container's window points at a folder
inside an image layer, which disappears at the first recreation. So the window answers two
questions. First it explains: `paths.writable_roots()` names the folders this process can really
write into, and the `mkdir` failure (`paths.creation_problem()`) keeps the reason
("Permission denied: /mnt/data_2") and adds who exactly must not create folders there and where
the disk is chosen on the host. Then it stops asking: the image declares the folders fixed
(`PROMPTDB_FIXED_FOLDERS=1` in `Dockerfile` and `docker-compose.yml`; without an explicit line
`paths.in_container()` decides the value itself), and the window shows `/data` and `/backups` as
they are, with a note next to them about where to change them for real (the two lines of the
`x-folders:` block in `docker-compose.yml`). An answer sent by an API client that tries to move
the library gets the same refusal (`setup._refuse_moved_folder`). This is held by
`FixedFoldersTests` in `test_setup_window.py`, the variable test in `test_config.py`, the hint
in `test_backups.py` and the image contract in `test_deployment.py`.

The third half of the same story is the `.env` file itself. It outlived both the initial setup
window and the `perms` service, and in the end it began losing settings: two host-folder
variables from a file that did not sit next to the `docker-compose.yml` the compose command was
run from were simply not applied, and the library was silently created in `./data` next to the
compose file. Finding that in a log is impossible — the container works normally. So there is no
settings file any more: `docker-compose.yml` writes every value literally, without substitution
from the environment, and mounts `/data` and `/backups` from the disk folders — the stack is one
service now, and it does not repaint folders the library cannot see. The `Makefile` repeated the
same mistake with its own `DATA_DIR`/`BACKUP_DIR` pair: two records of one path is a path that
can drift apart, and `make backup` would then snapshot a library the container does not serve.
That is why the host folders are now written in one place: `scripts/compose-folders.py` reads
`x-folders:` and prints both folders, `make` takes them from there, and
`test_make_reads_the_host_folders_from_the_compose_file` compares the script's output with what
is actually mounted. The same trick is repeated inside the file itself: while two services
mounted the folders, they were three records of one path, so they are declared as the
`x-folders:` block and the container takes it through `<<: *folders`. A stack with a named volume
does not name a host folder — the script says so directly, and the paths are passed by hand. The
absence of interpolation and the return of `.env.example` are caught by
`test_the_stack_is_configured_in_one_file`. The refusal texts
(`paths.creation_problem`, `setup._refuse_moved_folder`, the window's hint) now point at
`x-folders:` instead of variables that no longer exist.

The fourth half is the documentation. The repository grew in Russian, because that is the
language the customer and the developer speak, and the code comments, the CLI messages and the
commit history are Russian too. That is fine for the owner and useless for everyone else, so
stage 22 did not translate the project but mirrored it: next to each document lies a second file
with `.en` in its name, and every page opens with a switch between the two. Russian stays the
source of truth — an English file never becomes the one to edit, and the twin repeats it.
`test_documentation_exists_in_two_languages` fails when a document loses its twin, and the
existing checks (links, `make` targets, variables) now run over both languages, so a guide that
promises a target which does not exist fails in either of them. The specification
`PROMPT_LIBRARY_SPEC.md` stayed Russian on purpose: it is the source the project was built from,
not a guide someone reads today.
