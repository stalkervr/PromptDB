"""Materials that belong to no group must stay reachable.

The home page is curated by group and the Groups page lists groups, so a material
without a group would otherwise be invisible: the feed grows a "no group" listing
(`?no_group=1`) and the stats report how many there are.
"""

from __future__ import annotations

from tests.support import LibraryTestCase, sample_jpeg, sample_png


class UngroupedFeedTests(LibraryTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.filedd = self.create_item(sample_png(), title="in a shown group", groups=["Persons"])
        self.loose = self.create_item(sample_png(), title="never grouped")
        self.other = self.create_item(sample_jpeg(), title="also never grouped", is_favorite=True)

    def ids(self, query: str) -> list[int]:
        return sorted(item["id"] for item in self.client.json("GET", f"/api/items?{query}")["items"])

    def ungrouped_ids(self) -> list[int]:
        return self.ids("no_group=1")

    def test_the_listing_holds_only_materials_without_a_group(self) -> None:
        self.assertEqual(self.ungrouped_ids(), sorted([self.loose["id"], self.other["id"]]))
        self.assertEqual(self.client.json("GET", "/api/items?no_group=1")["total"], 2)

    def test_the_listing_is_not_limited_by_the_home_groups(self) -> None:
        # Nothing is ticked for the home page, yet the ungrouped pile must stay open.
        self.client.put("/api/settings", {"home_group_ids": []})
        self.assertEqual(self.ids(""), [])
        self.assertEqual(self.ungrouped_ids(), sorted([self.loose["id"], self.other["id"]]))

    def test_other_filters_narrow_the_listing(self) -> None:
        self.assertEqual(self.ids("no_group=1&type=image"), sorted([self.loose["id"], self.other["id"]]))
        self.assertEqual(self.ids("no_group=1&type=video"), [])
        self.assertEqual(self.ids("no_group=1&favorite=1"), [self.other["id"]])
        self.assertEqual(self.ids("no_group=1&q=never"), sorted([self.loose["id"], self.other["id"]]))
        self.assertEqual(self.ids("no_group=1&q=shown"), [])

    def test_filing_a_material_takes_it_out_of_the_listing(self) -> None:
        group = self.client.json("GET", "/api/groups?limit=500&q=Persons")["groups"][0]
        self.client.post(f"/api/items/{self.loose['id']}/groups", {"group_ids": [group["id"]]})
        self.assertEqual(self.ungrouped_ids(), [self.other["id"]])
        self.assertEqual(self.client.json("GET", "/api/stats")["ungrouped"], 1)

    def test_ungrouped_materials_stay_out_of_the_home_feed(self) -> None:
        self.assertEqual(self.ids(""), [self.filedd["id"]])

    def test_stats_count_the_unfiled_materials(self) -> None:
        self.assertEqual(self.client.json("GET", "/api/stats")["ungrouped"], 2)
        self.assertEqual(self.client.json("GET", "/api/stats")["items"], 3)

    def test_off_values_leave_the_feed_alone(self) -> None:
        for query in ("no_group=0", "no_group=", "no_group=off"):
            with self.subTest(query=query):
                self.assertEqual(self.ids(query), sorted([self.filedd["id"]]))

    def test_a_group_page_still_lists_only_its_members(self) -> None:
        group = self.client.json("GET", "/api/groups?limit=500&q=Persons")["groups"][0]
        members = self.client.json("GET", f"/api/groups/{group['id']}/items")
        self.assertEqual([item["id"] for item in members["items"]], [self.filedd["id"]])
