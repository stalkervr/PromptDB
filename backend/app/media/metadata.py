"""Prompt extraction from the metadata a file carries.

Three writers are understood: A1111 style ``parameters`` text, ComfyUI graphs
(the API prompt and the editor graph, in an image chunk or in a video container),
and the JSON block custom save nodes write for themselves. This is a convenience
layer: extracted values only pre-fill fields the user left empty, and the raw
text is always kept in ``extra_parameters``.
"""

from __future__ import annotations

import json
import logging
import re
import struct
import zlib
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import containers, graph

log = logging.getLogger("promptdb.metadata")

_MAX_TEXT = 64 * 1024
#: prompts are stored in a column the API also caps at this length
_MAX_PROMPT = 32_000
#: a custom block keeps its own names, so values are stored under their path
_CUSTOM_EXTRA = 30
#: longer than this a value belongs to the workflow, not to a parameter list
_CUSTOM_VALUE = 512

_A1111_KEYS = ("parameters", "comment", "imagedescription", "xmp-dc:description")
#: ComfyUI documents, the authoritative prompt form before the editor graph
_GRAPH_KEYS = ("prompt", "workflow")
#: what a custom save node says about its own run
_CUSTOM_KEYS = ("comfy_metadata", "metadata")
_CUSTOM_POSITIVE = ("positive", "positiveprompt", "prompt")
_CUSTOM_NEGATIVE = ("negative", "negativeprompt")
_CUSTOM_MODEL = ("model", "modelname", "name", "unetname", "ckptname", "checkpointname")
_CUSTOM_SAMPLER = ("sampler", "samplename", "sampler1")
_CUSTOM_CFG = ("cfg", "cfgscale")
_CUSTOM_LORA = ("lora", "loras", "loranames")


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
    """Generation hints of a material; a file that carries none yields nothing.

    Sources are read in order of how much they can be trusted for the run that
    produced the file, and each one only fills what is still empty. A custom save
    node is last on purpose: it can name the text its own graph leaves implicit.
    """
    hints = PromptHints()
    blocks: dict[str, list[str]] = {}
    for keyword, text in _all_blocks(path):
        blocks.setdefault(keyword.lower(), []).append(text)

    for key in _A1111_KEYS:
        for raw in blocks.get(key, []):
            _merge_a1111(hints, raw)
    for key in _GRAPH_KEYS:
        for raw in blocks.get(key, []):
            if raw.lstrip().startswith("{"):
                _merge_graph(hints, graph.facts(raw))
    for key in _CUSTOM_KEYS:
        for raw in blocks.get(key, []):
            _merge_custom(hints, raw)
    for raw in blocks.get("negative_prompt", []):
        hints.negative_prompt = hints.negative_prompt or raw.strip()[:_MAX_PROMPT]
    return hints


def _all_blocks(path: Path) -> list[tuple[str, str]]:
    try:
        return text_blocks(path) + containers.user_text_blocks(path)
    except (OSError, ValueError) as exc:
        log.info("metadata blocks of %s could not be read: %s", path.name, exc)
        return []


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


def _merge_graph(hints: PromptHints, found: graph.GraphFacts) -> None:
    if not found.any_fact():
        return
    hints.prompt = hints.prompt or found.prompt[:_MAX_PROMPT]
    hints.negative_prompt = hints.negative_prompt or found.negative_prompt[:_MAX_PROMPT]
    hints.model_name = hints.model_name or found.model_name[:120]
    hints.seed = hints.seed or found.seed[:64]
    hints.sampler = hints.sampler or found.sampler[:64]
    hints.steps = hints.steps if hints.steps is not None else found.steps
    hints.cfg_scale = hints.cfg_scale if hints.cfg_scale is not None else found.cfg_scale
    hints.extra.setdefault("comfyui", True)
    if found.scheduler:
        hints.extra.setdefault("scheduler", found.scheduler[:64])
    if found.loras:
        hints.extra.setdefault("lora", found.loras[:_CUSTOM_EXTRA])


def _merge_custom(hints: PromptHints, raw: str) -> None:
    """The JSON block a custom save node writes about its own run.

    Custom nodes describe a run in their own words, so the mapping follows key
    names at any depth: ``text_encoder.positive`` becomes the prompt and
    ``sampler.cfg`` the CFG scale, while everything else keeps its path and is
    stored as an extra parameter.
    """
    try:
        document = json.loads(raw)
    except json.JSONDecodeError:
        return
    if not isinstance(document, dict):
        return

    for path, value in _flatten(document):
        key = _normalized(path.split(".")[-1])
        where = _normalized(path)
        if not key:
            continue
        if key in _CUSTOM_LORA and isinstance(value, list):
            hints.extra.setdefault("lora", [str(item)[:120] for item in value[:_CUSTOM_EXTRA]])
            continue
        if isinstance(value, (dict, list)):
            continue
        if key in _CUSTOM_POSITIVE and "llm" not in where:
            hints.prompt = hints.prompt or str(value).strip()[:_MAX_PROMPT]
        elif key in _CUSTOM_NEGATIVE:
            hints.negative_prompt = hints.negative_prompt or str(value).strip()[:_MAX_PROMPT]
        elif where in _CUSTOM_MODEL:
            hints.model_name = hints.model_name or str(value).strip()[:120]
        elif key == "seed":
            hints.seed = hints.seed or str(value).strip()[:64]
        elif key == "steps":
            hints.steps = hints.steps if hints.steps is not None else _to_int(str(value), hints.steps)
        elif key in _CUSTOM_CFG:
            hints.cfg_scale = hints.cfg_scale if hints.cfg_scale is not None else _to_float(str(value), hints.cfg_scale)
        elif key in _CUSTOM_SAMPLER:
            hints.sampler = hints.sampler or str(value).strip()[:64]
        elif len(str(value)) <= _CUSTOM_VALUE:
            hints.extra.setdefault(path, value)


def _flatten(document: dict) -> list[tuple[str, object]]:
    """Leaf values of a JSON object as ``(dotted.path, value)`` pairs."""
    leaves: list[tuple[str, object]] = []

    def walk(node: object, path: str) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                name = str(key).strip()
                if not name:
                    continue
                walk(value, f"{path}.{name}" if path else name)
            return
        if isinstance(node, (list, tuple)):
            scalars = [item for item in node if not isinstance(item, (dict, list))]
            if scalars:
                leaves.append((path, node))
            for index, item in enumerate(node):
                if isinstance(item, dict):
                    walk(item, f"{path}[{index}]")
            return
        if path and isinstance(node, (str, int, float, bool)) and str(node).strip():
            leaves.append((path, node))

    walk(document, "")
    return leaves


def _normalized(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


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
