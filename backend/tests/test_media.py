"""Media layer: validation, thumbnails, containers, metadata extraction, storage."""

from __future__ import annotations

import io
import json
import struct
import unittest
import zlib
from pathlib import Path

from PIL import Image

from app.errors import PayloadTooLarge, ValidationError
from app.media import containers, metadata, videos, workflow
from app.media.formats import extension_matches, safe_display_name, sniff
from app.media.images import make_thumbnail
from app.media.storage import MediaStorage
from app.media.uploads import UploadStore
from .support import TempStorage


def png_bytes(size=(300, 900), color=(10, 120, 220), text: dict[str, str] | None = None) -> bytes:
    image = Image.new("RGBA", size, color + (255,))
    buffer = io.BytesIO()
    from PIL.PngImagePlugin import PngInfo

    info = PngInfo()
    for key, value in (text or {}).items():
        info.add_text(key, value)
    image.save(buffer, format="PNG", pnginfo=info)
    return buffer.getvalue()


def jpeg_bytes(size=(240, 120), color=(200, 40, 90)) -> bytes:
    image = Image.new("RGB", size, color)
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=80)
    return buffer.getvalue()


def box(name: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", len(payload) + 8) + name + payload


def metadata_atoms(tags: dict[str, str]) -> bytes:
    """``moov > udta > meta`` the way ffmpeg writes it.

    ``keys`` lists the tag names in order, and ``ilst`` refers to them by that
    1-based index instead of a four character code, which is why a reader has to
    join the two halves to recover a name.
    """
    keys = box(b"keys", b"\x00" * 4 + struct.pack(">I", len(tags)) + b"".join(box(b"mdta", name.encode()) for name in tags))
    entries = b"".join(
        box(struct.pack(">I", index + 1), box(b"data", b"\x00" * 4 + b"\x00" * 4 + value.encode()))
        for index, value in enumerate(tags.values())
    )
    meta = box(b"meta", b"\x00" * 4 + box(b"hdlr", b"\x00" * 25) + keys + box(b"ilst", entries))
    return box(b"udta", meta)


def fake_mp4(width: int = 1280, height: int = 720, duration: float = 12.5, tags: dict[str, str] | None = None) -> bytes:
    timescale = 1000
    # version/flags, ctime, mtime, timescale, duration, then rate/volume/etc.
    mvhd = (
        bytes([0, 0, 0, 0])
        + b"\x00" * 8
        + struct.pack(">I", timescale)
        + struct.pack(">I", int(duration * timescale))
        + b"\x00" * 76
    )
    # version/flags, ctime+mtime, track_ID, reserved, duration
    tkhd = bytes([0, 0, 0, 7]) + b"\x00" * 8 + struct.pack(">I", 1) + b"\x00" * 4 + struct.pack(">I", 500)
    tkhd += b"\x00" * 8  # reserved
    tkhd += b"\x00" * 2 + b"\x00" * 2 + b"\x00" * 2 + b"\x00" * 2  # layer, alt group, volume, reserved
    tkhd += struct.pack(">9I", 0x00010000, 0, 0, 0, 0x00010000, 0, 0, 0, 0x40000000)
    tkhd += struct.pack(">II", width << 16, height << 16)
    trak = box(b"tkhd", tkhd)
    udta = metadata_atoms(tags or {})
    moov = box(b"moov", box(b"mvhd", mvhd) + box(b"trak", trak) + udta)
    ftyp = box(b"ftyp", b"isom" + b"\x00\x00\x02\x00" + b"isomiso2mp41")
    return ftyp + moov + box(b"mdat", b"\x00" * 64)


class StorageTest(unittest.TestCase):
    def setUp(self) -> None:
        self.storage = TempStorage()
        self.app_config = self.storage.config
        self.media = MediaStorage(self.app_config)

    def tearDown(self) -> None:
        self.storage.cleanup()

    def test_paths_are_sharded_and_relative(self) -> None:
        source = self.storage.root / "in.jpg"
        source.write_bytes(b"data")
        relative = self.media.move_into_place(source, "originals", 1042, ".jpg")
        self.assertEqual(relative, "originals/12/1042.jpg")
        self.assertFalse(source.exists())
        self.assertEqual(self.media.absolute(relative).read_bytes(), b"data")

    def test_absolute_blocks_traversal(self) -> None:
        with self.assertRaises(Exception):
            self.media.absolute("originals/../../../etc/passwd")

    def test_unknown_kind_is_rejected(self) -> None:
        with self.assertRaises(Exception):
            self.media.absolute("evil/../x")

    def test_stale_uploads_are_removed(self) -> None:
        path = self.media.upload_path("a" * 32, ".png")
        path.write_bytes(b"x")
        self.assertEqual(self.media.cleanup_uploads(max_age_seconds=-1), 1)
        self.assertFalse(path.exists())

    def test_usage_stats(self) -> None:
        shard = self.app_config.originals_dir / "01"
        shard.mkdir(parents=True, exist_ok=True)
        (shard / "7.jpg").write_bytes(b"12345")
        usage = self.media.usage()
        self.assertEqual(usage["originals"]["files"], 1)
        self.assertEqual(usage["originals"]["bytes"], 5)


class ImageTest(unittest.TestCase):
    def setUp(self) -> None:
        self.storage = TempStorage()
        self.media = MediaStorage(self.storage.config)
        self.root = self.storage.root

    def tearDown(self) -> None:
        self.storage.cleanup()

    def test_thumbnail_keeps_aspect_ratio(self) -> None:
        source = self.root / "tall.png"
        source.write_bytes(png_bytes(size=(300, 900)))
        original_bytes = source.read_bytes()
        target = self.media.allocate("thumbs", 1, ".webp")
        result = make_thumbnail(source, target, max_edge=120)
        written = target.with_suffix(result.extension)
        self.assertTrue(written.is_file(), f"thumbnail {result.extension} was not written")
        self.assertIn(result.extension, {".webp", ".png", ".jpg"})
        with Image.open(written) as thumb:
            self.assertEqual(thumb.size, (40, 120))
        self.assertEqual(source.read_bytes(), original_bytes, "original must not change")

    def test_small_images_are_not_upscaled(self) -> None:
        source = self.root / "small.png"
        source.write_bytes(png_bytes(size=(30, 20)))
        target = self.media.allocate("thumbs", 2, ".webp")
        result = make_thumbnail(source, target, max_edge=120)
        with Image.open(target.with_suffix(result.extension)) as thumb:
            self.assertEqual(thumb.size, (30, 20))

    def test_preferred_extension_degrades_to_available_codecs(self) -> None:
        from app.media.images import _preferred_extension

        chosen = _preferred_extension(".webp", None)
        self.assertIn(chosen, {".webp", ".png", ".jpg"})
        self.assertEqual(_preferred_extension(".heic", None), chosen)

    def test_jpeg_source_gets_jpeg_thumbnail(self) -> None:
        source = self.root / "photo.jpg"
        image = Image.new("RGB", (200, 100), (1, 2, 3))
        image.save(source, format="JPEG", quality=80)
        target = self.media.allocate("thumbs", 3, ".jpg")
        result = make_thumbnail(source, target, max_edge=100)
        with Image.open(target.with_suffix(result.extension)) as thumb:
            self.assertEqual(thumb.size, (100, 50))
        self.assertEqual(result.extension, ".jpg")

    def test_transparent_png_flattened_for_jpeg_output(self) -> None:
        source = self.root / "alpha.png"
        Image.new("RGBA", (120, 60), (10, 20, 30, 90)).save(source, format="PNG")
        target = self.media.allocate("thumbs", 4, ".jpg")
        result = make_thumbnail(source, target, max_edge=60, force_extension=".jpg")
        with Image.open(target.with_suffix(result.extension)) as opened:
            self.assertEqual(opened.mode, "RGB")
            self.assertEqual(opened.size, (60, 30))


class ExtensionAliasTest(unittest.TestCase):
    def test_aliases_map_to_the_same_mime_type(self) -> None:
        self.assertTrue(extension_matches(".jpeg", "image/jpeg"))
        self.assertTrue(extension_matches(".jpg", "image/jpeg"))
        self.assertTrue(extension_matches(".m4v", "video/mp4"))
        self.assertTrue(extension_matches(".MOV", "video/quicktime"))

    def test_different_formats_are_not_aliases(self) -> None:
        self.assertFalse(extension_matches(".png", "image/jpeg"))
        self.assertFalse(extension_matches(".mov", "video/mp4"))
        self.assertFalse(extension_matches(".exe", "application/octet-stream"))
        self.assertFalse(extension_matches("", "image/jpeg"))


class FormatSniffTest(unittest.TestCase):
    def setUp(self) -> None:
        self.storage = TempStorage()
        self.root = self.storage.root

    def tearDown(self) -> None:
        self.storage.cleanup()

    def _write(self, name: str, payload: bytes) -> Path:
        path = self.root / name
        path.write_bytes(payload)
        return path

    def test_sniff_recognises_containers(self) -> None:
        cases = {
            "png.png": png_bytes(),
            "gif.gif": b"GIF89a" + b"\x00" * 20,
            "webp.webp": b"RIFF\x00\x00\x00\x00WEBPVP8 ",
            "avif.avif": b"\x00\x00\x00\x20ftypavif\x00\x00\x00\x00avifmif1",
            "mp4.mp4": fake_mp4(),
            "mov.mov": b"\x00\x00\x00\x14ftypqt  \x00\x00\x00\x00qt  " + b"\x00" * 12,
            "webm.webm": b"\x1a\x45\xdf\xa3\x01\x00\x00\x00\x00\x00\x00\x1f\x42\x82",
        }
        for name, payload in cases.items():
            with self.subTest(name=name):
                result = sniff(self._write(name, payload))
                self.assertIsNotNone(result)
        self.assertIsNone(sniff(self._write("evil.exe", b"MZ\x90\x00" + b"\x00" * 40)))
        self.assertIsNone(sniff(self._write("text.png", b"\x89PNG\x0d\x0a\x1a" + b"\x00" * 20)))

    def test_display_name_is_sanitised(self) -> None:
        self.assertEqual(safe_display_name("../../etc/passwd"), "passwd")
        self.assertEqual(safe_display_name('C:\\evil\\na me.png'), "na me.png")
        self.assertEqual(safe_display_name(""), "upload")
        self.assertEqual(safe_display_name(".." * 200), "upload")


class UploadValidationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.storage = TempStorage()
        self.media = MediaStorage(self.storage.config)
        self.uploads = UploadStore(self.storage.config, self.media)

    def tearDown(self) -> None:
        self.storage.cleanup()

    def _save(self, payload: bytes, name: str, mime: str = "") -> dict:
        return self.uploads.save_stream(io.BytesIO(payload), original_name=name, claimed_mime=mime, max_bytes=1_000_000)

    def test_valid_upload_is_stored_with_metadata(self) -> None:
        upload = self._save(png_bytes(size=(240, 120)), "cat.png")
        self.assertEqual(upload.media_type, "image")
        self.assertEqual(upload.mime_type, "image/png")
        self.assertEqual((upload.width, upload.height), (240, 120))
        self.assertTrue(self.uploads.find(upload.upload_id))

    def test_extension_aliases_of_the_same_format_are_accepted(self) -> None:
        for name in ("photo.jpeg", "photo.JPG", "photo.jpg"):
            upload = self._save(jpeg_bytes(), name)
            self.assertEqual(upload.media_type, "image", name)
            self.assertEqual(upload.mime_type, "image/jpeg", name)
            self.assertEqual(upload.extension, ".jpg", name)
            self.assertTrue(self.uploads.find(upload.upload_id), name)
            self.uploads.discard(upload.upload_id)

    def test_container_alias_extension_is_accepted(self) -> None:
        upload = self._save(fake_mp4(), "clip.m4v")
        self.assertEqual(upload.media_type, "video")
        self.assertEqual(upload.mime_type, "video/mp4")
        self.assertEqual(upload.extension, ".mp4")

    def test_extension_of_another_container_is_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            self._save(fake_mp4(), "clip.mov")
        self.assertEqual(list(self.storage.config.uploads_dir.glob("*")), [])

    def test_extension_mismatch_is_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            self._save(b"\xff\xd8\xff\xe0" + b"\x00" * 40, "not-really.png")
        self.assertEqual(list(self.storage.config.uploads_dir.glob("*")), [])

    def test_unsupported_extension_is_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            self._save(b"MZ\x90\x00" + b"\x00" * 40, "installer.exe")

    def test_real_content_decides_the_stored_extension(self) -> None:
        upload = self._save(jpeg_bytes(), "photo.jpeg", mime="image/jpeg")
        self.assertEqual(upload.extension, ".jpg")
        self.uploads.discard(upload.upload_id)

    def test_declared_mime_must_match(self) -> None:
        with self.assertRaises(ValidationError):
            self._save(png_bytes(), "cat.png", mime="image/gif")

    def test_empty_file_is_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            self._save(b"", "empty.png")

    def test_size_limit_enforced_while_streaming(self) -> None:
        with self.assertRaises(PayloadTooLarge):
            self.uploads.save_stream(
                io.BytesIO(png_bytes(size=(400, 400)) * 30), original_name="big.png", claimed_mime="", max_bytes=2048
            )
        self.assertEqual(list(self.storage.config.uploads_dir.glob("*")), [])

    def test_mime_type_is_ignored_when_generic(self) -> None:
        upload = self._save(png_bytes(), "cat.png", mime="application/octet-stream")
        self.assertEqual(upload.mime_type, "image/png")

    def test_video_metadata_from_container(self) -> None:
        upload = self._save(fake_mp4(width=1280, height=720, duration=12.5), "clip.mp4")
        self.assertEqual(upload.media_type, "video")
        self.assertEqual((upload.width, upload.height), (1280, 720))
        self.assertAlmostEqual(upload.duration, 12.5, places=2)


class VideoTest(unittest.TestCase):
    def setUp(self) -> None:
        self.storage = TempStorage()
        self.root = self.storage.root

    def tearDown(self) -> None:
        self.storage.cleanup()

    def test_mp4_container_parser(self) -> None:
        path = self.root / "clip.mp4"
        path.write_bytes(fake_mp4(width=640, height=480, duration=3.25))
        info = videos.probe(self.storage.config, path)
        self.assertEqual((info.width, info.height), (640, 480))
        self.assertAlmostEqual(info.duration, 3.25, places=2)
        self.assertEqual(info.source, "container")

    def test_unparseable_video_yields_empty_info(self) -> None:
        path = self.root / "mystery.mp4"
        path.write_bytes(b"\x00\x00\x00\x14ftypisom" + b"\x00" * 32)
        info = videos.probe(self.storage.config, path)
        self.assertEqual((info.width, info.height, info.duration), (None, None, None))

    def test_preview_is_skipped_without_ffmpeg(self) -> None:
        config = self.storage.config
        target = config.previews_dir / "1.jpg"
        result = videos.make_preview(config, config.data_dir / "missing.mp4", target)
        self.assertFalse(result)
        self.assertFalse(target.exists())


class WorkflowTest(unittest.TestCase):
    """ComfyUI stores its whole graph in the file; the library has to hand it back."""

    GRAPH = {"nodes": [{"id": 7, "type": "KSampler"}], "links": [], "version": 0.4}
    API_FORM = {"7": {"class_type": "KSampler", "inputs": {"seed": 3}}}

    def setUp(self) -> None:
        self.storage = TempStorage()
        self.root = self.storage.root

    def tearDown(self) -> None:
        self.storage.cleanup()

    def _extract(self, payload: bytes, name: str = "run.png") -> workflow.Workflow | None:
        path = self.root / name
        path.write_bytes(payload)
        return workflow.extract(path)

    def test_the_graph_is_preferred_over_the_api_prompt(self) -> None:
        found = self._extract(
            png_bytes(text={"prompt": json.dumps(self.API_FORM), "workflow": json.dumps(self.GRAPH)})
        )
        self.assertIsNotNone(found)
        self.assertEqual(found.kind, "workflow")
        self.assertEqual(json.loads(found.text), self.GRAPH)
        self.assertEqual(found.summary(), {"kind": "workflow", "bytes": len(found.text.encode("utf-8"))})

    def test_the_compressed_prompt_is_used_when_no_graph_is_stored(self) -> None:
        found = self._extract(png_bytes(text={"prompt": json.dumps(self.API_FORM)}))
        self.assertEqual((found.kind, json.loads(found.text)), ("prompt", self.API_FORM))

    def test_a_text_block_that_is_not_a_graph_is_ignored(self) -> None:
        self.assertIsNone(self._extract(png_bytes(text={"workflow": "a cat, cinematic"})))
        self.assertIsNone(self._extract(png_bytes()))

    def test_the_graph_survives_the_video_container(self) -> None:
        payload = fake_mp4(tags={"prompt": json.dumps(self.API_FORM), "workflow": json.dumps(self.GRAPH)})
        found = self._extract(payload, name="run.mp4")
        self.assertEqual((found.kind, json.loads(found.text)), ("workflow", self.GRAPH))

    def test_the_container_metadata_matches_what_ffprobe_sees(self) -> None:
        path = self.root / "run.mp4"
        path.write_bytes(fake_mp4(tags={"workflow": json.dumps(self.GRAPH)}))
        self.assertEqual(containers.user_text_blocks(path)[0], ("workflow", json.dumps(self.GRAPH)))


def editor_graph() -> dict:
    """A minimal editor graph: a sampler, two text encoders, a loader.

    ``links`` are the positional lists the graph format uses, and one encoder is
    wired to a primitive while the other keeps its own widget, which is exactly
    the case a reader has to tell apart.
    """
    return {
        "nodes": [
            {
                "id": 1,
                "type": "KSampler",
                "inputs": [
                    {"name": "positive", "type": "CONDITIONING", "link": 10},
                    {"name": "negative", "type": "CONDITIONING", "link": 11},
                ],
                "widgets_values_named": {
                    "seed": 7,
                    "steps": 20,
                    "cfg": 4.5,
                    "sampler_name": "dpmpp_2m",
                    "scheduler": "karras",
                },
            },
            {
                "id": 2,
                "type": "CLIPTextEncode",
                "title": "Positive",
                "inputs": [{"name": "text", "type": "STRING", "link": 12}],
                "widgets_values_named": {"text": "left over from an earlier run"},
            },
            {
                "id": 3,
                "type": "CLIPTextEncode",
                "title": "Negative",
                "inputs": [{"name": "text", "type": "STRING", "link": None}],
                "widgets_values_named": {"text": "blurry, watermark"},
            },
            {"id": 4, "type": "PrimitiveStringMultiline", "widgets_values_named": {"value": "a red fox in the snow"}},
            {"id": 5, "type": "CheckpointLoaderSimple", "widgets_values_named": {"ckpt_name": "sd_xl_base_1.0.safetensors"}},
        ],
        "links": [
            [10, 2, 0, 1, 3, "CONDITIONING"],
            [11, 3, 0, 1, 4, "CONDITIONING"],
            [12, 4, 0, 2, 1, "STRING"],
        ],
    }


def packaged_graph() -> dict:
    """A sampler hidden inside a subgraph, text arriving through its pins."""
    return {
        "nodes": [
            {
                "id": 9,
                "type": "generator-1",
                "inputs": [],
                "widgets_values_named": {
                    "value": "a lighthouse at dawn",
                    "text": "unused",
                    "negative_text": "lowres",
                    "unet_name": "flux/schnell.safetensors",
                    "seed": 3,
                    "steps": 4,
                },
            }
        ],
        "links": [],
        "definitions": {
            "subgraphs": [
                {
                    "id": "generator-1",
                    "inputNode": {"id": -1},
                    "nodes": [
                        {
                            "id": 1,
                            "type": "KSampler",
                            "inputs": [{"name": "positive", "link": 8}, {"name": "negative", "link": 9}],
                        },
                        {"id": 2, "type": "CLIPTextEncode", "inputs": [{"name": "text", "link": 20}]},
                        {"id": 3, "type": "CLIPTextEncode", "inputs": [{"name": "text", "link": 43}]},
                    ],
                    "links": [
                        {"id": 8, "origin_id": 2, "origin_slot": 0, "target_id": 1, "target_slot": 3},
                        {"id": 9, "origin_id": 3, "origin_slot": 0, "target_id": 1, "target_slot": 4},
                        {"id": 20, "origin_id": -1, "origin_slot": 0, "target_id": 2, "target_slot": 1},
                        {"id": 43, "origin_id": -1, "origin_slot": 1, "target_id": 3, "target_slot": 1},
                    ],
                    "inputs": [
                        {"name": "value", "label": "positive_prompt", "linkIds": [20]},
                        {"name": "negative_text", "label": "negative_prompt", "linkIds": [43]},
                        {"name": "unet_name", "label": "unet_model", "linkIds": []},
                    ],
                }
            ]
        },
    }


def custom_block() -> dict:
    """What the custom save node in the workflow records about its own run."""
    return {
        "model": {"name": "krea2/turbo/krea2_turbo_bf16.safetensors", "lora": ["krea2/anal.safetensors | 0.5"]},
        "sampler": {"mode": "single", "seed": 42, "steps": 8, "cfg": 1.0, "sampler_1": "er_sde", "sheduler_1": "simple"},
        "text_encoder": {"positive": "the text the encoder really got", "negative": "bad anatomy"},
        "llm": {"describer": {"instructions": "x" * 900, "response": "a young woman"}},
    }


class GenerationHintsTest(unittest.TestCase):
    """Which metadata a material can be asked about its own generation."""

    def setUp(self) -> None:
        self.storage = TempStorage()
        self.root = self.storage.root

    def tearDown(self) -> None:
        self.storage.cleanup()

    def _png(self, text: dict[str, str]) -> metadata.PromptHints:
        path = self.root / "graph.png"
        path.write_bytes(png_bytes(text=text))
        return metadata.extract(path)

    def test_the_editor_graph_finds_the_text_wired_to_the_sampler(self) -> None:
        hints = self._png({"workflow": json.dumps(editor_graph())})
        self.assertEqual(hints.prompt, "a red fox in the snow")
        self.assertEqual(hints.negative_prompt, "blurry, watermark")
        self.assertEqual(hints.model_name, "sd_xl_base_1.0.safetensors")
        self.assertEqual(hints.seed, "7")
        self.assertEqual(hints.steps, 20)
        self.assertEqual(hints.cfg_scale, 4.5)
        self.assertEqual(hints.sampler, "dpmpp_2m")
        self.assertEqual(hints.extra["scheduler"], "karras")

    def test_a_widget_left_behind_a_wired_input_is_not_reported(self) -> None:
        hints = self._png({"workflow": json.dumps(editor_graph())})
        self.assertNotIn("left over", hints.prompt)

    def test_a_packaged_sampler_is_read_through_the_pins_of_its_instance(self) -> None:
        hints = self._png({"workflow": json.dumps(packaged_graph())})
        self.assertEqual(hints.prompt, "a lighthouse at dawn")
        self.assertEqual(hints.negative_prompt, "lowres")
        self.assertEqual(hints.model_name, "flux/schnell.safetensors")
        self.assertEqual(hints.steps, 4)

    def test_a_graph_without_a_prompt_yields_no_prompt(self) -> None:
        graph = editor_graph()
        graph["links"] = [[11, 3, 0, 1, 4, "CONDITIONING"]]
        graph["nodes"][1]["inputs"] = [{"name": "text", "type": "STRING", "link": 99}]
        hints = self._png({"workflow": json.dumps(graph)})
        self.assertEqual(hints.prompt, "")
        self.assertEqual(hints.negative_prompt, "blurry, watermark")

    def test_a_video_answers_from_its_container_tags(self) -> None:
        path = self.root / "run.mp4"
        path.write_bytes(
            fake_mp4(tags={"prompt": json.dumps({"1": {"class_type": "KSampler", "inputs": {
                "positive": "a red fox in the snow",
                "negative": "blurry",
                "seed": 11,
                "steps": 6,
                "cfg": 2.0,
                "sampler_name": "euler",
                "unet_name": "flux/dev.safetensors",
            }}})})
        )
        hints = metadata.extract(path)
        self.assertEqual(hints.prompt, "a red fox in the snow")
        self.assertEqual(hints.negative_prompt, "blurry")
        self.assertEqual(hints.model_name, "flux/dev.safetensors")
        self.assertEqual(hints.seed, "11")
        self.assertEqual(hints.sampler, "euler")

    def test_the_custom_block_fills_what_the_graph_leaves_out(self) -> None:
        graph = editor_graph()
        graph["links"] = []
        graph["nodes"][0]["widgets_values_named"] = {}
        graph["nodes"][1]["inputs"] = [{"name": "text", "type": "STRING", "link": 99}]
        graph["nodes"][2]["inputs"] = [{"name": "text", "type": "STRING", "link": 98}]
        hints = self._png({"workflow": json.dumps(graph), "comfy_metadata": json.dumps(custom_block())})
        self.assertEqual(hints.prompt, "the text the encoder really got")
        self.assertEqual(hints.negative_prompt, "bad anatomy")
        # the loader is the one thing the stripped graph still states
        self.assertEqual(hints.model_name, "sd_xl_base_1.0.safetensors")
        self.assertEqual(hints.cfg_scale, 1.0)
        self.assertEqual(hints.seed, "42")
        self.assertEqual(hints.steps, 8)
        self.assertEqual(hints.sampler, "er_sde")
        self.assertEqual(hints.extra["lora"], ["krea2/anal.safetensors | 0.5"])
        self.assertEqual(hints.extra["llm.describer.response"], "a young woman")
        self.assertNotIn("llm.describer.instructions", hints.extra)

    def test_the_graph_outranks_the_custom_block(self) -> None:
        block = custom_block()
        hints = self._png({"workflow": json.dumps(editor_graph()), "comfy_metadata": json.dumps(block)})
        self.assertEqual(hints.prompt, "a red fox in the snow")

    def test_a_name_that_is_not_a_file_is_not_a_model(self) -> None:
        document = {"1": {"class_type": "Logger", "inputs": {"checkpoint_name": "LLM :: Response"}}}
        hints = self._png({"prompt": json.dumps(document)})
        self.assertEqual(hints.model_name, "")


class MetadataTest(unittest.TestCase):
    def setUp(self) -> None:
        self.storage = TempStorage()
        self.root = self.storage.root

    def tearDown(self) -> None:
        self.storage.cleanup()

    def _extract(self, text: dict[str, str]) -> metadata.PromptHints:
        path = self.root / "meta.png"
        path.write_bytes(png_bytes(text=text))
        return metadata.extract(path)

    def test_a1111_parameters_are_parsed(self) -> None:
        parameters = (
            "a red fox, ultra detailed\nby an artist\n"
            "Negative prompt: blurry, watermark\n"
            "Steps: 32, CFG scale: 6.5, Sampler: DPM++ 2M Karras, Seed: 424242, "
            "Size: 1024x1024, Model: realisticVisionV5, Clip skip: 2"
        )
        hints = self._extract({"parameters": parameters})
        self.assertEqual(hints.prompt, "a red fox, ultra detailed\nby an artist")
        self.assertEqual(hints.negative_prompt, "blurry, watermark")
        self.assertEqual(hints.model_name, "realisticVisionV5")
        self.assertEqual(hints.seed, "424242")
        self.assertEqual(hints.sampler, "DPM++ 2M Karras")
        self.assertEqual(hints.steps, 32)
        self.assertEqual(hints.cfg_scale, 6.5)
        self.assertEqual(hints.extra["clip skip"], "2")
        self.assertIn("parameters", hints.extra)

    def test_comfyui_prompt_is_extracted(self) -> None:
        workflow = {
            "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "sd_xl_base_1.0.safetensors"}},
            "2": {"class_type": "CLIPTextEncode", "inputs": {"text": "short"}},
            "3": {"class_type": "CLIPTextEncode", "inputs": {"text": "a very long robot prompt"}},
        }
        hints = self._extract({"prompt": json.dumps(workflow)})
        self.assertEqual(hints.prompt, "a very long robot prompt")
        self.assertEqual(hints.model_name, "sd_xl_base_1.0.safetensors")
        self.assertTrue(hints.extra["comfyui"])

    def test_plain_image_has_no_hints(self) -> None:
        hints = self._extract({})
        self.assertFalse(hints.any_hint())

    def test_compressed_text_chunks_are_read(self) -> None:
        raw = png_bytes()
        # append a zTXt chunk by hand and confirm the reader tolerates it
        keyword = b"parameters"
        payload = keyword + b"\x00\x00" + zlib.compress(b"zipped prompt\nSteps: 8, Seed: 1")
        chunk = struct.pack(">I", len(payload)) + b"zTXt" + payload + struct.pack(">I", zlib.crc32(b"zTXt" + payload))
        path = self.root / "zipped.png"
        path.write_bytes(raw[: len(raw) - 12] + chunk + raw[-12:])
        hints = metadata.extract(path)
        self.assertEqual(hints.prompt, "zipped prompt")
        self.assertEqual(hints.steps, 8)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
