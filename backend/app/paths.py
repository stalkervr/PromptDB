"""Which folders this process may really write into, and what to say when it may not.

A container sees its own filesystem. The disk an operator chose on the host is reachable
only through the folders the stack mounts, so a path typed into the first-run window or
into Settings is a path *inside* the container — and a bare
``[Errno 13] Permission denied: '/mnt/data_2'`` says nothing about that. Both places name
the folders that do work here instead, and the error keeps the original reason.

Nothing here restricts a path; it only describes what is available. Whether a folder can
be created and written is still decided by the operating system at the moment it is asked.
"""

from __future__ import annotations

import errno
import os
from pathlib import Path

from .errors import ValidationError

# A path that exists but belongs to somebody else, and a read-only mount, are the two the
# operator can act on; anything else (a name too long, a file in the way) is clearer as it is.
DENIED = {errno.EACCES, errno.EPERM, errno.EROFS}

#: what a container leaves behind: podman writes its own file, cgroup v1 names the runtime
#: (cgroup v2 usually says nothing at all, hence the files first)
_CONTAINER_FILES = ("/.dockerenv", "/run/.containerenv")
_CONTAINER_WORDS = ("docker", "containerd", "kubepods", "podman", "lxc")


def in_container() -> bool:
    """Best effort answer to "does this process live inside a container?".

    A host operator chooses the library and the copy folder freely, so the first-run window
    asks for both. Inside a container those two folders *are* the mounts: the image fixes
    them, and a folder the window is given outside them cannot be created. That is why the
    folders are declared fixed here by default — ``PROMPTDB_FIXED_FOLDERS`` overrides the
    guess in both directions, so a deployment that mounts a whole disk and lets the app pick
    a subfolder can still be asked.
    """
    if any(os.path.exists(marker) for marker in _CONTAINER_FILES):
        return True
    try:
        with open("/proc/1/cgroup", encoding="utf-8") as handle:
            markers = handle.read(4096)
    except OSError:
        return False
    return any(word in markers for word in _CONTAINER_WORDS)


def writable_roots(app) -> list[str]:
    """The folders that hold a library or a copy and can be written by this process.

    These are the two the deployment was started with — in Docker they are exactly the
    bind mounts — which is the answer an operator needs when a typed path is refused.
    """
    found: set[str] = set()
    for candidate in (app.config.data_dir, app.config.backup_dir):
        folder = _deepest_existing_dir(candidate)
        if folder is not None and os.access(folder, os.W_OK | os.X_OK):
            found.add(str(folder))
    return sorted(found)


def creation_problem(app, what: str, path: Path, exc: OSError) -> ValidationError:
    """Wrap a refused ``mkdir()`` in the sentence that makes it fixable."""
    message = f"the {what} cannot be created: {exc}"
    if exc.errno in DENIED:
        roots = writable_roots(app)
        if roots:
            message += (
                f" — uid {os.getuid()} may not create folders there. The folders this process writes to are: "
                f"{', '.join(roots)}. In a container the disk is chosen on the host, by the mounted folders "
                "of the x-folders: block in docker-compose.yml, not here."
            )
    return ValidationError(message)


def _deepest_existing_dir(path: Path) -> Path | None:
    """The folder itself or the closest ancestor that exists — where a mkdir would happen."""
    for candidate in (path, *path.parents):
        if candidate.is_dir():
            return candidate
    return None
