"""Home page curation: the feed shows only the groups ticked in Settings.

Three groups ship with every library (Persons / Environment / Style) and are on
the home page from the first run. Anything else starts hidden, and an empty
selection means an empty home page — curation is the user's call.
"""

from __future__ import annotations

import shutil
import unittest
from pathlib import Path

from app.app import Application
from app.db import Database
from tests.support import LibraryTestCase, TempStorage, make_config, sample_jpeg, sample_png

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


class GroupLookupMixin:
    def groups_by_name(self) -> dict[str, dict]:
        payload = self.client.json("GET", "/api/groups?limit=500&sort=name")
        return {row["name"]: row for row in payload["groups"]}

    def ids(self, query: str = "") -> list[int]:
        return [item["id"] for item in self.client.json("GET", f"/api/items?{query}")["items"]]

    def save_groups(self, ids: list[int]) -> dict:
        response = self.client.put("/api/settings", {"home_group_ids": ids})
        self.assertEqual(response.status, 200, response.text)
        return response.json()


class SeededGroupsTests(GroupLookupMixin, LibraryTestCase):
    def test_the_library_starts_with_three_visible_groups(self) -> None:
        groups = self.groups_by_name()
        self.assertEqual(sorted(groups), ["Environment", "Persons", "Style"])
        self.assertTrue(all(row["show_on_home"] for row in groups.values()), groups)
        self.assertEqual(self.client.json("GET", "/api/settings")["home_group_ids"], sorted(row["id"] for row in groups.values()))

    def test_user_groups_start_hidden(self) -> None:
        created = self.client.post("/api/groups", {"name": "Cinematic"}).json()
        self.assertFalse(created["show_on_home"])
        self.assertNotIn(created["id"], self.client.json("GET", "/api/settings")["home_group_ids"])

    def test_settings_home_groups_follow_the_database(self) -> None:
        visible = self.client.json("GET", "/api/settings")["home_group_ids"]
        self.app.db.execute("UPDATE groups SET show_on_home = 0 WHERE name = 'Style'")
        self.assertEqual(self.client.json("GET", "/api/settings")["home_group_ids"], [id_ for id_ in visible if id_ not in {
            row["id"] for row in self.app.db.query("SELECT id FROM groups WHERE name = 'Style'")
        }])

    def test_seeding_a_group_named_persons_does_not_create_a_duplicate(self) -> None:
        created = self.client.post("/api/groups", {"name": "persons"})
        self.assertEqual(created.status, 409)


class HomeFeedTests(GroupLookupMixin, LibraryTestCase):
    def setUp(self) -> None:
        super().setUp()
        groups = self.groups_by_name()
        self.persons = self.create_item(sample_png(), title="in the persons group", groups=["Persons"])
        self.style = self.create_item(sample_jpeg(), title="in the style group", groups=["Style"])
        self.custom = self.create_item(sample_png(), title="in a hidden group", groups=["Cinematic"])
        self.loose = self.create_item(sample_png(), title="in no group at all")
        self.cinematic_id = self.groups_by_name()["Cinematic"]["id"]
        self.persons_id = groups["Persons"]["id"]
        self.style_id = groups["Style"]["id"]

    def test_home_shows_only_the_materials_of_visible_groups(self) -> None:
        self.assertEqual(sorted(self.ids()), sorted([self.persons["id"], self.style["id"]]))

    def test_the_response_says_the_feed_is_curated(self) -> None:
        self.assertTrue(self.client.json("GET", "/api/items")["filters"]["home_only"])
        self.assertFalse(self.client.json("GET", "/api/items?home=all")["filters"]["home_only"])

    def test_home_all_shows_the_whole_library(self) -> None:
        every = sorted([self.persons["id"], self.style["id"], self.custom["id"], self.loose["id"]])
        self.assertEqual(sorted(self.ids("home=all")), every)
        self.assertEqual(self.client.json("GET", "/api/items?home=all")["total"], 4)

    def test_favorites_are_not_limited_to_the_home_groups(self) -> None:
        for item in (self.custom, self.persons):
            self.client.post(f"/api/items/{item['id']}/favorite", {"is_favorite": True})
        self.assertEqual(self.ids("favorite=1&home=all"), [self.custom["id"], self.persons["id"]])
        self.assertEqual(self.ids("favorite=1"), [self.persons["id"]])

    def test_an_explicit_group_filter_overrides_the_curation(self) -> None:
        self.assertEqual(self.ids(f"group={self.cinematic_id}"), [self.custom["id"]])
        self.assertEqual(self.ids("group=Cinematic"), [self.custom["id"]])
        self.assertEqual(self.client.json("GET", "/api/items?group=Cinematic")["filters"]["home_only"], False)

    def test_a_group_listing_shows_every_member(self) -> None:
        members = self.client.json("GET", f"/api/groups/{self.cinematic_id}/items")
        self.assertEqual([item["id"] for item in members["items"]], [self.custom["id"]])

    def test_a_tag_filter_narrows_the_curated_set(self) -> None:
        self.client.post(f"/api/items/{self.custom['id']}/tags", {"tag_ids": ["neon"]})
        self.client.post(f"/api/items/{self.persons['id']}/tags", {"tag_ids": ["neon"]})
        self.assertEqual(self.ids("tag=neon"), [self.persons["id"]])
        self.assertEqual(sorted(self.ids("tag=neon&home=all")), sorted([self.persons["id"], self.custom["id"]]))

    def test_type_and_search_filters_narrow_the_curated_set(self) -> None:
        self.assertEqual(sorted(self.ids("type=image")), sorted([self.persons["id"], self.style["id"]]))
        self.assertEqual(self.ids("type=video"), [])
        self.assertEqual(sorted(self.ids("type=image&home=all")), sorted([self.persons["id"], self.style["id"], self.custom["id"], self.loose["id"]]))
        self.assertEqual(self.ids("q=hidden"), [])
        self.assertEqual(self.ids("q=hidden&home=all"), [self.custom["id"]])

    def test_unticking_every_group_empties_the_home_page(self) -> None:
        payload = self.save_groups([])
        self.assertEqual(payload["home_group_ids"], [])
        self.assertEqual(self.ids(), [])
        self.assertEqual(self.client.json("GET", "/api/items")["total"], 0)
        # everything else keeps working
        self.assertEqual(self.ids("home=all").count(self.loose["id"]), 1)

    def test_picking_a_group_adds_its_materials_to_the_home_page(self) -> None:
        self.save_groups([self.cinematic_id])
        self.assertEqual(self.ids(), [self.custom["id"]])
        self.assertEqual(sorted(self.client.json("GET", "/api/settings")["home_group_ids"]), [self.cinematic_id])

    def test_new_material_in_a_visible_group_appears_at_once(self) -> None:
        added = self.create_item(sample_png(), title="fresh", groups=["Environment"])
        self.assertIn(added["id"], self.ids())

    def test_paging_counts_the_curated_set(self) -> None:
        self.client.put("/api/settings", {"items_per_page": 1, "home_group_ids": [self.persons_id, self.style_id]})
        page = self.client.json("GET", "/api/items?limit=1&offset=0")
        self.assertEqual(page["total"], 2)
        self.assertTrue(page["has_more"])
        self.assertEqual(len(self.ids("limit=1&offset=1")), 1)


class HomeGroupsApiTests(GroupLookupMixin, LibraryTestCase):
    def test_unknown_group_id_is_rejected(self) -> None:
        response = self.client.put("/api/settings", {"home_group_ids": [99999]})
        self.assertEqual(response.status, 422)
        self.assertIn("no such group", response.text)

    def test_non_list_and_non_numbers_are_rejected(self) -> None:
        for value in ("Persons", 5, {"id": 1}, ["Persons"], [None]):
            with self.subTest(value=value):
                self.assertEqual(self.client.put("/api/settings", {"home_group_ids": value}).status, 422)

    def test_groups_and_numbers_survive_a_rejected_value(self) -> None:
        before = self.client.json("GET", "/api/settings")["home_group_ids"]
        response = self.client.put("/api/settings", {"items_per_page": 0, "home_group_ids": before})
        self.assertEqual(response.status, 422)
        self.assertEqual(self.client.json("GET", "/api/settings")["home_group_ids"], before)
        self.assertEqual(self.client.json("GET", "/api/settings")["items_per_page"], 10)

    def test_duplicates_and_stray_numbers_are_normalised(self) -> None:
        groups = self.groups_by_name()
        picked = sorted([groups["Style"]["id"], groups["Persons"]["id"]])
        payload = self.save_groups([groups["Style"]["id"], str(picked[0]), groups["Style"]["id"]])
        self.assertEqual(payload["home_group_ids"], picked)
        self.assertEqual(self.client.json("GET", "/api/settings")["home_group_ids"], picked)
        flags = {int(id_): int(flag) for id_, flag in ((row["id"], row["show_on_home"]) for row in self.groups_by_name().values())}
        self.assertEqual({id_ for id_, flag in flags.items() if flag}, set(picked))

    def test_saving_groups_also_returns_the_other_settings(self) -> None:
        payload = self.save_groups([])
        for key in ("thumbnail_max_edge", "items_per_page", "home_group_ids", "version"):
            self.assertIn(key, payload)

    def test_group_rows_expose_the_flag(self) -> None:
        created = self.client.post("/api/groups", {"name": "Mood"}).json()
        self.assertEqual(created["show_on_home"], 0)
        self.save_groups([created["id"]])
        self.assertEqual(self.client.json("GET", f"/api/groups/{created['id']}")["show_on_home"], 1)

    def test_deleting_a_group_removes_it_from_the_selection(self) -> None:
        created = self.client.post("/api/groups", {"name": "Temporary"}).json()
        self.save_groups(self.client.json("GET", "/api/settings")["home_group_ids"] + [created["id"]])
        self.assertEqual(self.client.delete(f"/api/groups/{created['id']}").status, 204)
        self.assertNotIn(created["id"], self.client.json("GET", "/api/settings")["home_group_ids"])


class UpgradeTests(unittest.TestCase):
    """An existing library (pre-0004) must keep its data and gain the defaults."""

    def test_an_old_database_gains_the_flag_and_the_three_groups(self) -> None:
        storage = TempStorage()
        self.addCleanup(storage.cleanup)
        old_migrations = storage.root / "migrations-before"
        old_migrations.mkdir()
        for path in sorted(MIGRATIONS.glob("*.sql")):
            if not path.name.startswith("0004"):
                shutil.copy(path, old_migrations / path.name)

        old = Application(make_config(storage.root, migrations_dir=old_migrations))
        for name in ("Persons", "Archive"):
            old.db.execute("INSERT INTO groups (name, created_at, updated_at) VALUES (?, 'old', 'old')", (name,))
        old.db.close()

        upgraded = Database(make_config(storage.root).database_path, MIGRATIONS)
        self.assertIn("0004_home_groups.sql", upgraded.migrate())
        self.assertEqual(
            {row["name"]: int(row["show_on_home"]) for row in upgraded.query("SELECT name, show_on_home FROM groups")},
            {"Persons": 1, "Archive": 0, "Environment": 1, "Style": 1},
        )
        upgraded.close()

        again = Database(make_config(storage.root).database_path, MIGRATIONS)
        self.assertEqual(again.migrate(), [], "the migration is recorded, so it never runs twice")
        self.assertEqual(len(again.query("SELECT 1 FROM groups WHERE name = 'Persons'")), 1)
        again.close()
