"""Upload boundaries at the HTTP layer: ceilings, malformed bodies, cleanup.

The media layer tests check the validators directly; these go through the real
handler, so they also prove the error becomes a JSON response with the right
status code and that a rejected upload leaves no garbage on disk.
"""

from __future__ import annotations

from tests.support import LibraryTestCase, multipart_body, sample_png

BOUNDARY = "TestBoundary42"


def multipart(content_type: str, body: bytes, *, length: int | None = None):
    headers = {"Content-Type": content_type}
    if length is not None:
        headers["Content-Length"] = str(length)
    return headers, body


class UploadLimitTests(LibraryTestCase):
    config_overrides = {"max_upload_bytes": 4096}

    def post_multipart(self, body: bytes, *, content_type: str | None = None, length: int | None = None):
        headers, payload = multipart(content_type or f"multipart/form-data; boundary={BOUNDARY}", body, length=length)
        return self.client.request("POST", "/api/uploads", headers=headers, body=payload)

    def test_multipart_over_the_ceiling_is_rejected(self) -> None:
        response = self.post_multipart(
            multipart_body({}, [("file", "huge.png", "image/png", sample_png() + b"0" * 8192)], BOUNDARY)
        )
        self.assertEqual(response.status, 413)
        self.assertEqual(response.json()["error"]["code"], "payload_too_large")
        self.assertEqual(list(self.app.config.uploads_dir.glob("*")), [], "a rejected upload must not stay behind")

    def test_raw_body_over_the_ceiling_is_rejected(self) -> None:
        response = self.client.request(
            "POST",
            "/api/uploads",
            headers={"Content-Type": "image/png"},
            body=sample_png() + b"0" * 8192,
        )
        self.assertEqual(response.status, 413)
        self.assertEqual(list(self.app.config.uploads_dir.glob("*")), [])

    def test_json_body_over_the_internal_ceiling_is_rejected(self) -> None:
        item = self.create_item(sample_png(size=(80, 60)))
        response = self.client.put(f"/api/items/{item['id']}", {"extra_parameters": {"blob": "x" * 700_000}})
        self.assertEqual(response.status, 413)

    def test_multipart_without_a_boundary_is_rejected(self) -> None:
        response = self.post_multipart(b"not really multipart", content_type="multipart/form-data")
        self.assertEqual(response.status, 400)
        self.assertIn("boundary", response.json()["error"]["message"])

    def test_multipart_without_a_file_part_is_rejected(self) -> None:
        response = self.post_multipart(multipart_body({"title": "no file here"}, [], BOUNDARY))
        self.assertEqual(response.status, 400)
        self.assertIn("file", response.json()["error"]["message"])

    def test_only_one_file_per_request(self) -> None:
        payload = sample_png(size=(60, 60))
        response = self.post_multipart(
            multipart_body({}, [("file", "a.png", "image/png", payload), ("file", "b.png", "image/png", payload)], BOUNDARY)
        )
        self.assertEqual(response.status, 400)

    def test_truncated_body_is_reported_instead_of_hanging(self) -> None:
        body = multipart_body({}, [("file", "cut.png", "image/png", sample_png(size=(60, 60)))], BOUNDARY)
        cut = body[: max(32, len(body) // 2)]
        response = self.post_multipart(cut, length=len(cut))
        self.assertEqual(response.status, 400)
        self.assertIn("truncated", response.json()["error"]["message"])
        self.assertEqual(list(self.app.config.uploads_dir.glob("*")), [])

    def test_the_file_itself_may_be_smaller_than_the_declared_length(self) -> None:
        body = multipart_body({}, [("file", "small.png", "image/png", sample_png(size=(60, 60)))], BOUNDARY)
        response = self.post_multipart(body, length=len(body) + 2048)
        self.assertEqual(response.status, 201)
        self.client.delete(f"/api/uploads/{response.json()['upload_id']}")


class SettingsCeilingTests(LibraryTestCase):
    def test_upload_ceiling_is_reported_to_the_client(self) -> None:
        settings = self.client.json("GET", "/api/settings")
        self.assertEqual(settings["max_upload_mb"], 5)
        self.assertEqual(self.client.json("GET", "/api/health")["status"], "ok")

    def test_cancelling_an_unknown_upload_is_idempotent(self) -> None:
        response = self.client.delete("/api/uploads/" + ("0" * 32))
        self.assertEqual(response.status, 204)

    def test_upload_that_is_never_used_can_be_cancelled(self) -> None:
        upload = self.upload(sample_png(size=(60, 60)))
        self.assertEqual(self.client.delete(f"/api/uploads/{upload['upload_id']}").status, 204)
        self.assertEqual(self.client.get(f"/api/uploads/{upload['upload_id']}").status, 404)
        self.assertEqual(list(self.app.config.uploads_dir.glob("*")), [])
