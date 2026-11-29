"""HTTP layer: routing, auth, CSRF guard, static files, error envelope."""

from __future__ import annotations

import unittest

from .support import Client, TempStorage


class HttpLayerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.storage = TempStorage()
        self.root = self.storage.root
        (self.root / "web" / "index.html").write_text("<!doctype html><title>PromptDB</title>")
        (self.root / "web" / "app.css").write_text("body{color:red}")
        self.app = self.storage.app()
        self.client = Client(self.app)

    def tearDown(self) -> None:
        self.app.db.close()
        self.storage.cleanup()

    # ------------------------------------------------------------------- auth
    def test_health_is_public(self) -> None:
        response = self.client.get("/api/health", auth=None)
        self.assertEqual(response.status, 200)
        self.assertEqual(response.json()["status"], "ok")

    def test_protected_route_requires_credentials(self) -> None:
        response = self.client.get("/api/stats", auth=None)
        self.assertEqual(response.status, 401)
        self.assertIn("Basic", response.header("WWW-Authenticate") or "")
        self.assertEqual(response.json()["error"]["code"], "unauthorized")

    def test_wrong_password_is_rejected(self) -> None:
        response = self.client.get("/api/stats", auth=("admin", "nope"))
        self.assertEqual(response.status, 401)
        self.assertEqual(response.json()["error"]["code"], "unauthorized")

    def test_malformed_authorization_header(self) -> None:
        response = self.client.get("/api/stats", headers={"Authorization": "Basic !!!"}, auth=None)
        self.assertEqual(response.status, 401)

    def test_auth_can_be_disabled(self) -> None:
        storage = TempStorage(auth_enabled=False)
        app = storage.app()
        try:
            session = Client(app, credentials=None).get("/api/session", auth=None)
            self.assertEqual(session.status, 200)
            self.assertFalse(session.json()["auth_enabled"])
            self.assertIsNone(session.json()["username"])
            self.assertTrue(session.json()["authenticated"])
            self.assertEqual(Client(app, credentials=None).get("/api/stats", auth=None).status, 200)
        finally:
            app.db.close()
            storage.cleanup()

    def test_session_reports_the_login_state(self) -> None:
        anonymous = self.client.json("GET", "/api/session", auth=None)
        self.assertTrue(anonymous["auth_enabled"])
        self.assertFalse(anonymous["authenticated"])
        authed = self.client.json("GET", "/api/session")
        self.assertTrue(authed["authenticated"])
        self.assertEqual(authed["username"], "admin")

    # ------------------------------------------------------------------- csrf
    def test_mutating_request_without_csrf_header_is_rejected(self) -> None:
        response = self.client.put(
            "/api/settings", {"items_per_page": 20}, csrf=False, headers={"Content-Type": "application/json"}
        )
        self.assertEqual(response.status, 403)
        self.assertEqual(response.json()["error"]["code"], "forbidden")

    def test_settings_roundtrip(self) -> None:
        before = self.client.json("GET", "/api/settings")
        self.assertEqual(before["items_per_page"], 10)
        after = self.client.put("/api/settings", {"items_per_page": 25}).json()
        self.assertEqual(after["items_per_page"], 25)
        self.assertEqual(self.app.db.get_setting("items_per_page"), "25")

    def test_settings_validation(self) -> None:
        self.assertEqual(self.client.put("/api/settings", {"items_per_page": 0}).status, 422)
        self.assertEqual(self.client.put("/api/settings", {"items_per_page": "abc"}).status, 422)
        self.assertEqual(self.client.put("/api/settings", {}).status, 400)

    def test_invalid_json_body(self) -> None:
        response = self.client.request(
            "PUT", "/api/settings", headers={"Content-Type": "application/json"}, body=b"{oops"
        )
        self.assertEqual(response.status, 400)

    # --------------------------------------------------------------- routing
    def test_unknown_route(self) -> None:
        response = self.client.get("/api/nope")
        self.assertEqual(response.status, 404)
        self.assertEqual(response.json()["error"]["code"], "not_found")

    def test_method_not_allowed(self) -> None:
        response = self.client.request("POST", "/api/health", auth=None)
        self.assertEqual(response.status, 405)
        self.assertIn("GET", response.header("Allow") or "")
        self.assertEqual(response.json()["error"]["code"], "method_not_allowed")

    def test_settings_defaults_come_from_config(self) -> None:
        self.assertIsNone(self.app.db.get_setting("items_per_page"))
        self.assertEqual(self.client.json("GET", "/api/settings")["items_per_page"], 10)

    # ---------------------------------------------------------------- static
    def test_static_index_and_etag(self) -> None:
        response = self.client.get("/", auth=None)
        self.assertEqual(response.status, 200)
        self.assertIn("text/html", response.header("Content-Type"))
        etag = response.header("ETag")
        self.assertTrue(etag)
        again = self.client.get("/", headers={"If-None-Match": etag}, auth=None)
        self.assertEqual(again.status, 304)

    def test_static_path_traversal_is_blocked(self) -> None:
        for path in ("/../backend/app/config.py", "/%2e%2e/%2e%2e/etc/passwd", "/..%2fconfig.py"):
            response = self.client.get(path, auth=None)
            self.assertIn(response.status, (403, 404), path)

    def test_missing_static_file(self) -> None:
        self.assertEqual(self.client.get("/does-not-exist.css", auth=None).status, 404)

    def test_security_headers_present(self) -> None:
        response = self.client.get("/api/health", auth=None)
        self.assertEqual(response.header("X-Content-Type-Options"), "nosniff")
        self.assertIn("default-src 'self'", response.header("Content-Security-Policy") or "")
        self.assertEqual(response.header("X-Frame-Options"), "SAMEORIGIN")

    def test_options_preflight(self) -> None:
        response = self.client.request("OPTIONS", "/api/items", auth=None)
        self.assertEqual(response.status, 204)
        self.assertIn("POST", response.header("Allow") or "")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
