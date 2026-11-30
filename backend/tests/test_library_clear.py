"""Clearing the library from the settings page (spec §15).

A purge may cover the whole library or only the materials of the groups picked in
Settings, including the materials that never got a group. Groups and tags survive;
only materials and their files on disk go away, and a safety copy is expected to
be written before anything is deleted.
"""

from __future__ import annotations

from tests.support import LibraryTestCase, sample_jpeg, sample_png


class LibraryClearTests(LibraryTestCase):
    def setUp(self) -> None:
        super().setUp()
        groups = self.client.json("GET", "/api/groups?limit=500&sort=name")["groups"]
        self.by_name = {group["name"]: group for group in groups}
        self.persons = self.by_name["Persons"]
        self.style = self.by_name["Style"]
        self.in_persons = self.create_item(sample_png(), title="portrait", groups=["Persons"])
        self.in_both = self.create_item(sample_png(), title="study", groups=["Persons", "Style"])
        self.in_style = self.create_item(sample_png(), title="landscape", groups=["Style"])
        self.loose = self.create_item(sample_jpeg(), title="never filed")

    def remaining(self) -> list[int]:
        body = self.client.json("GET", "/api/items?home=all&limit=200")
        return sorted(item["id"] for item in body["items"])

    def files_on_disk(self) -> list[str]:
        paths: list[str] = []
        for root in (
            self.storage.config.originals_dir,
            self.storage.config.thumbnails_dir,
            self.storage.config.previews_dir,
        ):
            paths.extend(str(path.relative_to(root)) for path in root.rglob("*") if path.is_file())
        return sorted(paths)

    def test_a_group_clears_only_its_materials(self) -> None:
        response = self.client.post("/api/library/clear", {"group_ids": [self.persons["id"]], "backup": False})
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(response.json()["removed"], 2)
        self.assertEqual(response.json()["groups"], ["Persons"])
        self.assertEqual(self.remaining(), sorted([self.in_style["id"], self.loose["id"]]))

    def test_a_material_in_a_cleared_group_goes_even_when_it_has_other_groups(self) -> None:
        self.client.post("/api/library/clear", {"group_ids": [self.persons["id"]], "backup": False})
        self.assertNotIn(self.in_both["id"], self.remaining())
        members = self.client.json("GET", f"/api/groups/{self.style['id']}/items")["items"]
        self.assertEqual([item["id"] for item in members], [self.in_style["id"]])

    def test_the_files_of_removed_materials_leave_the_disk(self) -> None:
        # an original plus a thumbnail per material
        self.assertEqual(len(self.files_on_disk()), 8)
        self.client.post("/api/library/clear", {"group_ids": [self.style["id"]], "backup": False})
        self.assertEqual(len(self.files_on_disk()), 4)
        for item in (self.in_style, self.in_both):
            self.assertEqual(self.client.get(f"/api/items/{item['id']}").status, 404)
        for item in (self.in_persons, self.loose):
            response = self.client.get(f"/api/items/{item['id']}/file")
            self.assertEqual(response.status, 200, item["title"])

    def test_the_no_group_entry_clears_only_unfiled_materials(self) -> None:
        response = self.client.post("/api/library/clear", {"group_ids": ["none"], "backup": False})
        self.assertEqual(response.json()["removed"], 1)
        self.assertTrue(response.json()["no_group"])
        self.assertEqual(self.remaining(), sorted([self.in_persons["id"], self.in_both["id"], self.in_style["id"]]))
        self.assertEqual(self.client.json("GET", "/api/stats")["ungrouped"], 0)

    def test_group_and_tag_definitions_survive_a_full_clear(self) -> None:
        self.client.post(f"/api/items/{self.loose['id']}/tags", {"tag_ids": ["keep-me"]})
        response = self.client.post("/api/library/clear", {"all": True, "backup": False})
        self.assertEqual(response.json()["removed"], 4)
        self.assertEqual(self.remaining(), [])
        self.assertEqual(self.files_on_disk(), [])
        self.assertEqual(self.client.json("GET", "/api/stats")["groups"], 3)
        tags = self.client.json("GET", "/api/tags?limit=50")["tags"]
        self.assertEqual([tag["name"] for tag in tags], ["keep-me"])

    def test_an_automated_copy_is_written_before_the_purge(self) -> None:
        out = self.storage.config.backup_dir
        before = list(out.glob("promptdb-*.tar.gz")) if out.is_dir() else []
        response = self.client.post("/api/library/clear", {"all": True})
        self.assertEqual(response.status, 200, response.text)
        name = response.json()["backup"]
        self.assertTrue(name and name.startswith("promptdb-") and name.endswith(".tar.gz"))
        after = list(out.glob("promptdb-*.tar.gz"))
        self.assertEqual(len(after) - len(before), 1)
        self.assertIn(name, [path.name for path in after])
        self.assertGreater((out / name).stat().st_size, 0)

    def test_a_copy_can_be_declined(self) -> None:
        out = self.storage.config.backup_dir
        response = self.client.post("/api/library/clear", {"group_ids": [self.style["id"]], "backup": False})
        self.assertIsNone(response.json()["backup"])
        self.assertEqual(list(out.glob("promptdb-*.tar.gz")), [])

    def test_the_group_list_is_cleaned_of_removed_material_counts(self) -> None:
        self.client.post("/api/library/clear", {"group_ids": [self.style["id"], "none"], "backup": False})
        groups = self.client.json("GET", "/api/groups?limit=500&sort=name")["groups"]
        counts = {group["name"]: group["item_count"] for group in groups}
        self.assertEqual(counts["Style"], 0)
        self.assertEqual(counts["Persons"], 1)
        self.assertEqual(counts["Environment"], 0)

    def test_search_stops_matching_removed_materials(self) -> None:
        self.assertEqual(self.client.json("GET", "/api/items?q=portrait&home=all")["total"], 1)
        self.client.post("/api/library/clear", {"group_ids": [self.persons["id"]], "backup": False})
        self.assertEqual(self.client.json("GET", "/api/items?q=portrait&home=all")["total"], 0)

    def test_the_request_says_what_to_clear(self) -> None:
        for body in ({}, {"group_ids": []}, {"all": False}, {"group_ids": [""]}):
            with self.subTest(body=body):
                response = self.client.post("/api/library/clear", body)
                self.assertEqual(response.status, 422, response.text)

    def test_unknown_group_ids_are_refused(self) -> None:
        response = self.client.post("/api/library/clear", {"group_ids": [self.persons["id"], 4242], "backup": False})
        self.assertEqual(response.status, 422)
        self.assertIn("4242", response.json()["error"]["message"])
        self.assertEqual(self.remaining(), sorted(i["id"] for i in (self.in_persons, self.in_both, self.in_style, self.loose)))

    def test_an_empty_library_has_nothing_to_clear(self) -> None:
        self.client.post("/api/library/clear", {"all": True, "backup": False})
        response = self.client.post("/api/library/clear", {"all": True})
        self.assertEqual(response.status, 422)
        self.assertEqual(list(self.storage.config.backup_dir.glob("promptdb-*.tar.gz")), [])
