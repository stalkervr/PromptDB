"""The viewer's edit / delete / group / tag actions (spec §4.2) against real SQL.

These are exactly the requests web/js/viewer.js and web/js/upload.js issue, so a
green run here means the buttons in the modal are wired to working endpoints.
"""

from __future__ import annotations

from tests.support import LibraryTestCase, sample_png


class ViewerActionTests(LibraryTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.item = self.create_item(
            sample_png(),
            title="Dune sunrise",
            prompt="a dune at sunrise",
            negative_prompt="blurry",
            model_name="flux-dev",
            seed="42",
            sampler="euler_a",
            steps=30,
            cfg_scale=4.5,
        )

    # ------------------------------------------------------------------ editing
    def test_edit_form_saves_every_field(self) -> None:
        payload = {
            "title": "Dune sunrise v2",
            "prompt": "a dune at golden hour",
            "negative_prompt": "blurry, noisy",
            "description": "first of the series",
            "model_name": "flux-dev-lora",
            "seed": "4242",
            "sampler": "dpmpp_2m",
            "steps": "24",
            "cfg_scale": "3.5",
            "extra_parameters": '{"lora": "add-detail:0.6"}',
        }
        response = self.client.patch(f"/api/items/{self.item['id']}", payload)
        self.assertEqual(response.status, 200)
        detail = response.json()
        for key in ("title", "prompt", "negative_prompt", "description", "model_name", "seed", "sampler"):
            self.assertEqual(detail[key], payload[key], key)
        self.assertEqual(detail["steps"], 24)
        self.assertEqual(detail["cfg_scale"], 3.5)
        self.assertEqual(detail["extra_parameters"], {"lora": "add-detail:0.6"})

    def test_clearing_a_field_in_the_form_empties_it(self) -> None:
        empty = {
            "title": "",
            "prompt": "",
            "negative_prompt": "",
            "description": "",
            "model_name": "",
            "seed": "",
            "sampler": "",
            "steps": "",
            "cfg_scale": "",
            "extra_parameters": "",
        }
        response = self.client.patch(f"/api/items/{self.item['id']}", empty)
        self.assertEqual(response.status, 200)
        detail = response.json()
        for key in ("prompt", "negative_prompt", "model_name", "seed", "sampler", "extra_parameters"):
            self.assertFalse(detail[key], key)
        self.assertIsNone(detail["steps"])
        self.assertIsNone(detail["cfg_scale"])

    def test_invalid_numbers_are_reported_to_the_user(self) -> None:
        response = self.client.patch(f"/api/items/{self.item['id']}", {"steps": "a lot"})
        self.assertEqual(response.status, 422)
        self.assertIn("steps", response.json()["error"]["message"])

    # -------------------------------------------------------------- relations
    def test_tag_input_creates_unknown_tags(self) -> None:
        response = self.client.post(f"/api/items/{self.item['id']}/tags", {"tag_ids": ["Cinematic"]})
        self.assertEqual(response.status, 200)
        tags = response.json()["tags"]
        self.assertEqual([tag["name"] for tag in tags], ["Cinematic"])
        created = self.client.json("GET", "/api/tags?limit=50")
        self.assertIn("Cinematic", [tag["name"] for tag in created["tags"]])

    def test_tag_and_group_chips_can_be_removed(self) -> None:
        with_tag = self.client.post(f"/api/items/{self.item['id']}/tags", {"tag_ids": ["Nope"]}).json()
        tag_id = with_tag["tags"][0]["id"]
        after_tag = self.client.delete(f"/api/items/{self.item['id']}/tags/{tag_id}").json()
        self.assertEqual(after_tag["tags"], [])

        group = self.client.post("/api/groups", {"name": "Archive"}).json()
        with_group = self.client.post(f"/api/items/{self.item['id']}/groups", {"group_ids": [group["id"]]}).json()
        self.assertEqual([row["name"] for row in with_group["groups"]], ["Archive"])
        after_group = self.client.delete(f"/api/items/{self.item['id']}/groups/{group['id']}").json()
        self.assertEqual(after_group["groups"], [])

    def test_group_picker_can_create_a_group_by_name(self) -> None:
        detail = self.client.post(f"/api/items/{self.item['id']}/groups", {"group_ids": ["Cyberpunk"]}).json()
        self.assertEqual([row["name"] for row in detail["groups"]], ["Cyberpunk"])
        # picking the same group again must not duplicate it
        again = self.client.post(f"/api/items/{self.item['id']}/groups", {"group_ids": ["Cyberpunk"]}).json()
        self.assertEqual(len(again["groups"]), 1)

    # ----------------------------------------------------------------- delete
    def test_delete_removes_the_row_and_the_files(self) -> None:
        media_id = self.item["id"]
        self.assertEqual(self.client.delete(f"/api/items/{media_id}").status, 204)
        self.assertEqual(self.client.get(f"/api/items/{media_id}").status, 404)
        feed = self.client.json("GET", "/api/items")
        self.assertEqual(feed["total"], 0)
        self.assertEqual(self.client.get(f"/api/items/{media_id}/thumb").status, 404)

    def test_upload_form_reuses_the_metadata_hints_it_was_shown(self) -> None:
        png = sample_png(
            text={
                "parameters": (
                    "desert city, cinematic lighting\n"
                    "Negative prompt: blur\n"
                    "Steps: 20, Sampler: Euler a, CFG scale: 7, Seed: 7, Model: flux-dev"
                )
            }
        )
        upload = self.upload(png)
        hints = upload["metadata_hints"]
        self.assertEqual(hints["prompt"], "desert city, cinematic lighting")
        created = self.client.post(
            "/api/items",
            {"upload_id": upload["upload_id"], "title": "Desert city", "use_metadata_hints": True, "tags": ["City"]},
        )
        self.assertEqual(created.status, 201)
        detail = created.json()
        self.assertEqual(detail["prompt"], "desert city, cinematic lighting")
        self.assertEqual(detail["negative_prompt"], "blur")
        self.assertEqual(detail["seed"], "7")
        self.assertEqual(detail["steps"], 20)
        self.assertEqual(detail["sampler"], "Euler a")
        self.assertEqual(detail["model_name"], "flux-dev")
        self.assertEqual([tag["name"] for tag in detail["tags"]], ["City"])

    def test_abandoned_upload_is_cancellable(self) -> None:
        upload = self.upload(sample_png())
        self.assertEqual(self.client.delete(f"/api/uploads/{upload['upload_id']}").status, 204)
        response = self.client.post("/api/items", {"upload_id": upload["upload_id"], "title": "Gone"})
        self.assertEqual(response.status, 422)
