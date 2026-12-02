# Backups and restores

[Русский](BACKUP.md) · **English**

The library is one folder: `library.db` plus files. `uploads/` does not need a backup
(those are unfinished temporary uploads); everything else does.

The account and the instance settings (the initial setup window) live in the same tables as
the rest of the library — `users` and `app_config` — so a copy carries them along with it.
A copy made before the window comes back as a library without a user: such an application
waits for the window to be answered again, while the materials themselves stay in place.

A copy can be made from the interface (Settings → Backups) or by the `scripts/backup.sh`
script. The archive format is the same either way: an archive written by the application is
read by `scripts/restore.sh`, and the other way round.

## 1. A copy from the interface

Settings → **Backups**:

| Element | What it does |
|---|---|
| Backup folder | the archive folder. Default `PROMPTDB_BACKUP_DIR` (`./backups`); a relative path is resolved from the folder that contains `data/`. It cannot be placed inside the data folder — the application will refuse. In Docker this is `/backups`, mounted from the host folder of the `x-folders:` block in `docker-compose.yml` (by default `/mnt/data_2/PromptDB/backups`) |
| Copies to keep | how many archives to store, **2** by default; `0` means delete nothing. The surplus is deleted as soon as the number is lowered |
| Automatic at + Daily copy | the schedule: one copy per day, in the server's local time |
| Create backup now | a copy immediately |
| Download / Restore / Delete | download the archive, roll the library back to this copy, delete the archive |

### The schedule

The scheduler lives inside the application — a thread wakes up every 30 seconds:

- nothing is installed into the host, but the application has to be running at the
  scheduled moment;
- no more than one copy per local day, and the date of the last copy is kept in the
  database (`backup_last_day`), so a restart on the same day does not create a duplicate;
- a day missed while the application was off is not made up;
- a manual copy closes the day: the automatic one for that date is no longer needed;
- a failed copy does not kill the thread — it is visible in the "Last copy made here" line.

The settings live in the database (`backup_dir`, `backup_keep`, `backup_auto_enabled`,
`backup_time`), not in the environment: `PROMPTDB_BACKUP_DIR` is only the default value.

The timezone comes from `TZ`: `make` substitutes the host's timezone, and without it (a bare
`docker compose up`) `UTC` remains — a copy scheduled for midnight then arrives at 07:00
local time. It is checked the same way as everything else: `docker compose exec promptdb date`.

### A rollback from the interface

`Restore` on an archive:

1. the archive is unpacked into a temporary folder and checked: `library.db` must be there,
   `PRAGMA integrity_check` must be clean; otherwise the library is not touched;
2. the live library is first packed into `promptdb-<UTC>-before-restore.tar.gz` itself — so
   the rollback can itself be rolled back;
3. the data folder is renamed to `<data>.before-restore.<UTC>`, the archive becomes the live
   library, the old WAL pair is deleted, the database is reopened;
4. the page reloads; the counters should be compared with `manifest.json`.

The whole library is restored: materials, groups, tags and files. A single file from an old
copy is taken by hand — see the "Failure scenarios" table.

## 2. Making a copy with the script

```bash
make backup
# the equivalent:
./scripts/backup.sh --data ./data --out ./backups --keep 14
```

What `scripts/backup.sh` does:

1. It snapshots the database through the **SQLite online backup API** — the server may keep
   running, and the snapshot is still transactionally consistent. Stopping the application
   is not required (but there must not be two writers on the file either).
2. It checks the snapshot with `PRAGMA integrity_check`; on any problem no copy is created.
3. It writes `manifest.json`: per-table counters and the saved settings — so the archive can
   be identified and compared after a restore.
4. It archives `originals/`, `thumbs/`, `previews/`, then adds `library.db` and
   `manifest.json` to the same tar and compresses with gzip.
5. It puts `promptdb-<UTC>.tar.gz` into `PROMPTDB_BACKUP_DIR` (by default `./backups`) and
   updates the `latest.tar.gz` symlink.
6. It deletes old archives, keeping `PROMPTDB_BACKUP_KEEP` (14 by default, `0` — delete
   nothing).

Standalone run (without environment variables):

```bash
PROMPTDB_DATA_DIR=/srv/promptdb/data PROMPTDB_BACKUP_DIR=/mnt/backup ./scripts/backup.sh
```

### Once a day, cron

```cron
15 3 * * * cd /srv/promptdb && PROMPTDB_DATA_DIR=./data PROMPTDB_BACKUP_DIR=/mnt/backup PROMPTDB_BACKUP_KEEP=30 ./scripts/backup.sh >> /var/log/promptdb-backup.log 2>&1
```

A copy only makes sense if it leaves for another medium: synchronise `backups/` (`restic`,
`rclone`, `rsync`) — the files are self-contained and do not depend on the host.

## 3. Inside the archive

```bash
./scripts/restore.sh --from backups/latest.tar.gz --list
```

```
./
./previews/…
./thumbs/…
./originals/…
./library.db
./manifest.json
```

`manifest.json` looks like this:

```json
{"label": "20261129-031500Z", "created_utc": "20261129-031500Z",
 "tables": {"media_items": 1284, "groups": 12, "tags": 340,
            "media_groups": 900, "media_tags": 2100, "app_settings": 2},
 "settings": {"thumbnail_max_edge": "640", "items_per_page": "80"}}
```

## 4. Restoring

```bash
# 1) look at what is in the archive, writing nothing
./scripts/restore.sh --from backups/promptdb-20261129-031500Z.tar.gz --dry-run

# 2) stop the application
docker compose down                    # or systemctl stop promptdb

# 3) restore
make restore
# the equivalent:
./scripts/restore.sh --from backups/latest.tar.gz --data ./data --force
```

How `scripts/restore.sh` behaves:

- It refuses to write into a non-empty folder without `--force`; with `--force` the current
  folder is renamed to `<data>.before-restore.<UTC>` — the live library is not destroyed, it
  stays next to the restored one.
- It requires `./library.db` in the archive: an archive from another program is rejected.
- It prints `manifest.json` before writing, so the counters can be compared.
- It deletes `library.db-wal`/`library.db-shm` after unpacking — otherwise an old WAL pair
  would "outvote" the restored database.
- After unpacking it runs `PRAGMA integrity_check` and prints `items=… groups=… tags=…`.

Then:

```bash
docker compose up -d
docker compose exec promptdb stats      # the counters should match manifest.json
```

Open the interface, check the feed and the search, and create a fresh copy.

## 5. Failure scenarios

| What happened | What to do |
|---|---|
| A file on disk is lost, the database is intact | the item card returns `404` for the file/thumbnail, the item does not disappear from the feed; restore that specific file from the archive or delete the item |
| `library.db` is corrupt | `restore.sh` in full: the database and the files from one archive are consistent by definition |
| One material from an old copy is needed | unpack the archive into a temporary folder (`--data /tmp/check`) and take the file; or start the copy on another port: `PROMPTDB_DATA_DIR=/tmp/check PROMPTDB_PORT=8766 python3 -m app serve` |
| Moving to another host | `docker compose down`, unpack the archive into the new host's data folder, `make perms`, `docker compose up -d` |
| A copy "does not read" | `./scripts/restore.sh --from <file> --list` — if the tar/gzip is damaged, take an older archive; the `latest.tar.gz` symlink points at the last successful one |

## 6. Checking the copies

A backup that was never checked is not a backup. Once a month:

```bash
make restore-check
# the equivalent:
dir=$(mktemp -d /tmp/promptdb-restore-check.XXXXXX)
./scripts/restore.sh --from backups/latest.tar.gz --data $dir
cd backend && PROMPTDB_DATA_DIR=$dir python3 -m app stats
```

`make restore-check` unpacks the archive into a temporary folder and prints the counters
without touching the live library. If `items`, `groups`, `tags` match the `manifest.json`
from the archive, the copy works; the check folder can be deleted.
