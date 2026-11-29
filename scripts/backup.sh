#!/usr/bin/env bash
# Consistent backup of a PromptDB library (spec §15).
#
# The database is copied through SQLite's online backup API, so the server may
# keep running and the snapshot is still transactionally sound. Originals,
# thumbnails and previews are archived next to it, together with a manifest.
set -euo pipefail

DATA_DIR="${PROMPTDB_DATA_DIR:-./data}"
BACKUP_DIR="${PROMPTDB_BACKUP_DIR:-./backups}"
DB_PATH="${PROMPTDB_DB_PATH:-}"
KEEP="${PROMPTDB_BACKUP_KEEP:-14}"
PY="${PYTHON:-python3}"

usage() {
    cat <<'USAGE'
usage: backup.sh [--data DIR] [--out DIR] [--db FILE] [--keep N]

  --data DIR  library directory (default $PROMPTDB_DATA_DIR or ./data)
  --out DIR   where archives are written (default $PROMPTDB_BACKUP_DIR or ./backups)
  --db FILE   database file (default <data>/library.db)
  --keep N    number of archives to retain (default 14, 0 keeps all)
USAGE
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --data) DATA_DIR="$2"; shift 2 ;;
        --out) BACKUP_DIR="$2"; shift 2 ;;
        --db) DB_PATH="$2"; shift 2 ;;
        --keep) KEEP="$2"; shift 2 ;;
        -h | --help) usage; exit 0 ;;
        *) echo "backup.sh: unknown argument: $1" >&2; usage; exit 2 ;;
    esac
done

for tool in tar gzip "$PY"; do
    command -v "$tool" >/dev/null || { echo "backup.sh: needs '$tool' on PATH" >&2; exit 1; }
done

[[ -d "$DATA_DIR" ]] || { echo "backup.sh: no data directory: $DATA_DIR" >&2; exit 1; }
DB_PATH="${DB_PATH:-$DATA_DIR/library.db}"
[[ -f "$DB_PATH" ]] || { echo "backup.sh: no database at $DB_PATH — add some material first" >&2; exit 1; }

label="$(date -u +%Y%m%d-%H%M%SZ)"
index=1
work="$(mktemp -d "${TMPDIR:-/tmp}/promptdb-backup.XXXXXX")"
trap 'rm -rf "$work"' EXIT

mkdir -p "$work/db"
echo "snapshotting $DB_PATH"
"$PY" - "$DB_PATH" "$work/db/library.db" <<'PYCODE'
import sqlite3
import sys

source_path, target_path = sys.argv[1], sys.argv[2]
source = sqlite3.connect(source_path)
target = sqlite3.connect(target_path)
try:
    with target:
        source.backup(target)
finally:
    source.close()
    target.close()
PYCODE

echo "verifying the snapshot"
"$PY" - "$work/db/library.db" "$work/manifest.json" "$label" <<'PYCODE'
import json
import sqlite3
import sys
from pathlib import Path

db_path, manifest_path, label = sys.argv[1], sys.argv[2], sys.argv[3]
conn = sqlite3.connect(db_path)
report = conn.execute("PRAGMA integrity_check").fetchone()
if not report or report[0] != "ok":
    raise SystemExit(f"backup.sh: integrity_check reported: {report}")

counts = {}
for table in ("media_items", "groups", "tags", "media_groups", "media_tags", "app_settings"):
    counts[table] = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
settings = {row[0]: row[1] for row in conn.execute("SELECT key, value FROM app_settings")}
conn.close()

manifest = {"label": label, "created_utc": label, "tables": counts, "settings": settings}
Path(manifest_path).write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
print("  " + ", ".join(f"{name}={value}" for name, value in counts.items()))
PYCODE

tar -cf "$work/stage.tar" -C "$DATA_DIR" \
    --exclude='./library.db' --exclude='./library.db-wal' --exclude='./library.db-shm' \
    --exclude='./uploads' .
tar -rf "$work/stage.tar" -C "$work/db" ./library.db
tar -rf "$work/stage.tar" -C "$work" ./manifest.json

mkdir -p "$BACKUP_DIR"
archive="$BACKUP_DIR/promptdb-$label.tar.gz"
while [[ -e "$archive" ]]; do
    archive="$BACKUP_DIR/promptdb-$label-$index.tar.gz"
    index=$((index + 1))
done
gzip -c "$work/stage.tar" > "$archive"
ln -sf "$(basename "$archive")" "$BACKUP_DIR/latest.tar.gz"

human() {
    "$PY" -c "import sys; value=int(sys.argv[1]);
for unit in ('B','KiB','MiB','GiB','TiB'):
    if value < 1024 or unit == 'TiB':
        print(f'{value:.0f} {unit}' if unit == 'B' else f'{value:.1f} {unit}'); break
    value /= 1024" "$1"
}

size="$(wc -c <"$archive" | tr -d ' ')"
echo "written: $archive ($(human "$size"))"

if [[ "$KEEP" -gt 0 ]]; then
    mapfile -t old < <(ls -1 "$BACKUP_DIR"/promptdb-*.tar.gz 2>/dev/null | sort | awk -v keep="$KEEP" '{ all[NR] = $0 } END { for (i = 1; i <= NR - keep; i++) print all[i] }')
    for stale in "${old[@]:-}"; do
        [[ -n "$stale" ]] || continue
        rm -f "$stale"
        echo "pruned: $stale"
    done
fi

echo "restore with: ./scripts/restore.sh --from $archive"
