"""Feed boundaries: search fallback, LIKE escaping and paging arguments.

The FTS5 happy path lives in test_items_api.py; here we cover what the
infinite-scroll client hits at the edges — the LIKE fallback, literal
wildcards, non-latin text and out-of-range limit/offset values.
"""

from __future__ import annotations

from urllib.parse import quote

from tests.support import LibraryTestCase, sample_jpeg, sample_png


class SearchBoundaryTests(LibraryTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.item = self.create_item(
            sample_png(),
            title="Космическая станция",
            prompt="a sunrise over the orbital station",
            negative_prompt="blurry",
            description="rooftop shot",
            model_name="model_xl",
            tags=["space"],
        )

    def ids(self, query: str) -> list[int]:
        return [item["id"] for item in self.client.json("GET", f"/api/items?home=all&q={quote(query)}")["items"]]

    def test_like_fallback_still_finds_substrings(self) -> None:
        self.app.db._fts_enabled = False
        for query in ("sunri", "station", "rooftop", "blurry", "model_xl", "space"):
            with self.subTest(query=query):
                self.assertEqual(self.ids(query), [self.item["id"]], query)
        self.assertEqual(self.ids("nothing-matches-here"), [])

    def test_wildcards_in_a_query_are_literal(self) -> None:
        self.app.db._fts_enabled = False
        self.create_item(sample_jpeg(), title="ab")
        self.assertEqual(self.ids("_b"), [], "underscore must not act as a single-char wildcard")
        self.assertEqual(self.ids("ab%"), [], "percent must not act as a multi-char wildcard")
        self.assertEqual(self.ids("model_xl"), [self.item["id"]], "a literal underscore must still match")
        # with FTS back on the same metacharacters must not raise either
        self.app.db._fts_enabled = True
        for query in ("%_", "()", "-", "*", "^", ":"):
            with self.subTest(query=query):
                self.assertEqual(self.client.get(f"/api/items?home=all&q={quote(query)}").status, 200)

    def test_non_latin_text_is_searchable(self) -> None:
        for query in ("космическая", "станция"):
            with self.subTest(query=query):
                self.assertEqual(self.ids(query), [self.item["id"]], query)

    def test_search_never_returns_a_row_twice(self) -> None:
        # the search block ORs several EXISTS clauses; a row matching many of
        # them must still appear exactly once
        payload = self.client.json("GET", "/api/items?q=station&home=all")
        self.assertEqual(payload["total"], 1)
        self.assertEqual(len(payload["items"]), 1)

    def test_search_combines_with_every_other_filter(self) -> None:
        self.create_item(sample_jpeg(), title="station badge", prompt="orbital", tags=["space"])
        self.client.post(f"/api/items/{self.item['id']}/favorite", {"is_favorite": True})

        both = self.client.json("GET", "/api/items?q=station&type=video&home=all")
        self.assertEqual(both["total"], 0)
        images = self.client.json("GET", "/api/items?q=station&type=image&home=all")
        self.assertEqual(images["total"], 2)
        favorites = self.client.json("GET", "/api/items?q=station&favorite=1&home=all")
        self.assertEqual([item["id"] for item in favorites["items"]], [self.item["id"]])
        by_model = self.client.json("GET", "/api/items?q=station&model=model_xl&home=all")
        self.assertEqual([item["id"] for item in by_model["items"]], [self.item["id"]])
        without_prompt = self.client.json("GET", "/api/items?q=station&has_prompt=1&home=all")
        self.assertEqual(without_prompt["total"], 2)
        self.assertEqual(
            by_model["filters"],
            {
                "search": "station",
                "media_type": None,
                "favorite_only": False,
                "group_ids": [],
                "tag_ids": [],
                "model_name": "model_xl",
                "sort": "created_desc",
                "home_only": False,
            },
        )

    def test_blank_search_is_ignored(self) -> None:
        self.assertEqual(self.client.json("GET", "/api/items?q=&home=all")["total"], 1)
        self.assertEqual(self.client.json("GET", "/api/items?q=%20%20&home=all")["total"], 1)


class PagingBoundaryTests(LibraryTestCase):
    def setUp(self) -> None:
        super().setUp()
        for index in range(5):
            self.create_item(sample_png(size=(100 + index, 100)), title=f"card {index}")

    def test_out_of_range_paging_arguments_are_rejected(self) -> None:
        for query in ("limit=0", "limit=501", "limit=many", "offset=-1", "limit=1.5"):
            with self.subTest(query=query):
                self.assertEqual(self.client.get(f"/api/items?home=all&{query}").status, 400)

    def test_offset_past_the_end_is_empty_but_still_reports_total(self) -> None:
        payload = self.client.json("GET", "/api/items?limit=10&offset=400&home=all")
        self.assertEqual(payload["items"], [])
        self.assertEqual(payload["total"], 5)
        self.assertFalse(payload["has_more"])

    def test_page_size_follows_the_saved_setting(self) -> None:
        self.assertEqual(self.client.json("GET", "/api/items?home=all")["limit"], 10)
        self.client.put("/api/settings", {"items_per_page": 2})
        page = self.client.json("GET", "/api/items?home=all")
        self.assertEqual(page["limit"], 2)
        self.assertEqual(len(page["items"]), 2)
        self.assertTrue(page["has_more"])
        # an explicit limit still wins over the stored preference
        self.assertEqual(self.client.json("GET", "/api/items?limit=4&home=all")["limit"], 4)

    def test_timestamps_are_distinct_and_sortable(self) -> None:
        created = self.client.json("GET", "/api/items?sort=created_asc&home=all")["items"]
        stamps = [item["created_at"] for item in created]
        self.assertEqual(stamps, sorted(stamps))
        self.assertEqual(len(set(stamps)), 5, "a bulk import must not collapse rows onto one timestamp")

    def test_updated_sort_follows_edits(self) -> None:
        items = self.client.json("GET", "/api/items?sort=created_desc&home=all")["items"]
        oldest = items[-1]
        self.client.patch(f"/api/items/{oldest['id']}", {"title": "touched"})
        newest_first = self.client.json("GET", "/api/items?sort=updated_desc&home=all")["items"]
        self.assertEqual(newest_first[0]["id"], oldest["id"])
        self.assertEqual(self.client.json("GET", "/api/items?sort=id_desc&home=all")["items"][0]["id"], items[0]["id"])
        self.assertEqual(len({item["id"] for item in newest_first}), 5)


class CacheKeyTests(LibraryTestCase):
    """``?v=`` in media URLs comes from updated_at, so edits must change it."""

    def test_thumb_version_changes_after_an_edit(self) -> None:
        item = self.create_item(sample_png(), title="first")
        first = self.client.json("GET", f"/api/items/{item['id']}")
        renamed = self.client.patch(f"/api/items/{item['id']}", {"title": "second"}).json()
        self.assertTrue(first["thumb_url"].startswith(f"/api/items/{item['id']}/thumb?v="))
        self.assertNotEqual(first["thumb_url"], renamed["thumb_url"])
        self.assertEqual(
            self.client.json("GET", "/api/items?home=all")["items"][0]["thumb_url"],
            renamed["thumb_url"],
        )
