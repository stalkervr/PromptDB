#!/usr/bin/env python3
"""Fill a fresh library with demo material (README quickstart, spec §16 warm-up).

Images are generated locally and carry A1111-style ``parameters`` text, so the
import path that extracts prompts from metadata is exercised for real. By
default the files are uploaded to a running instance; ``--write-only DIR`` just
drops them on disk together with a manifest of the items they would create.

    python3 scripts/seed_demo.py --count 24
    python3 scripts/seed_demo.py --base-url http://127.0.0.1:8765 --username admin
    python3 scripts/seed_demo.py --write-only /tmp/demo --count 6
"""

from __future__ import annotations

import argparse
import base64
import getpass
import json
import os
import random
import sys
import io
import urllib.error
import urllib.request
from pathlib import Path

try:  # generating demo art needs Pillow, the server itself runs without it for videos
    from PIL import Image, ImageDraw
    from PIL.PngImagePlugin import PngInfo
except ImportError:  # pragma: no cover
    Image = ImageDraw = PngInfo = None

BOUNDARY = "PromptDBSeedBoundary"

PROMPTS = [
    ("a red fox in the snow, ultra detailed, cinematic light", "blurry, watermark", ["animals", "snow"], ["Winter"]),
    ("neon city street in the rain, reflections, wide angle", "text, people", ["neon", "night"], ["Cyberpunk"]),
    ("isometric tiny coffee shop, cozy, soft shadows", "noise", ["isometric", "cozy"], ["Miniatures"]),
    ("portrait of a lighthouse keeper, weathered face, 85mm", "cartoon", ["portrait"], ["Character studies"]),
    ("vast desert with a single arch at golden hour", "oversaturated", ["landscape", "desert"], ["Travel"]),
    ("space elevator seen from orbit, earth curvature", "blurry", ["space", "scifi"], ["Cyberpunk", "Travel"]),
    ("botanical illustration of a fern, ink and watercolor", "photo", ["botanical", "illustration"], ["Miniatures"]),
    ("cyberpunk market stall with holograms, dense details", "blurry, watermark", ["neon", "market"], ["Cyberpunk"]),
    ("arctic fox under the aurora, long exposure", "noise, text", ["animals", "aurora"], ["Winter"]),
    ("abandoned observatory in a forest, volumetric light", "people", ["abandoned", "forest"], ["Travel"]),
    ("macro photo of a dew drop on a leaf", "blur", ["macro"], ["Character studies"]),
    ("vintage poster of a deep sea expedition, riso print", "gradient", ["poster", "retro"], ["Character studies"]),
]
MODELS = ["dreamlike-xl", "realisticVisionV5", "flux-dev", "sd_xl_base_1.0", "juggernautXL"]
SAMPLERS = ["DPM++ 2M Karras", "Euler a", "dpmpp_3m_sde", "UniPC"]
SIZES = [(1024, 1024), (1280, 720), (832, 1216), (1344, 576), (896, 1152)]


def make_image(rng: random.Random, size: tuple[int, int]) -> tuple[bytes, bool]:
    """A deterministic abstract picture: gradient plus a few soft shapes."""
    if Image is None:
        raise SystemExit("seed_demo: Pillow is required to generate images (pip install Pillow)")

    width, height = size
    image = Image.new("RGB", size)
    draw = ImageDraw.Draw(image)
    start = tuple(rng.randint(20, 235) for _ in range(3))
    stop = tuple(rng.randint(20, 235) for _ in range(3))
    for y in range(height):
        ratio = y / max(1, height - 1)
        color = tuple(int(start[axis] + (stop[axis] - start[axis]) * ratio) for axis in range(3))
        draw.line([(0, y), (width, y)], fill=color)
    for _ in range(rng.randint(4, 10)):
        radius = rng.randint(width // 12, width // 3)
        left, top = rng.randint(-radius, width), rng.randint(-radius, height)
        tint = tuple(rng.randint(0, 255) for _ in range(3))
        draw.ellipse([left, top, left + radius * 2, top + radius * 2], outline=tint, width=rng.randint(1, 6))
    for _ in range(rng.randint(2, 6)):
        left, top = rng.randint(0, width), rng.randint(0, height)
        tint = tuple(rng.randint(0, 255) for _ in range(3))
        draw.rectangle([left, top, left + rng.randint(10, width // 4), top + rng.randint(10, height // 4)], outline=tint)

    as_png = rng.random() < 0.7
    buffer = io.BytesIO()
    if as_png:
        image.save(buffer, format="PNG", optimize=True)
    else:
        image.save(buffer, format="JPEG", quality=82)
    return buffer.getvalue(), as_png


def parameters_line(rng: random.Random, prompt: str, negative: str) -> str:
    """The exact layout Automatic1111 writes into a PNG text chunk."""
    width, height = rng.choice(SIZES)
    lines = [prompt]
    if rng.random() < 0.4:
        lines.append(prompt.split(",")[0])
    if negative:
        lines.append(f"Negative prompt: {negative}")
    lines.append(
        "Steps: {steps}, CFG scale: {cfg}, Sampler: {sampler}, Seed: {seed}, "
        "Size: {width}x{height}, Model: {model}, Clip skip: 2".format(
            steps=rng.choice([18, 24, 28, 32, 40]),
            cfg=rng.choice([4.5, 6.0, 6.5, 7.5, 9.0]),
            sampler=rng.choice(SAMPLERS),
            seed=rng.randint(10 ** 8, 10 ** 11),
            width=width,
            height=height,
            model=rng.choice(MODELS),
        )
    )
    return "\n".join(lines)


def build_items(count: int, rng: random.Random) -> list[dict]:
    items: list[dict] = []
    for index in range(count):
        recipe = PROMPTS[index % len(PROMPTS)]
        prompt, negative, tags, groups = recipe
        width, height = rng.choice(SIZES)
        seed = rng.randint(10 ** 8, 10 ** 11)
        data, as_png = make_image(rng, (width, height))
        extension = "png" if as_png else "jpg"
        item = {
            "title": f"{prompt.split(',')[0].title()} #{index + 1}",
            "description": "Generated by scripts/seed_demo.py — safe to delete.",
            "file_name": f"promptdb-demo-{index + 1:03d}.{extension}",
            "mime_type": "image/png" if as_png else "image/jpeg",
            "data": data,
            "tags": list(tags),
            "groups": list(groups),
            "is_favorite": rng.random() < 0.25,
            "seed": str(seed),
            "sampler": rng.choice(SAMPLERS),
            "steps": rng.choice([18, 24, 28, 32, 40]),
            "cfg_scale": rng.choice([4.5, 6.0, 6.5, 7.5, 9.0]),
            "model_name": rng.choice(MODELS),
            "prompt": prompt,
            "negative_prompt": negative,
            "use_metadata_hints": False,
        }
        if as_png:
            # embed the parameters the app should extract instead of sending them
            item["parameters"] = parameters_line(rng, prompt, negative)
            item["data"] = _png_with_parameters(item["data"], item["parameters"])
            item["use_metadata_hints"] = True
            for key in ("prompt", "negative_prompt", "model_name", "seed", "sampler", "steps", "cfg_scale"):
                item.pop(key, None)
        items.append(item)
    return items


def _png_with_parameters(png: bytes, parameters: str) -> bytes:
    info = PngInfo()
    info.add_text("parameters", parameters)
    with Image.open(io.BytesIO(png)) as image:
        buffer = io.BytesIO()
        image.save(buffer, format="PNG", optimize=True, pnginfo=info)
    return buffer.getvalue()


# ------------------------------------------------------------------ transport
class Client:
    def __init__(self, base_url: str, username: str, password: str):
        self.base_url = base_url.rstrip("/")
        token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
        self.token = token

    def _open(self, path: str, *, method: str, data: bytes, content_type: str) -> dict:
        request = urllib.request.Request(
            self.base_url + path,
            data=data,
            method=method,
            headers={
                "Authorization": f"Basic {self.token}",
                "Content-Type": content_type,
                "X-Requested-With": "seed_demo",
                "Accept": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                body = response.read()
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace")
            try:
                detail = json.loads(detail)["error"]["message"]
            except (ValueError, KeyError, TypeError):
                pass
            raise SystemExit(f"seed_demo: {method} {path} failed with {error.code}: {detail}")
        except OSError as error:
            raise SystemExit(f"seed_demo: cannot reach {self.base_url}: {error}") from error
        return json.loads(body.decode("utf-8")) if body else {}

    def upload(self, file_name: str, mime_type: str, data: bytes) -> str:
        body = (
            f"--{BOUNDARY}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{file_name}\"\r\n"
            f"Content-Type: {mime_type}\r\n\r\n".encode("utf-8")
            + data
            + b"\r\n"
            + f"--{BOUNDARY}--\r\n".encode("utf-8")
        )
        payload = self._open("/api/uploads", method="POST", data=body, content_type=f"multipart/form-data; boundary={BOUNDARY}")
        return payload["upload_id"]

    def create_item(self, upload_id: str, fields: dict) -> dict:
        body = json.dumps({"upload_id": upload_id, **fields}).encode("utf-8")
        return self._open("/api/items", method="POST", data=body, content_type="application/json")


# ----------------------------------------------------------------------- main
def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="seed_demo.py", description="Generate and add demo material to a PromptDB library")
    parser.add_argument("--count", type=int, default=12, help="how many items to create (default 12)")
    parser.add_argument("--base-url", default=os.environ.get("PROMPTDB_BASE_URL") or "http://127.0.0.1:8765")
    parser.add_argument("--username", default=os.environ.get("PROMPTDB_USERNAME", "admin"))
    parser.add_argument("--password", default=os.environ.get("PROMPTDB_PASSWORD", ""))
    parser.add_argument("--seed", type=int, default=7, help="random seed, so runs are reproducible")
    parser.add_argument("--write-only", metavar="DIR", help="write the files here instead of uploading them")
    args = parser.parse_args(argv)

    if not 1 <= args.count <= 200:
        parser.error("--count must be between 1 and 200")

    rng = random.Random(args.seed)
    items = build_items(args.count, rng)

    if args.write_only:
        target = Path(args.write_only)
        target.mkdir(parents=True, exist_ok=True)
        manifest = []
        for item in items:
            (target / item["file_name"]).write_bytes(item["data"])
            record = {key: value for key, value in item.items() if key != "data"}
            manifest.append(record)
        (target / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {len(items)} files to {target}")
        return 0

    password = args.password or getpass.getpass(f"password for {args.username}@{args.base_url}: ")
    client = Client(args.base_url, args.username, password)
    created = 0
    for index, item in enumerate(items, start=1):
        fields = {key: value for key, value in item.items() if key not in ("data", "file_name", "mime_type", "parameters")}
        upload_id = client.upload(item["file_name"], item["mime_type"], item["data"])
        detail = client.create_item(upload_id, fields)
        created += 1
        print(f"  {index}/{len(items)}  #{detail['id']}  {detail['title']}")
    print(f"added {created} items to {args.base_url}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
