"""ComfyUI workflow recovered from a stored original.

ComfyUI writes two JSON blocks into everything it outputs: ``workflow`` (the
editor graph — nodes, links, groups) and ``prompt`` (the API form of the same
run). A PNG carries them as text chunks, a video as container metadata, so the
library can hand the whole run back instead of asking the user to rebuild it.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from . import containers, metadata

log = logging.getLogger("promptdb.workflow")

# The graph is what should be re-opened in the editor; the API prompt is only a
# fallback for nodes that store the run without the graph.
KEYS = ("workflow", "prompt")
# The image reader refuses chunks beyond this size, so a graph larger than it is
# out of reach anyway; refusing to serve it beats serving a truncated document.
MAX_BLOCK_BYTES = 4 * 1024 * 1024


@dataclass(frozen=True)
class Workflow:
    text: str
    kind: str

    def summary(self) -> dict:
        return {"kind": self.kind, "bytes": len(self.text.encode("utf-8"))}


def extract(path: Path) -> Workflow | None:
    """The stored workflow of a material, or None when the file carries none."""
    blocks = metadata.text_blocks(path) + containers.user_text_blocks(path)
    if not blocks:
        return None

    by_key: dict[str, str] = {}
    for keyword, text in blocks:
        key = keyword.lower()
        if key not in KEYS or key in by_key:
            continue
        cleaned = text.strip()
        if not cleaned.startswith("{"):
            continue
        if len(cleaned.encode("utf-8")) > MAX_BLOCK_BYTES:
            log.info("workflow block in %s is too large to serve", path.name)
            continue
        by_key[key] = cleaned

    for key in KEYS:
        if key in by_key:
            return Workflow(text=by_key[key], kind=key)
    return None
