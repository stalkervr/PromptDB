#!/usr/bin/env bash
# Restore a PromptDB library from an archive made by scripts/backup.sh (spec §15).
set -euo pipefail

DATA_DIR="${PROMPTDB_DATA_DIR:-./data}"
ARCHIVE=""
FORCE=0
DRY_RUN=0
LIST=0
PY="${PYTHON:-python3}"

usage() {
    cat <<'USAGE'
usage: restore.sh --from ARCHIVE [--data DIR] [--force] [--dry-run] [--list]

  --from FILE   archive to restore (or backups/latest.tar.gz)
  --data DIR    library directory to restore into (default ./data)
  --force       move an existing non-empty data directory aside first
  --dry-run     inspect the archive, write nothing
  --list        only print the archive contents
USAGE
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --from) ARCHIVE="$2"; shift 2 ;;
        --data) DATA_DIR="$2"; shift 2 ;;
        --force) FORCE=1; shift ;;
        --dry-run) DRY_RUN=1; shift ;;
        --list) LIST=1; shift ;;
        -h | --help) usage; exit 0 ;;
        *) echo "restore.sh: unknown argument: $1" >&2; usage; exit 2 ;;
    esac
done

[[ -n "$ARCHIVE" ]] || { echo "restore.sh: --from is required" >&2; usage; exit 2; }
[[ -f "$ARCHIVE" ]] || { echo "restore.sh: no such archive: $ARCHIVE" >&2; exit 1; }
command -v tar >/dev/null || { echo "restore.sh: needs 'tar' on PATH" >&2; exit 1; }

if [[ "$LIST" -eq 1 ]]; then
    tar -tzf "$ARCHIVE"
    exit 0
fi

# The listing is read once: a pipeline into grep -q would end tar with SIGPIPE.
if ! listing="$(tar -tzf "$ARCHIVE")"; then
    echo "restore.sh: $ARCHIVE cannot be read as a .tar.gz archive" >&2
    exit 1
fi

if ! grep -qx './library.db' <<<"$listing"; then
    echo "restore.sh: $ARCHIVE does not contain a library.db — is it a PromptDB backup?" >&2
    exit 1
fi

if grep -qx './manifest.json' <<<"$listing"; then
    manifest="$(mktemp "${TMPDIR:-/tmp}/promptdb-manifest.XXXXXX")"
    trap 'rm -f "$manifest"' EXIT
    tar -xzf "$ARCHIVE" -O ./manifest.json >"$manifest"
    echo "archive contents:"
    "$PY" -c 'import json,sys; data=json.load(open(sys.argv[1])); print(" ", data["created_utc"]); print("  " + ", ".join(f"{k}={v}" for k, v in data["tables"].items()))' "$manifest"
fi

if [[ "$DRY_RUN" -eq 1 ]]; then
    echo "dry run: $(wc -l <<<"$listing" | tr -d ' ') members, nothing written"
    exit 0
fi

label="$(date -u +%Y%m%d-%H%M%SZ)"
if [[ -d "$DATA_DIR" ]] && [[ -n "$(ls -A "$DATA_DIR" 2>/dev/null)" ]]; then
    if [[ "$FORCE" -ne 1 ]]; then
        echo "restore.sh: $DATA_DIR is not empty." >&2
        echo "  stop the app, then re-run with --force to move it to ${DATA_DIR}.before-restore.$label" >&2
        exit 1
    fi
    kept="${DATA_DIR}.before-restore.$label"
    echo "moving the current library to $kept"
    mv "$DATA_DIR" "$kept"
fi

mkdir -p "$DATA_DIR"
tar -xzf "$ARCHIVE" -C "$DATA_DIR"
# A WAL pair left over from another database would shadow the restored one.
rm -f "$DATA_DIR/library.db-wal" "$DATA_DIR/library.db-shm"

echo "restored into $DATA_DIR"
"$PY" - "$DATA_DIR/library.db" <<'PYCODE'
import sqlite3
import sys

conn = sqlite3.connect(sys.argv[1])
report = conn.execute("PRAGMA integrity_check").fetchone()
if not report or report[0] != "ok":
    raise SystemExit(f"restore.sh: the restored database reports: {report}")
items = conn.execute("SELECT COUNT(*) FROM media_items").fetchone()[0]
groups = conn.execute("SELECT COUNT(*) FROM groups").fetchone()[0]
tags = conn.execute("SELECT COUNT(*) FROM tags").fetchone()[0]
conn.close()
print(f"  database ok: items={items}, groups={groups}, tags={tags}")
PYCODE

echo "next: docker compose up -d   (then check the feed and make a fresh backup)"
