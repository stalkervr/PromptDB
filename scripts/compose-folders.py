#!/usr/bin/env python3
"""Print the host folders that docker-compose.yml mounts as /data and /backups.

Why this script exists: docker-compose.yml is the one place where a disk is chosen,
yet the host-side commands (make dirs, backup, restore, previews, perms) need the same
two paths. Reading them out of the compose file keeps a single answer instead of two
files that drift apart, which is how a backup used to be written of a library the
container never serves.

Usage:
    scripts/compose-folders.py [--file docker-compose.yml]

Prints the folder mounted as /data and the one mounted as /backups, one per line.
Exits with status 1 and a message when the stack mounts something else - a named
volume is a legitimate choice - and the caller then passes the paths by hand.
"""

from __future__ import annotations

import argparse
import os
import re
import sys

MOUNT = re.compile(r"^\s*-\s*([^:\s]+):(/data|/backups)\s*$")


def folders(text: str) -> dict[str, str]:
    """Container path -> host folder, for the two folders the app runs on."""
    found: dict[str, str] = {}
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        match = MOUNT.match(line)
        if not match:
            continue
        host, container = match.groups()
        if not host.startswith(("/", ".")):
            continue  # promptdb-data:/data is a named volume, not a host folder
        found[container] = host
    return found


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="print the host side of the /data and /backups mounts")
    parser.add_argument("--file", default="docker-compose.yml", help="compose file to read")
    args = parser.parse_args(argv)

    try:
        text = open(args.file, encoding="utf-8").read()
    except OSError as error:
        print(f"compose-folders.py: cannot read {args.file}: {error}", file=sys.stderr)
        return 1

    found = folders(text)
    missing = [container for container in ("/data", "/backups") if container not in found]
    if missing:
        print(
            f"compose-folders.py: {', '.join(missing)} is not mounted from a host folder in {args.file}",
            file=sys.stderr,
        )
        return 1

    base = os.path.dirname(os.path.abspath(args.file))
    for container in ("/data", "/backups"):
        host = found[container]
        print(host if os.path.isabs(host) else os.path.normpath(os.path.join(base, host)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
