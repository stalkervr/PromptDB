"""One full pass over the core flows, driven through the real handler.

Each step is a request the browser really issues (upload -> item -> feed ->
search -> edit -> organize -> favorite -> delete -> restart), so a green run
means the product works end to end, not only endpoint by endpoint.
"""

from __future__ import annotations

import io
import unittest

from PIL import Image

from tests.support import Client, LibraryTestCase, multipart_body, sample_jpeg, sample_png
from tests.test_media import fake_mp4

A1111_PARAMETERS = (
    "a red fox in the snow, ultra detailed\n"
    "Negative prompt: blurry, watermark\n"
    "Steps: 32, CFG scale: 6.5, Sampler: DPM++ 2M Karras, Seed: 424242, "
    "Size: 1024x1024, Model: realisticVisionV5, Clip skip: 2"
)


class LibraryJourneyTests(LibraryTestCase):
    config_overrides = {"items_per_page": 2, "thumbnail_max_edge": 96}

    def setUp(self) -> None:
        super().setUp()
        self.fox = self._create_fox()
        self.badge = self.create_item(sample_jpeg(size=(400, 400)), title="Badge", tags=["logo"])
        self.clip = self._create_clip()

    # ------------------------------------------------------------------ fixtures
    def _create_fox(self) -> dict:
        upload = self.upload(sample_png(size=(640, 400), text={"parameters": A1111_PARAMETERS}), name="fox.png")
        self.assertEqual(upload["media_type"], "image")
        self.assertEqual((upload["width"], upload["height"]), (640, 400))
        self.assertEqual(upload["metadata_hints"]["prompt"], "a red fox in the snow, ultra detailed")
        created = self.client.post(
            "/api/items",
            {
                "upload_id": upload["upload_id"],
                "title": "Fox",
                "use_metadata_hints": True,
                "groups": ["Winter"],
                "tags": ["animals", "snow"],
                "is_favorite": True,
            },
        )
        self.assertEqual(created.status, 201)
        item = created.json()
        self.assertEqual(item["prompt"], "a red fox in the snow, ultra detailed")
        self.assertEqual(item["negative_prompt"], "blurry, watermark")
        self.assertEqual(item["model_name"], "realisticVisionV5")
        self.assertEqual((item["steps"], item["cfg_scale"], item["seed"]), (32, 6.5, "424242"))
        self.assertEqual(item["sampler"], "DPM++ 2M Karras")
        self.assertEqual([group["name"] for group in item["groups"]], ["Winter"])
        self.assertEqual([tag["name"] for tag in item["tags"]], ["animals", "snow"])
        self.assertTrue(item["has_thumb"])
        self.assertIn("clip skip", item["extra_parameters"])
        return item

    def _create_clip(self) -> dict:
        upload = self.upload(fake_mp4(width=1280, height=720, duration=12.5), name="clip.mp4", mime="video/mp4")
        self.assertEqual(upload["media_type"], "video")
        self.assertEqual(upload["duration"], 12.5)
        created = self.client.post("/api/items", {"upload_id": upload["upload_id"], "title": "Clip"})
        self.assertEqual(created.status, 201, created.text)
        item = created.json()
        self.assertEqual((item["width"], item["height"]), (1280, 720))
        self.assertFalse(item["has_preview"], "no ffmpeg in the sandbox: the preview is skipped, not faked")
        return item

    # -------------------------------------------------------------------- files
    def test_generated_files_are_served(self) -> None:
        thumb = self.client.get(self.fox["thumb_url"])
        self.assertEqual(thumb.status, 200)
        self.assertIn(thumb.header("content-type"), ("image/webp", "image/png"), "webp degrades when Pillow lacks the encoder")
        with Image.open(io.BytesIO(thumb.body)) as image:
            self.assertEqual(max(image.size), 96, "the configured thumbnail size must be used")
            self.assertAlmostEqual(image.size[0] / image.size[1], 640 / 400, places=2)

        original = self.client.get(self.fox["file_url"])
        self.assertEqual(original.status, 200)
        self.assertEqual(int(original.header("content-length")), self.fox["file_size"])

        download = self.client.get(self.fox["file_url"] + "?download=1")
        self.assertIn("attachment", download.header("content-disposition") or "")

        partial = self.client.request("GET", self.clip["file_url"], headers={"Range": "bytes=0-99"})
        self.assertEqual(partial.status, 206)
        self.assertEqual(partial.header("content-range"), f"bytes 0-99/{self.clip['file_size']}")
        self.assertEqual(len(partial.body), 100)

    # --------------------------------------------------------------------- feed
    def test_the_feed_pages_to_the_end_without_duplicates(self) -> None:
        seen: list[int] = []
        offset = 0
        while True:
            page = self.client.json("GET", f"/api/items?home=all&offset={offset}")
            self.assertEqual(page["limit"], 2, "the configured page size is the default")
            seen.extend(item["id"] for item in page["items"])
            if not page["has_more"]:
                break
            offset += page["limit"]
        self.assertEqual(sorted(seen), sorted([self.fox["id"], self.badge["id"], self.clip["id"]]))
        self.assertEqual(len(set(seen)), 3)

    def test_search_and_filters_reach_every_material(self) -> None:
        cases = {
            "q=fox": [self.fox["id"]],
            "q=animals": [self.fox["id"]],
            "q=Winter": [self.fox["id"]],
            "q=realisticvisionv5": [self.fox["id"]],
            "q=Badge&has_prompt=0": [self.badge["id"]],
            "type=video": [self.clip["id"]],
            "type=image&q=fox": [self.fox["id"]],
            "tag=logo": [self.badge["id"]],
            "group=Winter&favorite=1": [self.fox["id"]],
            "model=realisticVisionV5": [self.fox["id"]],
        }
        for query, expected in cases.items():
            with self.subTest(query=query):
                payload = self.client.json("GET", f"/api/items?home=all&{query}")
                self.assertEqual([item["id"] for item in payload["items"]], expected, query)

    # ------------------------------------------------------------------- editing
    def test_editing_changes_what_search_and_the_feed_show(self) -> None:
        edited = self.client.patch(
            f"/api/items/{self.fox['id']}",
            {"prompt": "an arctic fox under the aurora", "extra_parameters": "hires fix, 1.5x"},
        ).json()
        self.assertEqual(edited["prompt"], "an arctic fox under the aurora")
        self.assertEqual(edited["extra_parameters"], {"text": "hires fix, 1.5x"})
        self.assertEqual(self.client.json("GET", "/api/items?q=aurora&home=all")["total"], 1)
        self.assertEqual(self.client.json("GET", "/api/items?q=ultra&home=all")["total"], 0)
        feed = self.client.json("GET", "/api/items?sort=updated_desc&home=all")["items"]
        self.assertEqual(feed[0]["id"], self.fox["id"])

    def test_favorite_roundtrip(self) -> None:
        self.assertTrue(self.fox["is_favorite"])
        toggled = self.client.post(f"/api/items/{self.fox['id']}/favorite", {"is_favorite": False}).json()
        self.assertFalse(toggled["is_favorite"])
        self.assertEqual(self.client.json("GET", "/api/items?favorite=1&home=all")["total"], 0)
        self.client.post(f"/api/items/{self.badge['id']}/favorite", {"is_favorite": True})
        self.assertEqual([item["id"] for item in self.client.json("GET", "/api/items?favorite=1&home=all")["items"]], [self.badge["id"]])

    # --------------------------------------------------------------- organization
    def test_group_panel_listing_cover_and_membership(self) -> None:
        groups = self.client.json("GET", "/api/groups?limit=500&sort=name&q=wint")["groups"]
        self.assertEqual([group["name"] for group in groups], ["Winter"])
        group = groups[0]
        self.assertEqual(group["item_count"], 1)
        self.assertEqual(group["cover_media_id"], self.fox["id"])
        self.assertTrue(group["cover_thumb_url"].startswith(f"/api/items/{self.fox['id']}/thumb"))

        members = self.client.json("GET", f"/api/groups/{group['id']}/items?limit=24")
        self.assertEqual([item["id"] for item in members["items"]], [self.fox["id"]])

        moved = self.client.post(f"/api/items/{self.badge['id']}/groups", {"group_ids": [group["id"]]}).json()
        self.assertEqual([entry["id"] for entry in moved["groups"]], [group["id"]])
        pinned = self.client.patch(f"/api/groups/{group['id']}", {"cover_media_id": self.badge["id"]}).json()
        self.assertEqual(pinned["cover_media_id"], self.badge["id"])
        unpin = self.client.patch(f"/api/groups/{group['id']}", {"cover_media_id": None}).json()
        self.assertEqual(unpin["cover_media_id"], self.badge["id"], "the newest material becomes the cover again")
        self.assertEqual(unpin["item_count"], 2)

    def test_tag_panel_rename_merges_and_counters_follow(self) -> None:
        tags = self.client.json("GET", "/api/tags?limit=500&sort=popular")["tags"]
        self.assertEqual([tag["name"] for tag in tags], ["animals", "logo", "snow"])
        self.assertEqual(tags[0]["count"], 1)

        created = self.client.post("/api/tags", {"name": "wildlife"})
        self.assertEqual(created.status, 201)
        extra = created.json()
        merged = self.client.patch(f"/api/tags/{extra['id']}", {"name": "Animals"}).json()
        self.assertEqual(merged["id"], tags[0]["id"], "renaming onto an existing tag merges them")
        self.assertEqual(merged["count"], 1)
        detail = self.client.get(f"/api/items/{self.fox['id']}").json()
        self.assertEqual([tag["name"] for tag in detail["tags"]], ["animals", "snow"], "the surviving tag keeps its original spelling")

        removed = self.client.delete(f"/api/tags/{merged['id']}")
        self.assertEqual(removed.status, 204)
        remaining = self.client.json("GET", "/api/tags?limit=500")["tags"]
        self.assertEqual([tag["name"] for tag in remaining], ["logo", "snow"])
        self.assertEqual(self.client.json("GET", "/api/items?tag=Animals&home=all")["total"], 0)

    def test_stats_describe_the_library(self) -> None:
        stats = self.client.json("GET", "/api/stats")
        self.assertEqual(
            {key: stats[key] for key in ("items", "images", "videos", "favorites", "with_prompt", "groups", "tags")},
            {"items": 3, "images": 2, "videos": 1, "favorites": 1, "with_prompt": 1, "groups": 4, "tags": 3},
        )
        kinds = stats["storage"]["kinds"]
        self.assertEqual(kinds["originals"]["files"], 3)
        self.assertEqual(kinds["thumbs"]["files"], 2, "only images get a thumbnail")
        self.assertEqual(kinds["previews"]["files"], 0)
        self.assertEqual(kinds["uploads"]["files"], 0, "uploads are consumed, never left behind")
        self.assertGreater(stats["storage"]["database_bytes"], 0)
        self.assertEqual(stats["storage"]["total_bytes"], sum(kind["bytes"] for kind in kinds.values()))

    # ------------------------------------------------------------------ deletion
    def test_deleting_an_item_removes_the_row_and_its_files(self) -> None:
        item_id = self.badge["id"]
        self.assertEqual(self.client.delete(f"/api/items/{item_id}").status, 204)
        self.assertEqual(self.client.get(f"/api/items/{item_id}").status, 404)
        self.assertEqual(self.client.get(f"/api/items/{item_id}/thumb").status, 404)
        for root in (self.app.config.originals_dir, self.app.config.thumbnails_dir, self.app.config.previews_dir):
            self.assertEqual(list(root.glob(f"**/{item_id}.*")), [], f"{root.name} still holds files of item {item_id}")
        stats = self.client.json("GET", "/api/stats")
        self.assertEqual(stats["items"], 2)
        logo = [tag for tag in self.client.json("GET", "/api/tags?q=logo")["tags"] if tag["name"] == "logo"]
        self.assertEqual(logo[0]["count"], 0, "the tag survives with a zero counter until it is deleted")
        self.assertEqual(self.client.json("GET", "/api/items?q=Badge&home=all")["total"], 0)

    # ------------------------------------------------------------------ restart
    def test_settings_and_library_survive_a_restart(self) -> None:
        saved = self.client.put("/api/settings", {"items_per_page": 3, "thumbnail_max_edge": 128}).json()
        self.assertEqual((saved["items_per_page"], saved["thumbnail_max_edge"]), (3, 128))
        self.assertEqual(self.client.json("GET", "/api/items?home=all")["limit"], 3)

        self.app.db.close()
        reopened = Client(self.storage.app())
        settings = reopened.json("GET", "/api/settings")
        self.assertEqual((settings["items_per_page"], settings["thumbnail_max_edge"]), (3, 128))
        feed = reopened.json("GET", "/api/items?sort=created_asc&home=all")
        self.assertEqual([item["id"] for item in feed["items"]], [self.fox["id"], self.badge["id"], self.clip["id"]])
        detail = reopened.get(f"/api/items/{self.fox['id']}").json()
        self.assertEqual(detail["prompt"], "a red fox in the snow, ultra detailed")
        self.assertEqual([tag["name"] for tag in detail["tags"]], ["animals", "snow"])
        self.assertEqual([group["name"] for group in detail["groups"]], ["Winter"])
        self.assertEqual(reopened.get(f"/api/items/{self.fox['id']}/thumb").status, 200)

        # the saved thumbnail size only applies to material added afterwards
        upload = reopened.request(
            "POST",
            "/api/uploads",
            headers={"Content-Type": "multipart/form-data; boundary=TestBoundary42"},
            body=multipart_body({}, [("file", "later.png", "image/png", sample_png(size=(600, 300)))]),
        ).json()
        added = reopened.post("/api/items", {"upload_id": upload["upload_id"], "title": "Later"}).json()
        with Image.open(io.BytesIO(reopened.get(added["thumb_url"]).body)) as image:
            self.assertEqual(max(image.size), 128, "new material follows the saved size")
        reopened.app.db.close()


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
