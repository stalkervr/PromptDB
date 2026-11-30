"""End-to-end API behaviour for media items: upload, CRUD, feed, search, files."""

from __future__ import annotations

import unittest

from .support import Client, LibraryTestCase, multipart_body, sample_jpeg, sample_png


class ItemsApiTest(LibraryTestCase):
    config_overrides = {"items_per_page": 5, "thumbnail_max_edge": 64}

    # -------------------------------------------------------------- uploads
    def test_multipart_upload_reports_metadata(self) -> None:
        upload = self.upload(sample_png(size=(300, 150)), name="photo.png")
        self.assertEqual(upload["media_type"], "image")
        self.assertEqual((upload["width"], upload["height"]), (300, 150))
        self.assertTrue(upload["upload_id"])

    def test_upload_accepts_every_extension_alias_of_a_format(self) -> None:
        for name in ("photo.jpeg", "photo.jpg"):
            upload = self.upload(sample_jpeg(), name=name, mime="image/jpeg")
            self.assertEqual(upload["media_type"], "image", name)
            item = self.client.post("/api/items", {"upload_id": upload["upload_id"], "title": name})
            self.assertEqual(item.status, 201, item.text)

    def test_upload_rejects_disallowed_extension(self) -> None:
        response = self.client.request(
            "POST",
            "/api/uploads",
            headers={"Content-Type": "multipart/form-data; boundary=TestBoundary42"},
            body=multipart_body({}, [("file", "evil.exe", "application/octet-stream", b"MZ\x90\x00")]),
        )
        self.assertEqual(response.status, 422)
        self.assertEqual(response.json()["error"]["code"], "validation_error")

    def test_upload_can_be_discarded(self) -> None:
        upload = self.upload(sample_png())
        self.assertEqual(self.client.delete(f"/api/uploads/{upload['upload_id']}").status, 204)
        self.assertEqual(self.client.get(f"/api/uploads/{upload['upload_id']}").status, 404)

    def test_raw_body_upload(self) -> None:
        response = self.client.request(
            "POST", "/api/uploads?name=raw.png", headers={"Content-Type": "image/png"}, body=sample_png()
        )
        self.assertEqual(response.status, 201)
        self.assertEqual(response.json()["media_type"], "image")

    # ---------------------------------------------------------------- create
    def test_create_item_writes_original_and_thumbnail(self) -> None:
        item = self.create_item(sample_png(size=(400, 200)), title="Blue cat", prompt="a blue cat")
        self.assertEqual(item["title"], "Blue cat")
        self.assertTrue(item["thumb_url"])
        self.assertEqual(item["aspect_ratio"], round(400 / 200, 6))
        for url in (item["file_url"], item["thumb_url"]):
            self.assertEqual(self.client.get(url).status, 200)
        originals = list(self.storage.config.originals_dir.rglob("*.png"))
        thumbs = list(self.storage.config.thumbnails_dir.rglob("*"))
        self.assertEqual(len(originals), 1)
        self.assertEqual(len([path for path in thumbs if path.is_file()]), 1)

    def test_create_requires_valid_upload(self) -> None:
        self.assertEqual(self.client.post("/api/items", {"upload_id": "0" * 32}).status, 422)
        self.assertEqual(self.client.post("/api/items", {}).status, 422)

    def test_metadata_hints_fill_empty_fields(self) -> None:
        parameters = "a cat in a suit\nNegative prompt: blurry\nSteps: 24, CFG scale: 7, Seed: 99, Model: dreamlike"
        item = self.create_item(sample_png(text={"parameters": parameters}))
        self.assertEqual(item["prompt"], "a cat in a suit")
        self.assertEqual(item["negative_prompt"], "blurry")
        self.assertEqual(item["model_name"], "dreamlike")
        self.assertEqual(item["steps"], 24)
        self.assertEqual(item["cfg_scale"], 7.0)
        self.assertEqual(item["seed"], "99")

    def test_hints_can_be_declined(self) -> None:
        parameters = "a cat in a suit\nSteps: 24, Seed: 99"
        item = self.create_item(sample_png(text={"parameters": parameters}), use_metadata_hints=False)
        self.assertEqual(item["prompt"], "")
        self.assertIsNone(item["model_name"] or None)

    def test_each_upload_keeps_its_own_parameters(self) -> None:
        # The upload form is shared by every file in the queue, so it sends only
        # what the user typed: an absent field must come from the metadata of the
        # upload being created, never from the hints of another file.
        first = self.create_item(sample_png(text={"parameters": "a red car\nSteps: 21, Seed: 111"}))
        second = self.create_item(sample_png(text={"parameters": "a green house\nSteps: 33, Seed: 222"}))
        self.assertEqual((first["prompt"], first["seed"]), ("a red car", "111"))
        self.assertEqual((second["prompt"], second["seed"]), ("a green house", "222"))
        self.assertEqual((first["steps"], second["steps"]), (21, 33))

    def test_all_metadata_fields_roundtrip(self) -> None:
        item = self.create_item(
            sample_png(),
            title="Trip",
            description="somewhere",
            prompt="main prompt\nsecond line",
            negative_prompt="no blur",
            model_name="SDXL",
            seed="12345",
            sampler="Euler a",
            steps=30,
            cfg_scale=6.5,
            extra_parameters={"hires": "1.5x", "size": "1024x1024"},
            is_favorite=True,
        )
        self.assertEqual(item["prompt"], "main prompt\nsecond line")
        self.assertEqual(item["steps"], 30)
        self.assertEqual(item["extra_parameters"], {"hires": "1.5x", "size": "1024x1024"})
        self.assertTrue(item["is_favorite"])

    def test_validation_errors(self) -> None:
        response = self.client.post(
            "/api/items", {"upload_id": self.upload(sample_png())["upload_id"], "steps": "many"}
        )
        self.assertEqual(response.status, 422)
        response = self.client.post("/api/items", {"upload_id": self.upload(sample_png())["upload_id"], "title": "x" * 400})
        self.assertEqual(response.status, 422)

    # ------------------------------------------------------------- read/list
    def test_feed_pagination_and_no_duplicates(self) -> None:
        created = [self.create_item(sample_png(size=(100 + index, 100)), title=f"item {index}") for index in range(7)]
        first = self.client.json("GET", "/api/items?limit=5&home=all")
        self.assertEqual(first["total"], 7)
        self.assertEqual(len(first["items"]), 5)
        self.assertTrue(first["has_more"])
        second = self.client.json("GET", "/api/items?limit=5&offset=5&home=all")
        self.assertEqual(len(second["items"]), 2)
        self.assertFalse(second["has_more"])
        ids = [item["id"] for item in first["items"] + second["items"]]
        self.assertEqual(sorted(ids), sorted(item["id"] for item in created))
        self.assertEqual(len(set(ids)), 7)

    def test_sorting(self) -> None:
        self.create_item(sample_png(), title="banana")
        self.create_item(sample_png(), title="apple")
        titles = [item["title"] for item in self.client.json("GET", "/api/items?sort=title_asc&home=all")["items"]]
        self.assertEqual(titles, ["apple", "banana"])
        self.assertEqual(titles[::-1], [item["title"] for item in self.client.json("GET", "/api/items?sort=title_desc&home=all")["items"]])
        newest_first = self.client.json("GET", "/api/items?sort=created_desc&home=all")["items"]
        oldest_first = self.client.json("GET", "/api/items?sort=created_asc&home=all")["items"]
        self.assertEqual(newest_first[0]["id"], oldest_first[-1]["id"])
        self.assertEqual(self.client.get("/api/items?sort=nonsense&home=all").status, 400)

    def test_type_and_prompt_filters(self) -> None:
        self.create_item(sample_png(), title="with prompt", prompt="keep this")
        self.create_item(sample_jpeg(), title="without prompt")
        images_only = self.client.json("GET", "/api/items?type=image&home=all")
        self.assertEqual(images_only["total"], 2)
        self.assertEqual(self.client.json("GET", "/api/items?type=video&home=all")["total"], 0)
        with_prompt = self.client.json("GET", "/api/items?has_prompt=1&home=all")
        self.assertEqual([item["title"] for item in with_prompt["items"]], ["with prompt"])
        self.assertEqual(self.client.get("/api/items?type=bogus&home=all").status, 400)

    # ---------------------------------------------------------------- search
    def test_search_covers_fields_tags_groups_and_models(self) -> None:
        item = self.create_item(
            sample_png(),
            title="Neon city",
            prompt="cyberpunk skyline at night",
            negative_prompt="blurry",
            description="rooftop shot",
            model_name="midnight-xl",
            tags=["neon", "night"],
            groups=["Cyberpunk"],
        )
        expected = [item["id"]]
        for query in ("cyberpunk", "Neon", "rooftop", "blurry", "midnight-xl", "night", "CyberPunk"):
            with self.subTest(query=query):
                payload = self.client.json("GET", f"/api/items?home=all&q={query}")
                self.assertEqual([entry["id"] for entry in payload["items"]], expected, query)
        self.assertEqual(self.client.json("GET", "/api/items?q=nothing-matches-here&home=all")["total"], 0)

    def test_search_prefix_matches(self) -> None:
        self.create_item(sample_png(), prompt="photosynthesis study")
        self.assertEqual(self.client.json("GET", "/api/items?q=photosynth&home=all")["total"], 1)

    def test_search_quotes_do_not_break_the_query(self) -> None:
        self.create_item(sample_png(), prompt='a "quoted" phrase')
        self.assertEqual(self.client.json("GET", "/api/items?q=quoted&home=all")["total"], 1)
        self.assertEqual(self.client.get('/api/items?q=%22%29%20OR%20').status, 200)

    # --------------------------------------------------------------- grouping
    def test_group_and_tag_filters_combine_with_feed(self) -> None:
        first = self.create_item(sample_png(), title="first", tags=["red"], groups=["Set A"])
        second = self.create_item(sample_png(), title="second", tags=["blue"], groups=["Set A", "Set B"])
        self.assertEqual(
            [i["id"] for i in self.client.json("GET", "/api/items?group=Set%20A&home=all")["items"]],
            [second["id"], first["id"]],
        )
        in_both = self.client.json("GET", "/api/items?group=Set%20A&group=Set%20B&home=all")
        self.assertEqual([item["id"] for item in in_both["items"]], [second["id"], first["id"]])
        intersection = self.client.json("GET", "/api/items?group=Set%20A&group=Set%20B&group_match=all&home=all")
        self.assertEqual([item["id"] for item in intersection["items"]], [second["id"]])
        tag_intersection = self.client.json("GET", "/api/items?tag=red&tag=blue&tag_match=all&home=all")
        self.assertEqual(tag_intersection["total"], 0)
        self.assertEqual(self.client.get("/api/items?group=Set%20A&group_match=maybe&home=all").status, 400)
        by_tag = self.client.json("GET", "/api/items?tag=red&home=all")
        self.assertEqual([item["id"] for item in by_tag["items"]], [first["id"]])
        self.assertEqual(self.client.json("GET", "/api/items?tag=missing&home=all")["total"], 0)

    def test_item_starts_without_groups_or_tags(self) -> None:
        item = self.create_item(sample_png())
        detail = self.client.get(f"/api/items/{item['id']}").json()
        self.assertEqual(detail["groups"], [])
        self.assertEqual(detail["tags"], [])

    # ------------------------------------------------------------- mutations
    def test_patch_metadata(self) -> None:
        item = self.create_item(sample_png(), title="old", prompt="old prompt", tags=["a"], groups=["G1"])
        updated = self.client.patch(f"/api/items/{item['id']}", {"title": "new", "tags": ["b", "c"], "groups": ["G2"]}).json()
        self.assertEqual(updated["title"], "new")
        self.assertEqual(updated["prompt"], "old prompt")
        self.assertEqual([tag["name"] for tag in updated["tags"]], ["b", "c"])
        self.assertEqual([group["name"] for group in updated["groups"]], ["G2"])
        self.assertEqual(self.client.patch(f"/api/items/{item['id']}", {"steps": -5}).status, 422)

    def test_patch_replaces_file_and_removes_old_one(self) -> None:
        item = self.create_item(sample_png(size=(300, 100)), title="keep")
        original_files = list(self.storage.config.originals_dir.rglob("*"))
        upload = self.upload(sample_jpeg(size=(200, 400)))
        updated = self.client.patch(f"/api/items/{item['id']}", {"upload_id": upload["upload_id"]}).json()
        self.assertEqual(updated["mime_type"], "image/jpeg")
        self.assertEqual((updated["width"], updated["height"]), (200, 400))
        self.assertEqual(updated["title"], "keep")
        remaining = sorted(path.name for path in self.storage.config.originals_dir.rglob("*"))
        remaining = [name for name in remaining if not name.endswith("/") and "." in name]
        self.assertEqual(len(remaining), 1)
        self.assertTrue(remaining[0].endswith(".jpg"))
        self.assertTrue(original_files)

    def test_favorite_toggle_and_filter(self) -> None:
        item = self.create_item(sample_png())
        self.assertEqual(self.client.post(f"/api/items/{item['id']}/favorite", {}).json()["is_favorite"], True)
        self.assertEqual(self.client.json("GET", "/api/items?favorite=1&home=all")["total"], 1)
        self.assertEqual(self.client.post(f"/api/items/{item['id']}/favorite", {"is_favorite": False}).json()["is_favorite"], False)
        self.assertEqual(self.client.json("GET", "/api/items?favorite=1&home=all")["total"], 0)

    def test_delete_removes_row_and_files(self) -> None:
        item = self.create_item(sample_png())
        self.assertEqual(self.client.delete(f"/api/items/{item['id']}").status, 204)
        self.assertEqual(self.client.get(f"/api/items/{item['id']}").status, 404)
        self.assertEqual(self.client.get(item["thumb_url"]).status, 404)
        self.assertEqual([path for path in self.storage.config.originals_dir.rglob("*") if path.is_file()], [])
        self.assertEqual([path for path in self.storage.config.thumbnails_dir.rglob("*") if path.is_file()], [])
        self.assertEqual(list(self.storage.config.thumbnails_dir.iterdir()), [])

    def test_missing_item_is_404(self) -> None:
        self.assertEqual(self.client.get("/api/items/9999?home=all").status, 404)
        self.assertEqual(self.client.patch("/api/items/9999", {"title": "x"}).status, 404)
        self.assertEqual(self.client.delete("/api/items/9999").status, 404)
        self.assertEqual(self.client.get("/api/items/abc?home=all").status, 404)

    # -------------------------------------------------------- media delivery
    def test_file_delivery_headers_caching_and_range(self) -> None:
        item = self.create_item(sample_png(size=(300, 150)))
        full = self.client.get(item["file_url"])
        self.assertEqual(full.status, 200)
        self.assertEqual(full.header("Content-Type"), "image/png")
        self.assertEqual(full.header("Accept-Ranges"), "bytes")
        etag = full.header("ETag")
        self.assertEqual(self.client.get(item["file_url"], headers={"If-None-Match": etag}).status, 304)

        partial = self.client.get(item["file_url"], headers={"Range": "bytes=10-19"})
        self.assertEqual(partial.status, 206)
        self.assertEqual(partial.header("Content-Range"), f"bytes 10-19/{len(full.body)}")
        self.assertEqual(len(partial.body), 10)
        self.assertEqual(partial.body, full.body[10:20])

        suffix = self.client.get(item["file_url"], headers={"Range": f"bytes={len(full.body) - 5}-"})
        self.assertEqual(suffix.status, 206)
        self.assertEqual(len(suffix.body), 5)

        broken = self.client.get(item["file_url"], headers={"Range": "bytes=999999-1000000"})
        self.assertEqual(broken.status, 416)

    def test_download_sets_content_disposition(self) -> None:
        item = self.create_item(sample_png(), title="named")
        response = self.client.get(item["file_url"] + "?download=1")
        self.assertIn("attachment", response.header("Content-Disposition") or "")

    def test_thumb_cache_is_immutable(self) -> None:
        item = self.create_item(sample_png())
        response = self.client.get(item["thumb_url"])
        self.assertIn("immutable", response.header("Cache-Control") or "")

    def test_preview_missing_is_404(self) -> None:
        item = self.create_item(sample_png())
        self.assertEqual(self.client.get(f"/api/items/{item['id']}/preview").status, 404)

    # ------------------------------------------------------------ persistence
    def test_library_survives_reopen(self) -> None:
        item = self.create_item(sample_png(), title="durable", prompt="still here", tags=["keep"])
        self.app.db.close()
        reopened = Client(self.storage.app())
        payload = reopened.json("GET", "/api/items?q=still&home=all")
        self.assertEqual([entry["id"] for entry in payload["items"]], [item["id"]])
        detail = reopened.get(f"/api/items/{item['id']}").json()
        self.assertEqual(detail["title"], "durable")
        self.assertEqual([tag["name"] for tag in detail["tags"]], ["keep"])
        reopened.app.db.close()


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
