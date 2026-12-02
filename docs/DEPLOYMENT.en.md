# Deployment

[Русский](DEPLOYMENT.md) · **English**

## 1. Docker Compose (recommended)

Requirements: Docker Engine 20.10+ and Compose v2. Building does not need Node — the
frontend is served as it is.

```bash
mkdir -p /mnt/data_2/PromptDB/data /mnt/data_2/PromptDB/backups   # or the two paths that stand in x-folders:
docker compose build      # the image
docker compose up -d      # start in the background
docker compose ps         # STATUS should become "healthy"
docker compose logs -f    # the application log
```

There is nothing to configure: the settings are one file — `docker-compose.yml`, where
every value is written literally (no `.env`, no `${VAR:-default}`). The application applies
migrations itself and creates the data folder inside the mounted one, and the container
runs as `1000:1000`.
Create the host folders ahead of time — `make dirs` or a plain `mkdir -p`: compose invents
a missing folder as root, and a bind mount always carries the host's owner. The application
does not run as root and never changes ownership — an inaccessible folder is named in the
error message. One command fixes it: `make perms` on the host, or
`docker compose run --rm --user root --entrypoint /app/docker/perms.sh promptdb` inside the
stack (the same script; `PROMPTDB_CHOWN=false` turns its `chown` off). Your own uid — the
`user:` line in `docker-compose.yml`, and the same numbers for the command:
`PROMPTDB_UID=… PROMPTDB_GID=… make perms`.

`make build`, `make up`, `make ps`, `make logs` are the same steps plus the small things the
Makefile handles on its own: it creates the folders as its own user and takes the paths from
the `x-folders:` block. Further down the text, `make` and the compose commands mean the same
thing.

The first run is configured in the browser: the application serves a single window —
username, password (with a confirmation, any length and complexity), whether a password is
asked at login, the library folder, the copy folder, the time of the automatic copies and
how many copies to keep, and in a collapsible block the feed page size, the thumbnail edge,
the address and the port. The answers go into the library itself (`users`, `app_config`,
`app_settings`), so a restart and a recreated container start the same instance; until the
window has been answered, every other endpoint replies `409 setup_required`.

The window can be skipped — for a start from a script, where nobody answers:
`PROMPTDB_PASSWORD_HASH=<hash>` or `PROMPTDB_PASSWORD=<password>` (hashed once, at that
start). The variables are read only while the library has no user: a saved account always
matters more, so a restart does not overwrite the password chosen in the interface.
Forgotten password — `make password` or `./start.py reset-password`.

The image: base `python:3.12-slim`, Pillow installed into `site-packages` of that same
interpreter and checked by an import right at build time (a Pillow that silently went
missing means lost thumbnails, not a start-up error), `ffmpeg`/`ffprobe` from apt. The
process runs without root (the uid/gid from `docker-compose.yml`, `1000:1000` by default —
the same as the `promptdb` account in the image), with `init: true` and
`no-new-privileges`. The port is published on `127.0.0.1:8765` only by default. Thumbnails
and video frames work out of the box: the image carries both Pillow and ffmpeg.

### After the start

```bash
docker compose ps                        # STATUS should become "healthy"
docker compose exec promptdb stats        # library counters
docker compose exec promptdb python -c "import PIL; print('Pillow', PIL.__version__)"
docker compose exec promptdb python -c "import os; p=os.environ['PROMPTDB_BACKUP_DIR']; print(p, os.access(p, os.W_OK))"
curl -s localhost:8765/api/health
make seed PROMPTDB_PASSWORD='<password>'   # demo material into the container's fresh library
```

The second call prints the Pillow version, the third the copy folder and a "writable"
flag. `make seed` uses the address and port from the `Makefile` (`BIND`/`PORT`, the same
ones in the compose file's `ports:`), so it fills the container rather than a local copy of
the sources. `PROMPTDB_BACKUP_DIR` inside the container is `/backups`, mounted from the
host folder in the `x-folders:` block — by default `/mnt/data_2/PromptDB/backups`.

### The data folder and permissions

Everything lives in one folder — inside the container that is `/data`, and on the host the
folder mounted into it (by default `/mnt/data_2/PromptDB/data`):

```
data/
├── library.db            SQLite (+ -wal/-shm while the server runs)
├── originals/<xx>/…      the originals
├── thumbs/<xx>/…         thumbnails
├── previews/<xx>/…       video previews
└── uploads/              temporary uploads
```

The copies made from the interface live in the second host folder (by default
`/mnt/data_2/PromptDB/backups`) — it is mounted as `/backups`. Keeping it inside the data
folder is not allowed; the application will refuse.

The most common case is a folder owned by a uid other than the one the container starts as.
The rest (a read-only mount, running the image outside compose) is visible in the log
directly: the application tests writability before SQLite can answer `unable to open
database file`, and says what exactly has to be given to which uid. The command that does
it:

```bash
make perms                        # chown the folders to the uid/gid the container runs as
# or change user: in docker-compose.yml and recreate the container: docker compose up -d
```

You can also leave the folder to Docker: replace the bind mount with a named volume
(`promptdb-data:/data`) in `docker-compose.yml`.

### The folders: the setup window does not ask for them

The initial setup window sees the paths through the eyes of the process, not the browser.
Inside a container the only two paths that lead anywhere at all are `/data` and `/backups`,
mounted from the two host folders declared in the `x-folders:` block. So the image declares
the folders fixed (`PROMPTDB_FIXED_FOLDERS=1` — in the image and in `docker-compose.yml`),
and the window shows both paths as they are instead of asking for them: a path invented in
the browser would point at a folder inside the image layer, which disappears at the very
first container recreation.

```bash
# docker-compose.yml — this is where the folders are chosen; in the browser it is still /data and /backups
#   x-folders: &folders
#     volumes:
#       - /mnt/data_2/PromptDB/data:/data
#       - /mnt/data_2/PromptDB/backups:/backups
docker compose up -d              # not restart: folders are assigned when the container is recreated
```

If a subfolder of an already mounted disk is needed, the declaration can be dropped:
`PROMPTDB_FIXED_FOLDERS: "0"` in `docker-compose.yml` — the window asks for both paths
again. The application works out the default itself (whether the process runs inside a
container), so your own compose file without that line behaves the same way.

### The library on a separate disk

The host folders are declared once — in the `x-folders:` block of `docker-compose.yml`,
which the container mounts whole:

```yaml
x-folders: &folders
  volumes:
    - /mnt/data_2/PromptDB/data:/data
    - /mnt/data_2/PromptDB/backups:/backups

services:
  promptdb:
    <<: *folders          # the same block that the Makefile and scripts/compose-folders.py read
```

There is no second place where these paths are written: the `Makefile` does not keep its
own pair of folders but asks the compose file for it — `scripts/compose-folders.py` prints
the host sides of `/data` and `/backups`, and `make backup`, `make restore`,
`make previews`, `make dirs` and `make perms` work with them. That is why `make` physically
cannot back up a library the container does not expose. When moving the disk, edit the two
lines in `x-folders:` — the services pick them up on their own. This is held by
`test_make_reads_the_host_folders_from_the_compose_file` and
`test_the_service_mounts_the_declared_folders`; a stack with a named volume
(`promptdb-data:/data`) is named explicitly by the script, and then the paths are passed by
hand: `make backup DATA_DIR=/path BACKUP_DIR=/path`.

```bash
mkdir -p /mnt/data_2/PromptDB/data /mnt/data_2/PromptDB/backups
# if root created the folders earlier: chown -R 1000:1000 /mnt/data_2/PromptDB/{data,backups}
docker compose down && docker compose up -d   # or make up: it creates the folders itself
```

That the library really is on its own disk can be checked from the host and from inside the
container:

```bash
python3 scripts/compose-folders.py               # which folders the Makefile will take
docker compose config | grep -A3 volumes          # what compose read
docker inspect promptdb --format '{{json .Mounts}}'   # what the container is actually mounted with
docker compose exec promptdb python -c "import os; print(sorted(os.listdir('/data')), os.access('/backups', os.W_OK))"
```

A mount only applies when the container is recreated: after editing the file you need
`docker compose down && docker compose up -d`, not `restart`.

The disk has to be mounted before the start — otherwise an empty folder ends up in the
container instead of the library. The copy archives stay next to the data, but not inside
the data folder: the application will refuse to write a copy into `data/`.

`make run` and `make previews` on the host use the same folders as the container — but they
must not run at the same time as the container: one `library.db`, two processes. Stop the
stack (`make down`) before starting the application on the host.

### Moving an existing library

The host application and the container must not work with one `./data` at the same time —
pick one. To keep the files in `data/` owned by your own user, write your uid/gid into
`docker-compose.yml` — the `user:` line of the `promptdb` service — and pass the same
numbers to the ownership change: `PROMPTDB_UID=… PROMPTDB_GID=… make perms`. The other way
round, `make perms` without numbers gives the folders to the uid/gid the container runs as.

Then open Settings → Backups: the saved copy folder is an absolute path of one particular
host (for example `/home/user/PromptDB/backups`), and it is not visible from the container,
so making a copy answers "the backup directory cannot be created". Replace it with
`/backups` — that folder is already mounted from the host folder declared in `x-folders:`.

### Updating

```bash
git pull
make build
make up
```

Migrations are applied automatically at start and are idempotent; rolling back works
together with restoring `data/` from a copy (see [BACKUP.en.md](BACKUP.en.md)) — new
migrations are not always compatible with the older version of the program. Take a
`make backup` before updating.

The container used to run under uid `10001` by default, and every first run ended with
editing host variables; now it is `1000:1000`, written literally in `docker-compose.yml`.
The stack does not repaint a folder left in somebody else's ownership — the start answers
`the data directory … is not writable` and names the path; a single `make perms` fixes it.

## 2. Without Docker (systemd)

```bash
python3 -m venv /opt/promptdb/venv
/opt/promptdb/venv/bin/pip install -r backend/requirements.txt
```

`/etc/systemd/system/promptdb.service`:

```ini
[Unit]
Description=PromptDB
After=network.target

[Service]
Type=simple
User=promptdb
Group=promptdb
WorkingDirectory=/srv/promptdb
Environment=PROMPTDB_HOME=/srv/promptdb
Environment=PROMPTDB_HOST=127.0.0.1
Environment=PROMPTDB_PORT=8765
Environment=PROMPTDB_DATA_DIR=/srv/promptdb/data
# The initial setup window only has to be opened once. When the service is installed
# without a browser, the account can be passed in advance (first start only):
# Environment=PROMPTDB_PASSWORD=<password>
ExecStart=/opt/promptdb/venv/bin/python /srv/promptdb/start.py serve
Restart=always
# hardening
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=full
ReadWritePaths=/srv/promptdb/data

[Install]
WantedBy=multi-user.target
```

`start.py` in the root puts `backend/` on `sys.path` and moves into the installation
directory itself, so `PYTHONPATH` is no longer needed; `PROMPTDB_HOME` sets the root for
`data/` and `web/`. Migrations can be applied in advance:
`python /srv/promptdb/start.py migrate`.

Stopping is an ordinary `SIGTERM` (or `Ctrl+C` in a terminal): the application closes the
listening socket, the backup scheduler thread and the database, the process exits in a
fraction of a second, and `Restart=always` brings it back only when that is really needed.

## 3. Reverse proxy and HTTPS

The application does not terminate TLS. Caddy example:

```
library.example.com {
    reverse_proxy 127.0.0.1:8765
}
```

nginx:

```nginx
server {
    listen 443 ssl http2;
    server_name library.example.com;
    client_max_body_size 120m;          # more than PROMPTDB_MAX_UPLOAD_MB
    location / {
        proxy_pass http://127.0.0.1:8765;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_request_buffering off;    # large uploads stream through
    }
}
```

After enabling HTTPS, these are mandatory:

- `PROMPTDB_COOKIE_SECURE=true` — the session cookie over TLS only;
- `PROMPTDB_BIND=127.0.0.1` — do not publish the port directly to the outside;
- the proxy's body ceiling has to exceed `PROMPTDB_MAX_UPLOAD_MB`, otherwise the proxy
  returns its own `413` before the application does.

`PROMPTDB_BASE_URL` is needed only when the instance is reachable under a prefix
(`/promptdb/`).

## 4. Diagnostics

| Symptom | Cause and action |
|---|---|
| `STATUS unhealthy` in `docker compose ps` | the application does not answer `/api/health`; look at `docker compose logs` |
| `Permission denied` / "the data directory … is not writable" at start | the folder belongs to a uid other than the one the container runs as — most often root created it: `make perms`, or `user:` in `docker-compose.yml` = the owner of the folder. The application does not work around a read-only mount, it only names the path |
| `make perms` did not help | the `user:` line in `docker-compose.yml` and the numbers of the command have to match: `PROMPTDB_UID=$(id -u) PROMPTDB_GID=$(id -g) make perms`, then `docker compose up -d` (not `restart`) |
| `search_engine: "like"` in `/api/health` | a SQLite build without FTS5; search works through `LIKE`, results are slightly less precise |
| `database is locked` | a second writer on the same file (for example an `sqlite3` CLI in the same folder); the application uses `busy_timeout = 30 s` |
| a video has no preview frame (`has_preview: false`) | no `ffmpeg` in the image/host; check `PROMPTDB_FFMPEG_PATH`, then `python3 -m app previews`. The feed still shows the first frame — the browser draws it |
| `413` from nginx rather than from the application | `client_max_body_size` is smaller than `PROMPTDB_MAX_UPLOAD_MB` |
| no thumbnail, `has_thumb: false` | Pillow has no codec for that format; a thumbnail is written as PNG/JPEG or skipped |
| no thumbnails at all, while the interface works | Pillow is not importable: `docker compose exec promptdb python -c "import PIL; print(PIL.__version__)"`. The image build checks the import, so what helps is `docker compose build --no-cache` |
| the browser asks for the password again | a session lives 30 days; check that the cookie is not dropped (`PROMPTDB_COOKIE_SECURE` ≠ HTTPS) |
| `409 setup_required` in answer to any `/api/...` | the initial setup window has not been filled in yet — open the instance in a browser. A library restored from a copy made before the window answers the same way: it has no user, so the window appears again |
| the window appeared again on a configured instance | a copy without the `users` table was restored (or it was deleted from the database). Once the window is answered, the settings and the account are back inside the library |

Useful commands:

```bash
docker compose exec promptdb stats            # counters and storage size
cd backend && python3 -m app stats            # the same on bare metal
cd backend && python3 -m app previews         # rebuild missing thumbnails and frames
curl -s localhost:8765/api/health             # readiness and the search engine
```
