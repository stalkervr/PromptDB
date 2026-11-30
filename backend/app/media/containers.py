"""ISO base media file format reading (MP4/MOV).

`ffprobe` supplies dimensions and duration, but the container also carries user
metadata, which is where ComfyUI hides a whole workflow. Reading the atoms
directly keeps that text available on a host without ffmpeg installed, and it is
the same reader the video probe falls back to.
"""

from __future__ import annotations

import struct
from pathlib import Path

_MAX_BODY = 8 * 1024 * 1024
# Boxes worth descending into while looking for something further down the tree.
_DESCEND = (b"moov", b"trak", b"mdia", b"minf", b"stbl", b"udta", b"meta", b"ilst", b"keys")
# Fullbox/field prefixes that are not child boxes: version+flags, plus the entry
# count of `keys`. Without skipping them the child scan reads garbage.
_PREFIX = {b"meta": 4, b"keys": 8}


def box(name: bytes, payload: bytes) -> bytes:
    """Helper used by tests to build tiny containers."""
    return struct.pack(">I", len(payload) + 8) + name + payload


def find_box(handle, file_size: int, box_type: bytes, start: int, end: int, depth_left: int):
    """Seek to a box of ``box_type`` below [start, end); returns (payload_start, payload_size)."""
    offset = start
    while offset + 8 <= end:
        handle.seek(offset)
        header = handle.read(8)
        if len(header) < 8:
            return None, None
        box_size = int.from_bytes(header[:4], "big")
        name = header[4:8]
        if box_size == 1:
            extended = handle.read(8)
            if len(extended) < 8:
                return None, None
            box_size = int.from_bytes(extended, "big")
            header_size = 16
        else:
            header_size = 8
        if box_size < header_size or offset + box_size > end:
            return None, None
        if name == box_type:
            return offset + header_size, box_size - header_size
        if depth_left > 0 and name in _DESCEND:
            prefix = _PREFIX.get(name, 0)
            inner_start, inner_size = find_box(handle, file_size, box_type, offset + header_size + prefix, offset + box_size, depth_left - 1)
            if inner_start is not None:
                return inner_start, inner_size
        offset += box_size
    return None, None


def iter_boxes(body: bytes, box_type: bytes, depth_left: int, offset: int = 0, size: int | None = None):
    """Yield ``(payload_start, payload_size)`` for every box of a type inside ``body``."""
    if size is None:
        size = len(body)
    cursor = offset
    while cursor + 8 <= offset + size:
        box_size = int.from_bytes(body[cursor : cursor + 4], "big")
        name = body[cursor + 4 : cursor + 8]
        header_size = 8
        if box_size == 1:
            box_size = int.from_bytes(body[cursor + 8 : cursor + 16], "big")
            header_size = 16
        if box_size < header_size or cursor + box_size > offset + size:
            return
        if name == box_type:
            yield cursor + header_size, box_size - header_size
        elif depth_left > 0 and name in _DESCEND:
            prefix = _PREFIX.get(name, 0)
            yield from iter_boxes(body, box_type, depth_left - 1, cursor + header_size + prefix, box_size - header_size - prefix)
        cursor += box_size


def iter_children(body: bytes, offset: int = 0, size: int | None = None):
    """Yield ``(name, payload_start, payload_size)`` for the direct children of a box body."""
    if size is None:
        size = len(body)
    cursor = offset
    while cursor + 8 <= offset + size:
        box_size = int.from_bytes(body[cursor : cursor + 4], "big")
        if box_size == 1:
            box_size = int.from_bytes(body[cursor + 8 : cursor + 16], "big")
            header_size = 16
        else:
            header_size = 8
        if box_size < header_size or cursor + box_size > offset + size:
            return
        yield body[cursor + 4 : cursor + 8], cursor + header_size, box_size - header_size
        cursor += box_size


def user_text_blocks(path: Path) -> list[tuple[str, str]]:
    """User metadata of a QuickTime/ISO container as ``(keyword, text)`` pairs.

    ffmpeg writes its metadata into ``moov > udta > meta`` as two children:
    ``keys``, a list of ``<size>mdta<name>`` entries whose position is the key
    index, and ``ilst``, whose entry names are those indexes instead of four
    character codes. The text itself sits in a ``data`` atom inside the entry, so
    the two halves have to be joined by hand.
    """
    body = _moov_body(path)
    if body is None:
        return []

    blocks: list[tuple[str, str]] = []
    for _udta_name, udta_start, udta_size in iter_children(body):
        for _meta_name, meta_start, meta_size in iter_children(body, udta_start, udta_size):
            children = (meta_start + _PREFIX[b"meta"], meta_size - _PREFIX[b"meta"])
            names = _key_names(body, *children)
            for _child_name, child_start, child_size in iter_children(body, *children):
                for entry_name, entry_start, entry_size in iter_children(body, child_start, child_size):
                    text = _data_text(body, entry_start, entry_size)
                    if text:
                        blocks.append((_entry_key(entry_name, names), text))
    return blocks


def _moov_body(path: Path) -> bytes | None:
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            start, length = find_box(handle, size, b"moov", 0, size, depth_left=1)
            if start is None:
                return None
            handle.seek(start)
            return handle.read(min(length, _MAX_BODY))
    except OSError:
        return None


def _key_names(body: bytes, offset: int, size: int) -> list[str]:
    for name, start, length in iter_children(body, offset, size):
        if name != b"keys":
            continue
        return [
            body[payload : payload + payload_size].decode("utf-8", "replace")
            for _entry, payload, payload_size in iter_children(body, start + _PREFIX[b"keys"], length - _PREFIX[b"keys"])
        ]
    return []


def _entry_key(name: bytes, names: list[str]) -> str:
    if len(name) == 4:
        index = int.from_bytes(name, "big")
        if 1 <= index <= len(names):
            return names[index - 1]
        # An all-numeric four character code that indexes nothing is still a key.
        if name.strip(b"\x00").isdigit():
            return ""
        printable = all(0x20 <= byte < 0x7F for byte in name)
        if printable:
            return name.decode("latin-1")
        return ""
    return name.strip(b"\x00").decode("latin-1", "replace")


def _data_text(body: bytes, offset: int, size: int) -> str:
    """Payload of the ``data`` atom inside a metadata entry (type + locale, then text)."""
    for name, start, length in iter_children(body, offset, size):
        if name != b"data" or length < 8:
            continue
        payload = body[start + 8 : start + length]
        return payload.decode("utf-8", "replace")
    return ""
