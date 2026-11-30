"""The filename a client sent must survive the temp area.

Uploads land in ``uploads/<random id>.<ext>``, so re-validating one (which is what
creating or replacing an item does) cannot take the name from the file on disk:
it would put the upload id into the library and into download filenames.
"""

from __future__ import annotations

import json
import unittest

from app.media.formats import display_name_or_none
from tests.support import LibraryTestCase, sample_png

#: the temp-area id of a made-up item, exactly as older rows store it
PLACEHOLDER = "2f6c" * 8 + ".png"
#: "Закат 1080.png" — a filename in another alphabet
UNICODE_NAME = "\u0417\u0430\u043a\u0430\u0442 1080.png"


class ClientNameTest(LibraryTestCase):
    def test_the_library_keeps_the_filename_the_client_sent(self) -> None:
        item = self.create_item(sample_png(), title="Cat")
        self.assertEqual(item["file_name"], "photo.png")

    def test_a_name_with_spaces_and_unicode_survives_revalidation(self) -> None:
        upload = self.upload(sample_png(), name=UNICODE_NAME)
        stored = self.app.uploads.revalidate(self.app.uploads.find(upload["upload_id"]))
        self.assertEqual(stored.original_name, UNICODE_NAME)

    def test_a_non_ascii_filename_reaches_the_library_intact(self) -> None:
        upload = self.upload(sample_png(), name=UNICODE_NAME)
        created = self.client.post("/api/items", {"upload_id": upload["upload_id"], "title": "Sunset"})
        self.assertEqual(created.status, 201)
        self.assertEqual(created.json()["file_name"], UNICODE_NAME)

    def test_the_sidecar_is_never_mistaken_for_the_upload(self) -> None:
        upload = self.upload(sample_png(), name="cat.png")
        self.assertEqual(self.app.uploads.find(upload["upload_id"]).suffix, ".png")

    def test_a_raw_upload_without_a_name_does_not_leak_the_upload_id(self) -> None:
        response = self.client.request(
            "POST", "/api/uploads", headers={"Content-Type": "image/png"}, body=sample_png()
        )
        self.assertEqual(response.status, 201)
        upload = response.json()
        created = self.client.post("/api/items", {"upload_id": upload["upload_id"], "title": "Raw"})
        self.assertEqual(created.status, 201)
        self.assertNotIn(upload["upload_id"], created.json()["file_name"])

    def test_creating_an_item_leaves_no_temporary_files_behind(self) -> None:
        self.create_item(sample_png(), title="Cat")
        self.assertEqual(list(self.app.config.uploads_dir.glob("*")), [])

    def test_cancelling_an_upload_removes_the_name_as_well(self) -> None:
        upload = self.upload(sample_png(), name="cat.png")
        self.assertEqual(self.client.delete(f"/api/uploads/{upload['upload_id']}").status, 204)
        self.assertEqual(list(self.app.config.uploads_dir.glob("*")), [])

    def test_stale_uploads_and_their_names_expire_together(self) -> None:
        self.upload(sample_png(), name="cat.png")
        self.assertEqual(self.app.storage.cleanup_uploads(max_age_seconds=-1), 2)
        self.assertEqual(list(self.app.config.uploads_dir.glob("*")), [])


class PlaceholderNameTest(LibraryTestCase):
    """Rows created before names were kept (and copies restored from them)."""

    def _legacy_item(self, **png_kwargs) -> int:
        item = self.create_item(sample_png(**png_kwargs), title="Legacy")
        self.app.db.execute("UPDATE media_items SET file_name = ? WHERE id = ?", (PLACEHOLDER, item["id"]))
        return int(item["id"])

    def test_the_card_does_not_show_the_upload_id(self) -> None:
        media_id = self._legacy_item()
        self.assertEqual(self.client.json("GET", f"/api/items/{media_id}")["file_name"], "")

    def test_a_real_name_is_still_reported(self) -> None:
        item = self.create_item(sample_png(), title="Cat")
        detail = self.client.json("GET", f"/api/items/{item['id']}")
        self.assertEqual(detail["file_name"], "photo.png")

    def test_the_original_download_is_named_after_the_item(self) -> None:
        media_id = self._legacy_item()
        disposition = self.client.get(f"/api/items/{media_id}/file?download=1").header("content-disposition")
        self.assertIn(f"item-{media_id}.png", disposition)

    def test_the_workflow_download_is_named_after_the_item(self) -> None:
        graph = {"9": {"class_type": "KSampler"}}
        media_id = self._legacy_item(text={"workflow": json.dumps(graph)})
        disposition = self.client.get(f"/api/items/{media_id}/workflow?download=1").header("content-disposition")
        self.assertIn(f"item-{media_id}-workflow.json", disposition)


class DisplayNameTest(unittest.TestCase):
    def test_only_the_upload_id_placeholder_is_dropped(self) -> None:
        self.assertEqual(display_name_or_none(PLACEHOLDER), "")
        self.assertEqual(display_name_or_none(PLACEHOLDER[:-4]), "")
        self.assertEqual(display_name_or_none("photo.png"), "photo.png")
        self.assertEqual(display_name_or_none("2f6c-photo.png"), "2f6c-photo.png")
        self.assertEqual(display_name_or_none(""), "")
        self.assertEqual(display_name_or_none(None), "")
