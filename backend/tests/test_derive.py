"""Rebuilding thumbnails and video frames for material that is already stored.

Hosts without ffmpeg (or without Pillow) end up with items that have no derived
file at all, and the feed then shows an empty tile. These tests pin down what the
repair pass does in every one of those states.
"""

from __future__ import annotations

import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app import cli
from app.app import Application
from app.auth import hash_password
from app.config import Config
from app.media import derive
from tests.support import Client, LibraryTestCase, multipart_body, sample_png


class DerivedFileTests(LibraryTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.item = self.create_item(sample_png(size=(320, 200)), title="frame")

    def row(self) -> object:
        return self.app.db.query_one("SELECT * FROM media_items WHERE id = ?", (self.item["id"],))

    def test_a_missing_thumbnail_is_rebuilt(self) -> None:
        self.app.storage.remove(self.row()["thumb_path"])
        report = derive.regenerate(self.app)
        self.assertEqual((report.scanned, report.thumbs, report.skipped), (1, 1, 0))
        row = self.row()
        self.assertTrue(row["thumb_path"])
        self.assertTrue(self.app.storage.absolute(row["thumb_path"]).is_file())

    def test_a_derived_file_that_already_exists_is_left_alone(self) -> None:
        before = self.row()
        report = derive.regenerate(self.app)
        self.assertEqual((report.scanned, report.thumbs, report.previews), (1, 0, 0))
        self.assertEqual(self.row()["updated_at"], before["updated_at"])

    def test_force_replaces_the_existing_thumbnail(self) -> None:
        report = derive.regenerate(self.app, force=True)
        self.assertEqual(report.thumbs, 1)
        response = self.client.get(self.item["thumb_url"])
        self.assertEqual(response.status, 200)
        self.assertTrue(len(response.body) > 0)

    def test_an_item_without_its_original_is_reported_not_repaired(self) -> None:
        self.app.db.execute("UPDATE media_items SET file_path = 'originals/99/99.png', thumb_path = NULL WHERE id = ?", (self.item["id"],))
        report = derive.regenerate(self.app)
        self.assertEqual((report.missing_source, report.thumbs, report.skipped), (1, 0, 0))
        self.assertIsNone(self.row()["thumb_path"])

    def test_a_video_frame_is_written_when_the_tool_can_produce_one(self) -> None:
        self.app.db.execute("UPDATE media_items SET media_type = 'video', preview_path = NULL WHERE id = ?", (self.item["id"],))

        def fake_preview(_config, _source, target: Path, max_edge: int = 640) -> bool:
            target.write_bytes(sample_png(size=(max_edge, max_edge)))
            return True

        with mock.patch.object(derive.videos, "make_preview", side_effect=fake_preview):
            report = derive.regenerate(self.app)
        self.assertEqual((report.scanned, report.previews, report.skipped), (1, 1, 0))
        row = self.row()
        self.assertTrue(row["preview_path"])
        detail = self.client.json("GET", f"/api/items/{self.item['id']}")
        self.assertTrue(detail["has_preview"])
        self.assertEqual(self.client.get(detail["preview_url"]).status, 200)

    def test_a_video_frame_without_ffmpeg_is_counted_as_skipped(self) -> None:
        self.app.db.execute("UPDATE media_items SET media_type = 'video', preview_path = NULL WHERE id = ?", (self.item["id"],))
        with mock.patch.object(derive.videos.shutil, "which", return_value=None):
            report = derive.regenerate(self.app)
        self.assertEqual((report.previews, report.skipped), (0, 1))
        self.assertIsNone(self.row()["preview_path"])
        self.assertIn("ffmpeg", derive.missing_tool_hint())


class PreviewsCommandTests(unittest.TestCase):
    def test_previews_repairs_a_library_created_through_the_api(self) -> None:
        with tempfile.TemporaryDirectory(prefix="promptdb-derive-") as raw:
            home = Path(raw)
            env = {
                "PROMPTDB_HOME": str(home),
                "PROMPTDB_LOG_LEVEL": "critical",
                "PROMPTDB_PASSWORD_HASH": hash_password("s3cret"),
            }
            with mock.patch.dict(os.environ, env, clear=False):
                config = Config.from_env()
                app = Application(config)
                client = Client(app)
                response = client.request(
                    "POST",
                    "/api/uploads",
                    headers={"Content-Type": "multipart/form-data; boundary=TestBoundary42"},
                    body=multipart_body({}, [("file", "still.png", "image/png", sample_png(size=(200, 120)))]),
                )
                upload = response.json()
                item = client.post("/api/items", {"upload_id": upload["upload_id"], "title": "still"}).json()
                app.db.execute("UPDATE media_items SET thumb_path = NULL WHERE id = ?", (item["id"],))
                app.db.close()

                printed = io.StringIO()
                with contextlib.redirect_stdout(printed):
                    code = cli.main(["previews"])

                self.assertEqual(code, 0)
                self.assertIn("thumbnails 1", printed.getvalue())
                fresh = Application(Config.from_env())
                try:
                    row = fresh.db.query_one("SELECT thumb_path FROM media_items WHERE id = ?", (item["id"],))
                    self.assertTrue(row["thumb_path"])
                finally:
                    fresh.db.close()


if __name__ == "__main__":
    unittest.main()
