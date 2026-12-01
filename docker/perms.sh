#!/bin/sh
# One job, once per start: make the two bind mounts belong to the uid the application
# container runs as, then exit.
#
# A bind mount keeps the owner it has on the host. The folders a person created next to
# docker-compose.yml belong to their own uid; the folders compose invents for a missing
# mount belong to root. The application container is deliberately not root and cannot
# repair that, so this runs as root in a container that exists only for these lines.
#
# Ownership is left alone when it already matches, so a library with a hundred thousand
# files is not walked through at every start, and when PROMPTDB_CHOWN=false is set — for
# a host where something else is supposed to own the folders.
set -eu

uid="${PROMPTDB_UID:-1000}"
gid="${PROMPTDB_GID:-1000}"

if [ "${PROMPTDB_CHOWN:-true}" != "true" ]; then
    echo "perms: PROMPTDB_CHOWN=false, leaving the mounted folders as they are"
    exit 0
fi

for folder in "${PROMPTDB_DATA_DIR:-/data}" "${PROMPTDB_BACKUP_DIR:-/backups}"; do
    if [ ! -d "$folder" ]; then
        continue
    fi
    owner="$(stat -c '%u:%g' "$folder")"
    if [ "$owner" = "$uid:$gid" ]; then
        continue
    fi
    echo "perms: $folder is owned by $owner, chown -R to $uid:$gid"
    if ! chown -R "$uid:$gid" "$folder"; then
        echo "perms: chown failed for $folder (a read-only mount?) — promptdb will report what it cannot write" >&2
    fi
done
