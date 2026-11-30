"""Prompt extraction from image metadata (A1111 ``parameters``, ComfyUI JSON).

This is a convenience layer: extracted values are only used to pre-fill fields
the user left empty, and the raw string is always kept in ``extra_parameters``.
"""

from __future__ import annotations

import json
import logging
import re
import struct
import zlib
from dataclasses import asdict, dataclass, field
from pathlib import Path

log = logging.getLogger("promptdb.metadata")

_MAX_TEXT = 64 * 1024


@dataclass
class PromptHints:
    prompt: str = ""
    negative_prompt: str = ""
    model_name: str = ""
    seed: str = ""
    sampler: str = ""
    steps: int | None = None
    cfg_scale: float | None = None
    extra: dict = field(default_factory=dict)

    def as_json(self) -> str:
        return json.dumps(self.extra, ensure_ascii=False) if self.extra else ""

    def any_hint(self) -> bool:
        return bool(self.prompt or self.negative_prompt or self.model_name or self.extra)


def extract(path: Path) -> PromptHints:
    hints = PromptHints()
    for keyword, text in _read_text_blocks(path):
        key = keyword.lower()
        if key in ("parameters", "comment", "imagedescription", "xmp-dc:description"):
            _merge_a1111(hints, text)
        elif key in ("prompt", "workflow") and text.lstrip().startswith("{"):
            _merge_comfyui(hints, text)
        elif key == "negative_prompt":
            hints.negative_prompt = hints.negative_prompt or text[:_MAX_TEXT]
    return hints


# --------------------------------------------------------------------- readers
def text_blocks(path: Path) -> list[tuple[str, str]]:
    """Every text block a still image carries, as ``(keyword, payload)`` pairs.

    A reader never raises: an unreadable or malformed file simply carries no
    hints, because a missing convenience must not fail the upload it belongs to.
    """
    return _read_text_blocks(path)


def _read_text_blocks(path: Path) -> list[tuple[str, str]]:
    try:
        if _looks_like_png(path):
            return _png_text_chunks(path)
        if _looks_like_jpeg(path):
            return _jpeg_text_blocks(path)
    except (OSError, zlib.error, ValueError) as exc:
        log.info("metadata extraction failed for %s: %s", path.name, exc)
    return []


def _looks_like_png(path: Path) -> bool:
    with path.open("rb") as handle:
        return handle.read(8) == b"\x89PNG\r\n\x1a\n"


def _looks_like_jpeg(path: Path) -> bool:
    with path.open("rb") as handle:
        return handle.read(3) == b"\xff\xd8\xff"


def _png_text_chunks(path: Path) -> list[tuple[str, str]]:
    blocks: list[tuple[str, str]] = []
    text_chunks = {b"tEXt", b"zTXt", b"iTXt"}
    with path.open("rb") as handle:
        handle.read(8)
        while True:
            header = handle.read(8)
            if len(header) < 8:
                break
            length = int.from_bytes(header[:4], "big")
            kind = header[4:8]
            if length > 4 * 1024 * 1024:
                break
            if kind in text_chunks:
                payload = handle.read(length)
                handle.read(4)
                block = _decode_png_text(kind, payload)
                if block:
                    blocks.append(block)
            else:
                handle.seek(length, 1)  # skip IDAT/pixels without buffering them
                handle.read(4)
                if kind == b"IEND":
                    break
            if handle.tell() > 40 * 1024 * 1024:
                break
    return blocks


def _decode_png_text(kind: bytes, payload: bytes) -> tuple[str, str] | None:
    keyword, rest = _split1(payload)
    if not rest:
        return None
    try:
        if kind == b"tEXt":
            return keyword.decode("latin-1"), rest.decode("latin-1", "replace")
        if kind == b"zTXt":
            return keyword.decode("latin-1"), zlib.decompress(rest[1:]).decode("latin-1", "replace")
        # iTXt: compression flag, compression method, language, translated text, text
        compression_flag = rest[0]
        rest = rest[2:]
        _language, rest = _split1(rest)
        _translated, rest = _split1(rest)
        data = zlib.decompress(rest) if compression_flag == 1 else rest
        return keyword.decode("utf-8", "replace"), data.decode("utf-8", "replace")
    except (zlib.error, ValueError, IndexError):
        return None


def _split1(payload: bytes) -> tuple[bytes, bytes]:
    keyword, _, rest = payload.partition(b"\x00")
    return keyword, rest


def _jpeg_text_blocks(path: Path) -> list[tuple[str, str]]:
    blocks: list[tuple[str, str]] = []
    limit = 512 * 1024
    with path.open("rb") as handle:
        head = handle.read(limit)
    index = 2
    while index + 4 < len(head):
        if head[index] != 0xFF:
            break
        marker = head[index + 1]
        size = struct.unpack(">H", head[index + 2 : index + 4])[0]
        segment = head[index + 4 : index + 2 + size]
        if marker == 0xFE:  # COM
            blocks.append(("comment", segment.decode("latin-1", "replace")))
        elif marker == 0xE1 and segment[:4] == b"http":
            blocks.append(("xmp", segment.decode("latin-1", "replace")))
        elif marker in (0xDA, 0xD9):
            break
        index += 2 + size
    for keyword, text in list(blocks):
        if keyword == "xmp":
            for match in re.finditer(r'param:parameters="([^"]*)"', text):
                blocks.append(("parameters", match.group(1).replace("&amp;", "&").replace("&quot;", '"')))
    return blocks


# ---------------------------------------------------------------------- merge
def _merge_a1111(hints: PromptHints, raw: str) -> None:
    raw = raw.strip()
    if not raw:
        return
    hints.extra.setdefault("parameters", raw[:_MAX_TEXT])
    lines = raw.split("\n")
    parameters_line = ""
    if len(lines) > 1 and _looks_like_parameter_line(lines[-1]):
        parameters_line = lines[-1]
        lines = lines[:-1]

    prompt_parts: list[str] = []
    negative_parts: list[str] = []
    target = prompt_parts
    for line in lines:
        if line.lower().startswith("negative prompt:"):
            target = negative_parts
            line = line.split(":", 1)[1]
        target.append(line)

    hints.prompt = hints.prompt or "\n".join(prompt_parts).strip()[:_MAX_TEXT]
    hints.negative_prompt = hints.negative_prompt or "\n".join(negative_parts).strip()[:_MAX_TEXT]

    if not parameters_line:
        return
    for chunk in _split_parameters(parameters_line):
        key, _, value = chunk.partition(":")
        key = key.strip().lower()
        value = value.strip()
        if not value:
            continue
        if key == "steps":
            hints.steps = _to_int(value, hints.steps)
        elif key == "cfg scale":
            hints.cfg_scale = _to_float(value, hints.cfg_scale)
        elif key == "seed":
            hints.seed = hints.seed or value[:64]
        elif key == "sampler":
            hints.sampler = hints.sampler or value[:64]
        elif key in ("model", "model name"):
            hints.model_name = hints.model_name or value[:120]
        else:
            hints.extra.setdefault(key, value[:256])


def _looks_like_parameter_line(line: str) -> bool:
    return bool(re.search(r"(^|, )Steps:", line)) and ", " in line


def _split_parameters(line: str) -> list[str]:
    chunks = line.split(", ")
    merged: list[str] = []
    for chunk in chunks:
        if merged and ":" not in chunk and ":" in merged[-1]:
            merged[-1] = f"{merged[-1]}, {chunk}"
        else:
            merged.append(chunk)
    return merged


def _merge_comfyui(hints: PromptHints, raw: str) -> None:
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return
    if not isinstance(payload, dict):
        return
    texts: list[str] = []
    models: list[str] = []
    for node in payload.values():
        if not isinstance(node, dict):
            continue
        class_type = node.get("class_type")
        inputs = node.get("inputs") or {}
        if class_type == "CLIPTextEncode" and isinstance(inputs.get("text"), str):
            texts.append(inputs["text"])
        if class_type in ("CheckpointLoaderSimple", "CheckpointLoader") and isinstance(inputs.get("ckpt_name"), str):
            models.append(inputs["ckpt_name"])
    if texts:
        longest = max(texts, key=len)
        hints.prompt = hints.prompt or longest.strip()[:_MAX_TEXT]
    if models:
        hints.model_name = hints.model_name or models[0]
    hints.extra["comfyui"] = True


def _to_int(value: str, fallback: int | None) -> int | None:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return fallback


def _to_float(value: str, fallback: float | None) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return fallback


def hints_to_dict(hints: PromptHints) -> dict:
    return asdict(hints)
