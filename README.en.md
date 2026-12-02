# PromptDB

[Русский](README.md) · **English**

Self-hosted library of AI prompts and media: a Pinterest-style feed, full-text search
over prompts, groups and tags, favorites, thumbnails, video streamed with Range
requests. One Python process with no external services, one SQLite database, one volume
of files.

- No Node, no Redis, no cloud: exactly one runtime dependency — Pillow.
- Prompt, negative prompt, seed, sampler, steps, CFG and model are read out of the file
  itself: from the A1111 text, from the ComfyUI graph (both the `prompt` and the editor
  graph, even when the sampler is hidden inside a subgraph) and from the JSON block of a
  custom save node; for video — from the container tags.
- ComfyUI writes the whole generation graph into the file (PNG text chunks, video
  container metadata), so the card has "Copy workflow" and "Download .json": the graph is
  read from the original and never duplicated anywhere.
- The upload form asks only for the prompt, the negative prompt and the group; tags,
  description, model, seed, sampler, steps, CFG and extra parameters live in the
  collapsible "More fields" block and are filled in from the metadata themselves.
  Parameters stay per file: in a queue of several files, empty fields are taken from the
  metadata of each file separately, while anything typed by hand applies to all of them.
- Everything is stored locally: `library.db` plus originals, thumbnails and previews in
  one folder.
- The first run is configured in the browser: account, folders, backup schedule, address
  and port. The answers live in the database, so both on the host and in a container a
  second start continues the same instance; environment variables remain the way to set
  everything in advance, when nobody is there to answer the window.
- Library backups right from the settings: one-click copy, keeping the last N (2 by
  default), a daily automatic copy, and a rollback to any of the copies.
- Clearing lives there too: the whole library or only the chosen groups (plus "No
  group"). Groups and tags stay — only the content goes. A safety copy is written
  automatically before deleting, so clearing can be rolled back from the same page.
- Interface: masonry feed with infinite scrolling, a viewer with prompt copying, search
  and filters, groups/tags panels, settings, light and dark themes.
- The home page shows only the groups ticked in the settings. `Persons`, `Environment`
  and `Style` are created up front and switched on; every other group stays hidden until
  you tick it. Nothing ticked — the home page is empty; meanwhile the whole library
  remains on the groups page, and favorites work separately. Materials without a group
  are in the "No group" tile on the groups page — otherwise they would be nowhere.

## Quick start (Docker)

```bash
git clone https://github.com/stalkervr/PromptDB.git
cd PromptDB

# folders for the library and the copies (the same paths as the x-folders: block in docker-compose.yml)
mkdir -p /mnt/data_2/PromptDB/data /mnt/data_2/PromptDB/backups
chown -R 1000:1000 /mnt/data_2/PromptDB/data /mnt/data_2/PromptDB/backups

docker compose build    # the image
docker compose up -d    # start in the background (without -d the log stays in the foreground, Ctrl+C stops it)
```

The library and the copies live on the host in `/mnt/data_2/PromptDB/data` and
`/mnt/data_2/PromptDB/backups`. Those two lines are written once in `docker-compose.yml`
— in the `x-folders:` block, which the container mounts through `<<: *folders`, while
`make backup`, `make restore` and `make perms` read them from the same place. This is the
main thing in the file that people change for their own disk. Create the folders ahead of
time — the two commands above, or `make perms`, which does both the `mkdir` and the
`chown`: compose invents a missing folder as root, while the application inside the
container runs as uid `1000`.

Every other value is written literally in `docker-compose.yml` too — no `.env`, no
`${VAR:-default}`, so that there is no second file that could sit somewhere else than the
compose command and silently move the library into `./data` next to it. The defaults:
port `8765` on `127.0.0.1`, the container as uid/gid `1000:1000`, timezone
`Asia/Novosibirsk`.

The stack has no spare containers: one service, and nothing in it runs as root. A folder
left in somebody else's ownership is named by the application itself — it says which path
it cannot write; one command on the host fixes it, `make perms` (or
`chown -R 1000:1000 <folder>`). Your own uid — the `user:` line in `docker-compose.yml`
and the same numbers for the command: `PROMPTDB_UID=… PROMPTDB_GID=… make perms`.

`make build`, `make up`, `make ps`, `make logs` are the same commands; `make up` also
creates the folders as its own user before starting, so after cloning a single `make up`
is enough.

Open <http://127.0.0.1:8765>. The first run shows the initial setup window: username,
password (any length and complexity, with a confirmation), whether a password is asked at
login, the automatic backup schedule and how many copies to keep on disk; in a
collapsible block — the feed page size, the thumbnail size, the address and the port. The
answers are stored inside the library itself (the `users` and `app_config` tables), so a
restart or a recreated container starts the same instance. Until the window is answered,
the application serves nothing else.

The library and copy folders are only shown in the window — inside the container they are
`/data` and `/backups`, and the real folder is chosen on the host, in the `x-folders:`
block of that same `docker-compose.yml`. There is no point in asking: a path typed into
the container's window would point inside the image and disappear when the container is
recreated. Without Docker the same two fields can be typed — the application moves the
library there while it is still empty.

The window's password can also be set in advance — then the window never appears (for a
start from a script): `PROMPTDB_PASSWORD=<password>` or `PROMPTDB_PASSWORD_HASH=<hash>`.
Password forgotten — `make password` (or `./start.py reset-password`).

| what people usually change | where |
| --- | --- |
| the library and the copies on another disk | the two lines of the `x-folders:` block in `docker-compose.yml` |
| another port, access from the network | the `ports:` line in `docker-compose.yml` |
| timezone | `TZ` in `docker-compose.yml` |
| do not ask for the folder on the first run | `PROMPTDB_FIXED_FOLDERS` in `docker-compose.yml` |
| your own password | the first-run window, later `make password` |

Every value in `docker-compose.yml` has its own comment. Library copies
(Settings → Backups) are written inside the container to `/backups`, which is mounted
from the host folder in the same section — otherwise the archives would disappear when
the container is recreated.

To fill the library with demo material:

```bash
make seed PROMPTDB_PASSWORD='<password>'   # demo material into the same instance (the port comes from ports:)
make seed SEED_ARGS="--count 6"          # how many files to generate
```

The data live in one folder (in Docker, whatever is mounted into `/data`): `library.db`,
`originals/`, `thumbs/`, `previews/`, `uploads/`. It is the only folder that needs a
backup — see [docs/BACKUP.en.md](docs/BACKUP.en.md). The host folders are declared in the
`x-folders:` block of `docker-compose.yml` — the single place where they are written.
`make backup`, `make restore`, `make perms` and `make dirs` read the same lines through
`scripts/compose-folders.py`, so they end up in the same folders the container sees; the
two files cannot drift apart — see [docs/DEPLOYMENT.en.md](docs/DEPLOYMENT.en.md).

## Installing without Docker

Python 3.12+ and Pillow are needed; `ffmpeg`/`ffprobe` are optional (only required for
video preview frames). Without them the feed shows the first frame of a video using the
browser itself; real preview frames appear after installing `ffmpeg` and running
`python3 -m app previews`.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r backend/requirements.txt

./start.py migrate                    # schema + FTS5
./start.py                            # server: http://0.0.0.0:8765, stop with Ctrl+C
./start.py stats                      # library counters
./start.py previews                   # rebuild missing thumbnails and video frames
./start.py reset-password             # a new password if the window's one was forgotten
```

`start.py` sits in the root and puts `backend/` on `sys.path`, so no `PYTHONPATH` is
needed; it also moves into the repository root, so relative paths (`./data`, `./backups`,
`./web`) work from any directory. `make run` gives the same result. Inside `backend/` the
old form still works: `python3 -m app serve` (it needs `PYTHONPATH=..`).

`make run` takes the folders from the `x-folders:` block in `docker-compose.yml`, that is,
from the disk. A local library next to the repository —
`make run DATA_DIR=./data BACKUP_DIR=./backups`.

The application stops on an ordinary `Ctrl+C` (or `SIGTERM`): it writes
`signal 2 received, shutting down`, and closes the socket, the backup scheduler thread
and the database. A second `Ctrl+C` while stopping finishes the process at once.

By default the database and the files are created in `./data` relative to the starting
directory; `PROMPTDB_HOME` changes that root, and every path can be set on its own
(`PROMPTDB_DATA_DIR`, `PROMPTDB_DB_PATH`, `PROMPTDB_ORIGINALS_DIR`, …).

## Configuration

Every environment variable is read in `backend/app/config.py`; the full list with
comments is in `docker-compose.yml` (for the container) and in the table below (for a run
on the host).

| Variable | Default | Purpose |
|---|---|---|
| `PROMPTDB_HOST` / `PROMPTDB_PORT` | `0.0.0.0` / `8765` | server address and port |
| `PROMPTDB_DATA_DIR` | `./data` | library folder (database + media) |
| `PROMPTDB_DB_PATH`, `PROMPTDB_{ORIGINALS,THUMBS,PREVIEWS,UPLOADS}_DIR` | inside `DATA_DIR` | spread the stores over disks |
| `PROMPTDB_STATIC_DIR` | `./web` | frontend folder |
| `PROMPTDB_BASE_URL` | empty | external URL behind a reverse proxy with a prefix |
| `PROMPTDB_MAX_UPLOAD_MB` | `100` | size ceiling for a single file |
| `PROMPTDB_ITEMS_PER_PAGE` | `60` | feed page size |
| `PROMPTDB_THUMBNAIL_MAX_EDGE` | `480` | longest thumbnail edge, px |
| `AUTH_ENABLED` | `true` | `false` turns authentication off (LAN only) |
| `PROMPTDB_USERNAME`, `PROMPTDB_PASSWORD_HASH`, `PROMPTDB_AUTH_REALM` | `admin`, empty, `PromptDB` | the account before the window answers (for a scripted start) and HTTP Basic |
| `PROMPTDB_COOKIE_SECURE` | `false` | `true` behind HTTPS — cookie over TLS only |
| `PROMPTDB_FFMPEG_PATH`, `PROMPTDB_FFPROBE_PATH` | `ffmpeg`, `ffprobe` | paths to the binaries |
| `PROMPTDB_BACKUP_DIR` | `./backups` | default copy folder; overridden by Settings → Backups |
| `PROMPTDB_FIXED_FOLDERS` | `true` in the container, `false` on the host | the folders are set by the deployment: the window shows `/data` and `/backups` instead of asking for them |
| `PROMPTDB_LOG_LEVEL` | `info` | `debug` / `info` / `warning` / `error` |

`PROMPTDB_BIND`, `PROMPTDB_UID`, `PROMPTDB_GID`, `PROMPTDB_CHOWN` belong to compose and are
written straight in `docker-compose.yml` rather than taken from a `.env`;
`PROMPTDB_BACKUP_KEEP` belongs to `scripts/backup.sh`. `PROMPTDB_BACKUP_DIR` is read by
the application too: it is the default folder, and the folder saved in Settings wins over
it.

The thumbnail and feed page sizes can be changed in the interface (Settings) — a value
saved in the database matters more than the environment variable.

Library copies are made and restored there as well — see [docs/BACKUP.en.md](docs/BACKUP.en.md).

## Commands

```bash
make            # the list of targets
make up down restart logs ps      # container lifecycle
make run        # run on the host without Docker (python start.py serve)
make test       # the backend tests (unittest)
make js-check   # syntax check of the frontend ES modules (needs Node.js)
make check      # test + js-check
make backup     # a snapshot of the library into ./backups
make restore    # restore from ./backups/latest.tar.gz
make restore-check # check an archive in a temporary folder without touching the library
make perms      # chown ./data to the container user
```

## Security

- By default the port is published on `127.0.0.1` only; TLS is terminated by a reverse proxy.
- The password is stored as a scrypt hash, compared in constant time; the session is an
  HttpOnly, SameSite=Strict cookie for 30 days (`PROMPTDB_COOKIE_SECURE` adds `Secure`).
- Every API mutation requires the `X-Requested-With` header (CSRF protection for a form
  that lives on the same origin).
- Responses send a CSP without `'unsafe-inline'`, `X-Content-Type-Options: nosniff`,
  `X-Frame-Options: SAMEORIGIN`; a file is always taken from the database, never from a
  path in the request.
- `AUTH_ENABLED=false` is for a fully trusted network only.

## Documentation

Russian (primary) and English, one file per language:

- [docs/PLAN.md](docs/PLAN.md) / [docs/PLAN.en.md](docs/PLAN.en.md) — the development plan and how it was carried out.
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) / [docs/ARCHITECTURE.en.md](docs/ARCHITECTURE.en.md) — modules, data model, flows.
- [docs/API.md](docs/API.md) / [docs/API.en.md](docs/API.en.md) — the JSON API: parameters, filters, error codes.
- [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) / [docs/DEPLOYMENT.en.md](docs/DEPLOYMENT.en.md) — reverse proxy, HTTPS, updates, uid/gid.
- [docs/BACKUP.md](docs/BACKUP.md) / [docs/BACKUP.en.md](docs/BACKUP.en.md) — backups and restores.
- [PROMPT_LIBRARY_SPEC.md](PROMPT_LIBRARY_SPEC.md) — the original specification (Russian only, kept as the source it was built from).

## Tests

```bash
cd backend && python3 -m unittest discover -s tests -t .
```

The tests run real HTTP requests through the production `PromptDBHandler` (request
parsing, the router, auth, CSRF, response framing) with a temporary data folder, execute
`scripts/backup.sh` and `scripts/restore.sh` against a real library, check the frontend
contracts (module imports, ids in `index.html`, the icon sprite) and the documentation
itself (links, the `make` targets it mentions, variables, and the paths the UI points at).

## License

MIT — the full text in [LICENSE](LICENSE). Free to use, change and distribute, including
commercially, as long as the copyright notice is kept.
