"""Video metadata and preview frames.

`ffprobe`/`ffmpeg` are used when present (the Docker image ships them). Without
them the app still works: MP4/MOV dimensions and duration are read straight from
the container atoms, and the preview simply falls back to nothing.
"""

from __future__ import annotations

import json
import logging
import shutil
import struct
import subprocess
from dataclasses import dataclass
from pathlib import Path

from ..config import Config

log = logging.getLogger("promptdb.videos")

_TIMEOUT = 60


@dataclass
class VideoInfo:
    duration: float | None = None
    width: int | None = None
    height: int | None = None
    source: str = "none"


def ffprobe_available(config: Config) -> bool:
    return shutil.which(config.ffprobe_path) is not None


def probe(config: Config, path: Path) -> VideoInfo:
    info = _probe_with_ffprobe(config, path)
    if info is not None:
        return info
    parsed = _parse_mp4(path)
    if parsed is not None:
        return parsed
    return VideoInfo(source="none")


def make_preview(config: Config, source: Path, target: Path, max_edge: int = 640) -> bool:
    """Extract one frame as a JPEG preview. Returns False when unavailable."""
    if shutil.which(config.ffmpeg_path) is None:
        log.info("ffmpeg not installed; skipping video preview for %s", source.name)
        return False
    command = [
        config.ffmpeg_path,
        "-nostdin",
        "-loglevel",
        "error",
        "-ss",
        "00:00:01",
        "-i",
        str(source),
        "-frames:v",
        "1",
        "-vf",
        f"scale=min(iw\\,{max_edge}):min(ih\\,{max_edge}):force_original_aspect_ratio=decrease",
        "-y",
        str(target),
    ]
    try:
        completed = subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=_TIMEOUT)
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("ffmpeg preview failed: %s", exc)
        return False
    if completed.returncode != 0 or not target.is_file() or target.stat().st_size == 0:
        log.warning("ffmpeg produced no preview frame: %s", (completed.stderr or b"")[:200].decode("utf-8", "replace"))
        if target.is_file():
            target.unlink(missing_ok=True)
        return False
    return True


def _probe_with_ffprobe(config: Config, path: Path) -> VideoInfo | None:
    if shutil.which(config.ffprobe_path) is None:
        return None
    command = [config.ffprobe_path, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)]
    try:
        completed = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=_TIMEOUT)
    except (OSError, subprocess.SubprocessError) as exc:  # pragma: no cover - environment specific
        log.warning("ffprobe failed: %s", exc)
        return None
    if completed.returncode != 0:
        return None
    try:
        payload = json.loads(completed.stdout.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):  # pragma: no cover
        return None

    duration: float | None = None
    width = height = None
    for stream in payload.get("streams", []):
        if stream.get("codec_type") == "video" and width is None:
            width = _to_int(stream.get("width"))
            height = _to_int(stream.get("height"))
            duration = duration or _to_float(stream.get("duration"))
    format_info = payload.get("format") or {}
    duration = duration or _to_float(format_info.get("duration"))
    if duration is None and width is None:
        return None
    return VideoInfo(duration=duration, width=width, height=height, source="ffprobe")


def _parse_mp4(path: Path) -> VideoInfo | None:
    """Minimal ISO BMFF reader: moov/mvhd (duration) + trak/tkhd (dimensions)."""
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            moov_offset, moov_size = _find_box(handle, size, b"moov", 0, size, depth_left=1)
            if moov_offset is None:
                return None
            handle.seek(moov_offset)
            body = handle.read(min(moov_size, 8 * 1024 * 1024))
    except OSError:  # pragma: no cover
        return None

    duration: float | None = None
    width = height = None
    for mvhd in _iter_boxes(body, b"mvhd", depth_left=3):
        info = _read_mvhd(body[mvhd[0] : mvhd[0] + mvhd[1]])
        if info:
            duration = info
            break
    for tkhd_start, tkhd_size in _iter_boxes(body, b"tkhd", depth_left=3):
        dims = _read_tkhd(body[tkhd_start : tkhd_start + tkhd_size])
        if dims:
            width, height = dims
            break
    if duration is None and width is None:
        return None
    return VideoInfo(duration=duration, width=width, height=height, source="container")


def _find_box(handle, file_size: int, box_type: bytes, start: int, end: int, depth_left: int):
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
            offset_header = 16
        else:
            offset_header = 8
        if box_size < offset_header or offset + box_size > end:
            return None, None
        if name == box_type:
            return offset + offset_header, box_size - offset_header
        if depth_left > 0 and name in (b"moov", b"trak", b"mdia", b"minf", b"stbl"):
            inner_offset, inner_size = _find_box(handle, file_size, box_type, offset + offset_header, offset + box_size, depth_left - 1)
            if inner_offset is not None:
                return inner_offset, inner_size
        offset += box_size
    return None, None


def _iter_boxes(body: bytes, box_type: bytes, depth_left: int, offset: int = 0, size: int | None = None):
    if size is None:
        size = len(body)
    cursor = offset
    while cursor + 8 <= offset + size:
        box_size = int.from_bytes(body[cursor : cursor + 4], "big")
        name = body[cursor + 4 : cursor + 8]
        header = 8
        if box_size == 1:
            box_size = int.from_bytes(body[cursor + 8 : cursor + 16], "big")
            header = 16
        if box_size < header or cursor + box_size > offset + size:
            return
        if name == box_type:
            yield cursor + header, box_size - header
        elif depth_left > 0 and name in (b"trak", b"mdia", b"minf", b"stbl", b"udta"):
            yield from _iter_boxes(body, box_type, depth_left - 1, cursor + header, box_size - header)
        cursor += box_size


def _read_mvhd(body: bytes) -> float | None:
    if len(body) < 8:
        return None
    version = body[0]
    if version == 1:
        if len(body) < 4 + 8 + 8 + 4 + 8:
            return None
        timescale = int.from_bytes(body[20:24], "big")
        duration = int.from_bytes(body[24:32], "big")
    else:
        if len(body) < 4 + 4 + 4 + 4 + 4:
            return None
        timescale = int.from_bytes(body[12:16], "big")
        duration = int.from_bytes(body[16:20], "big")
    if not timescale:
        return None
    return round(duration / timescale, 3)


def _read_tkhd(body: bytes) -> tuple[int, int] | None:
    if len(body) < 4:
        return None
    version = body[0]
    base = 4 + (32 if version == 1 else 20)  # version/flags + timestamps + id + duration
    if len(body) < base + 16 + 36 + 8:
        return None
    width_raw = int.from_bytes(body[base + 16 + 36 : base + 16 + 40], "big")
    height_raw = int.from_bytes(body[base + 16 + 40 : base + 16 + 44], "big")
    width, height = width_raw >> 16, height_raw >> 16
    if width == 0 or height == 0:
        return None
    return width, height


def _to_int(value) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _to_float(value) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return round(result, 3) if result > 0 else None


def box(name: bytes, payload: bytes) -> bytes:
    """Helper used by tests to build tiny containers."""
    return struct.pack(">I", len(payload) + 8) + name + payload
