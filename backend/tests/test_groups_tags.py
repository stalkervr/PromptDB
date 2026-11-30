"""Groups, tags, favorites and statistics endpoints (spec §6, §7, §9, §17)."""

from __future__ import annotations

import unittest

from .support import LibraryTestCase, sample_jpeg, sample_png


class GroupsApiTest(LibraryTestCase):
    default_groups = False
    def test_group_crud_roundtrip(self) -> None:
        item = self.create_item(sample_png(), title="first")
        created = self.client.post("/api/groups", {"name": "Wallpapers", "description": "desktop set"}).json()
        self.assertEqual(created["name"], "Wallpapers")
        self.assertEqual(created["description"], "desktop set")
        self.assertEqual(created["item_count"], 0)
        self.assertIsNone(created["cover_thumb_url"])

        listed = self.client.json("GET", "/api/groups")
        self.assertEqual(listed["total"], 1)
        self.assertEqual([group["name"] for group in listed["groups"]], ["Wallpapers"])

        updated = self.client.patch(f"/api/groups/{created['id']}", {"name": "Wallpapers HD", "description": ""}).json()
        self.assertEqual(updated["name"], "Wallpapers HD")
        self.assertEqual(updated["description"], "")

        self.client.post(f"/api/items/{item['id']}/groups", {"group_ids": [created["id"]]})
        self.assertEqual(self.client.get("/api/groups").json()["groups"][0]["item_count"], 1)

        self.assertEqual(self.client.delete(f"/api/groups/{created['id']}").status, 204)
        self.assertEqual(self.client.get(f"/api/groups/{created['id']}").status, 404)
        self.assertEqual(self.client.json("GET", "/api/groups")["total"], 0)
        self.assertEqual(self.client.get(f"/api/items/{item['id']}").json()["groups"], [])
        self.assertEqual(self.client.get(f"/api/items/{item['id']}/file").status, 200)

    def test_group_name_conflicts_and_validation(self) -> None:
        first = self.client.post("/api/groups", {"name": "Set"}).json()
        self.assertEqual(self.client.post("/api/groups", {"name": "SET"}).status, 409)
        second = self.client.post("/api/groups", {"name": "Other"}).json()
        self.assertEqual(self.client.patch(f"/api/groups/{second['id']}", {"name": "set"}).status, 409)
        self.assertEqual(self.client.post("/api/groups", {"name": "   "}).status, 422)
        self.assertEqual(self.client.post("/api/groups", {"name": "x" * 200}).status, 422)
        self.assertEqual(self.client.patch(f"/api/groups/{first['id']}", {}).status, 400)
        self.assertEqual(self.client.patch("/api/groups/9999", {"name": "ghost"}).status, 404)
        self.assertEqual(self.client.delete("/api/groups/not-a-number").status, 404)

    def test_group_membership_endpoints(self) -> None:
        item = self.create_item(sample_png())
        group = self.client.post("/api/groups", {"name": "Manual"}).json()

        updated = self.client.post(f"/api/items/{item['id']}/groups", {"group_ids": [group["id"]]}).json()
        self.assertEqual([entry["name"] for entry in updated["groups"]], ["Manual"])
        self.client.post(f"/api/items/{item['id']}/groups", {"group_id": group["id"]})
        self.assertEqual(len(self.client.get(f"/api/items/{item['id']}").json()["groups"]), 1)

        removed = self.client.delete(f"/api/items/{item['id']}/groups/{group['id']}").json()
        self.assertEqual(removed["groups"], [])
        self.assertEqual(self.client.post(f"/api/items/{item['id']}/groups", {}).status, 400)
        self.assertEqual(self.client.post(f"/api/items/{item['id']}/groups", {"group_ids": [4242]}).status, 404)

    def test_group_items_feed_reuses_feed_filters(self) -> None:
        group = self.client.post("/api/groups", {"name": "Set A"}).json()
        for index, title in enumerate(("alpha", "beta one", "gamma")):
            item = self.create_item(sample_png(), title=title, prompt=f"prompt {index}")
            self.client.post(f"/api/items/{item['id']}/groups", {"group_id": group["id"]})
        other = self.create_item(sample_png(), title="outside")
        self.client.patch(f"/api/items/{other['id']}", {"groups": ["Set A"]})

        page = self.client.json("GET", f"/api/groups/{group['id']}/items?limit=2")
        self.assertEqual(page["total"], 4)
        self.assertEqual(len(page["items"]), 2)
        self.assertTrue(page["has_more"])

        titles = [item["title"] for item in self.client.json("GET", f"/api/groups/{group['id']}/items?sort=title_asc")["items"]]
        self.assertEqual(titles, ["alpha", "beta one", "gamma", "outside"])
        searched = self.client.json("GET", f"/api/groups/{group['id']}/items?q=beta")
        self.assertEqual([item["title"] for item in searched["items"]], ["beta one"])
        self.assertEqual(self.client.get("/api/groups/9999/items").status, 404)

    def test_cover_follows_newest_item_and_can_be_pinned(self) -> None:
        first = self.create_item(sample_png(), title="first")
        second = self.create_item(sample_jpeg(), title="second")
        group = self.client.post("/api/groups", {"name": "Covers"}).json()
        for item in (first, second):
            self.client.post(f"/api/items/{item['id']}/groups", {"group_id": group["id"]})

        detail = self.client.get(f"/api/groups/{group['id']}").json()
        self.assertEqual(detail["cover_media_id"], second["id"])
        self.assertTrue(detail["cover_thumb_url"].startswith("/api/items/"))
        self.assertEqual(self.client.get(detail["cover_thumb_url"]).status, 200)

        pinned = self.client.patch(f"/api/groups/{group['id']}", {"cover_media_id": first["id"]}).json()
        self.assertEqual(pinned["cover_media_id"], first["id"])
        self.assertEqual(self.client.patch(f"/api/groups/{group['id']}", {"cover_media_id": 999999}).status, 404)
        cleared = self.client.patch(f"/api/groups/{group['id']}", {"cover_media_id": None}).json()
        self.assertEqual(cleared["cover_media_id"], second["id"], "falls back to the newest item")

    def test_group_search_and_sorting(self) -> None:
        small = self.client.post("/api/groups", {"name": "Alpha", "description": "few"}).json()
        big = self.client.post("/api/groups", {"name": "Beta", "description": "many"}).json()
        for _ in range(3):
            item = self.create_item(sample_png())
            self.client.post(f"/api/items/{item['id']}/groups", {"group_id": big["id"]})

        found = self.client.json("GET", "/api/groups?q=alph")
        self.assertEqual([group["name"] for group in found["groups"]], ["Alpha"])
        self.assertEqual(self.client.json("GET", "/api/groups?q=many")["total"], 1)
        by_items = self.client.json("GET", "/api/groups?sort=items_desc")
        self.assertEqual([group["name"] for group in by_items["groups"]], ["Beta", "Alpha"])
        self.assertEqual(self.client.get("/api/groups?sort=nope").status, 400)


class TagsApiTest(LibraryTestCase):
    def test_tag_crud_with_counters(self) -> None:
        item = self.create_item(sample_png(), title="one")
        created = self.client.post("/api/tags", {"name": "Landscape"}).json()
        self.assertEqual(created["name"], "Landscape")
        self.assertEqual(created["count"], 0)

        self.client.post(f"/api/items/{item['id']}/tags", {"tag_ids": [created["id"]]}).json()
        self.assertEqual(self.client.json("GET", "/api/tags")["tags"][0]["count"], 1)
        self.assertEqual(self.client.patch(f"/api/tags/{created['id']}", {"name": "nature"}).json()["name"], "nature")
        self.assertEqual(self.client.post("/api/tags", {"name": "NATURE"}).status, 409)
        self.assertEqual(self.client.delete(f"/api/tags/{created['id']}").status, 204)
        self.assertEqual(self.client.get(f"/api/tags/{created['id']}").status, 404)
        self.assertEqual(self.client.get(f"/api/items/{item['id']}").json()["tags"], [])
        self.assertEqual(self.client.get(f"/api/items/{item['id']}/file").status, 200)

    def test_tag_membership_endpoints(self) -> None:
        item = self.create_item(sample_png())
        tag = self.client.post("/api/tags", {"name": "red"}).json()
        updated = self.client.post(f"/api/items/{item['id']}/tags", {"tag_id": tag["id"]}).json()
        self.assertEqual([entry["name"] for entry in updated["tags"]], ["red"])
        self.client.post(f"/api/items/{item['id']}/tags", {"tag_ids": ["new tag"]})
        self.assertEqual([entry["name"] for entry in self.client.get(f"/api/items/{item['id']}").json()["tags"]], ["new tag", "red"])
        removed = self.client.delete(f"/api/items/{item['id']}/tags/{tag['id']}").json()
        self.assertEqual([entry["name"] for entry in removed["tags"]], ["new tag"])
        self.assertEqual(self.client.post(f"/api/items/{item['id']}/tags", {}).status, 400)

    def test_rename_merges_duplicate_tags(self) -> None:
        first = self.client.post("/api/tags", {"name": "cat"}).json()
        second = self.client.post("/api/tags", {"name": "Cat!"}).json()
        for index in range(2):
            item = self.create_item(sample_png(), title=f"item {index}")
            self.client.post(f"/api/items/{item['id']}/tags", {"tag_ids": [first["id"]]})
        item = self.create_item(sample_png(), title="other")
        self.client.post(f"/api/items/{item['id']}/tags", {"tag_ids": [second["id"]]})

        merged = self.client.patch(f"/api/tags/{second['id']}", {"name": "cat"}).json()
        self.assertEqual(merged["id"], first["id"])
        self.assertEqual(merged["count"], 3)
        self.assertEqual(self.client.get(f"/api/tags/{second['id']}").status, 404)
        self.assertEqual(self.client.json("GET", "/api/items?tag=cat&home=all")["total"], 3)

    def test_explicit_merge_into(self) -> None:
        source = self.client.post("/api/tags", {"name": "tmp"}).json()
        target = self.client.post("/api/tags", {"name": "keep"}).json()
        item = self.create_item(sample_png())
        self.client.post(f"/api/items/{item['id']}/tags", {"tag_ids": [source["id"], target["id"]]})
        merged = self.client.patch(f"/api/tags/{source['id']}", {"merge_into": target["id"]}).json()
        self.assertEqual(merged["id"], target["id"])
        self.assertEqual(merged["count"], 1)
        self.assertEqual(self.client.get(f"/api/tags/{source['id']}").status, 404)
        self.assertEqual(self.client.patch(f"/api/tags/{target['id']}", {}).status, 400)

    def test_tag_items_listing_and_popular(self) -> None:
        tag = self.client.post("/api/tags", {"name": "night"}).json()
        other = self.client.post("/api/tags", {"name": "day"}).json()
        night = self.create_item(sample_png(), title="night city", prompt="neon")
        self.client.post(f"/api/items/{night['id']}/tags", {"tag_id": tag["id"]})
        self.client.post(f"/api/items/{night['id']}/tags", {"tag_id": other["id"]})
        self.create_item(sample_png(), title="unrelated")

        page = self.client.json("GET", f"/api/tags/{tag['id']}/items")
        self.assertEqual(page["total"], 1)
        self.assertEqual(page["items"][0]["title"], "night city")
        filtered = self.client.json("GET", f"/api/tags/{tag['id']}/items?q=unrelated")
        self.assertEqual(filtered["total"], 0)
        self.assertEqual(self.client.get("/api/tags/9999/items").status, 404)

        for _ in range(2):
            item = self.create_item(sample_png())
            self.client.post(f"/api/items/{item['id']}/tags", {"tag_id": other["id"]})
        popular = self.client.json("GET", "/api/tags/popular?limit=1")
        self.assertEqual([entry["name"] for entry in popular["tags"]], ["day"])
        listed = self.client.json("GET", "/api/tags?sort=name")
        self.assertEqual([entry["name"] for entry in listed["tags"]], ["day", "night"])


class StatsTest(LibraryTestCase):
    default_groups = False
    def test_stats_report_counts_and_storage_usage(self) -> None:
        item = self.create_item(sample_png(), title="counted", prompt="yes", is_favorite=True, groups=["G"], tags=["t"])
        stats = self.client.json("GET", "/api/stats")
        self.assertEqual(stats["items"], 1)
        self.assertEqual(stats["images"], 1)
        self.assertEqual(stats["videos"], 0)
        self.assertEqual(stats["favorites"], 1)
        self.assertEqual(stats["with_prompt"], 1)
        self.assertEqual(stats["groups"], 1)
        self.assertEqual(stats["tags"], 1)
        self.assertGreater(stats["storage"]["total_bytes"], 0)
        self.assertEqual(stats["storage"]["kinds"]["originals"]["files"], 1)
        self.assertGreater(stats["storage"]["database_bytes"], 0)
        self.assertTrue(self.client.get(f"/api/items/{item['id']}/thumb").status == 200)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
