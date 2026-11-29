"""Login endpoint and the session cookie that authorizes media subresources."""

from __future__ import annotations

import unittest

from app.auth import SESSION_COOKIE
from tests.support import TempStorage, Client


def cookie_of(response) -> str | None:
    raw = response.header("set-cookie")
    if not raw:
        return None
    return raw.split(";", 1)[0]


class SessionCookieTests(unittest.TestCase):
    def setUp(self) -> None:
        self.storage = TempStorage()
        self.addCleanup(self.storage.cleanup)
        self.app = self.storage.app()
        self.client = Client(self.app)

    # ------------------------------------------------------------------- login
    def test_login_issues_a_hardened_session_cookie(self) -> None:
        response = self.client.post("/api/login", {"username": "admin", "password": "s3cret"})
        self.assertEqual(response.status, 200)
        self.assertEqual(response.json()["authenticated"], True)
        raw = response.header("set-cookie") or ""
        self.assertIn(f"{SESSION_COOKIE}=", raw)
        for attribute in ("HttpOnly", "SameSite=Strict", "Path=/", "Max-Age="):
            self.assertIn(attribute, raw)

    def test_login_rejects_wrong_password(self) -> None:
        response = self.client.post("/api/login", {"username": "admin", "password": "wrong"})
        self.assertEqual(response.status, 401)
        self.assertIsNone(response.header("set-cookie"))

    def test_login_requires_the_csrf_header(self) -> None:
        response = self.client.post("/api/login", {"username": "admin", "password": "s3cret"}, csrf=False)
        self.assertEqual(response.status, 403)

    def test_login_needs_both_fields(self) -> None:
        response = self.client.post("/api/login", {"username": "admin"})
        self.assertEqual(response.status, 422)

    # -------------------------------------------------------------- validation
    def test_cookie_authorizes_api_without_basic_credentials(self) -> None:
        token = cookie_of(self.client.post("/api/login", {"username": "admin", "password": "s3cret"}))
        self.assertTrue(token)
        anonymous = Client(self.app, credentials=None)
        listing = anonymous.get("/api/items", headers={"Cookie": token})
        self.assertEqual(listing.status, 200)
        session = anonymous.get("/api/session", headers={"Cookie": token})
        self.assertEqual(session.json()["authenticated"], True)

    def test_cookie_passes_the_auth_gate_on_media_paths(self) -> None:
        token = cookie_of(self.client.post("/api/login", {"username": "admin", "password": "s3cret"}))
        anonymous = Client(self.app, credentials=None)
        self.assertEqual(anonymous.get("/api/items/1/file").status, 401)
        # 404 instead of 401 proves the cookie satisfied authentication.
        self.assertEqual(anonymous.get("/api/items/1/file", headers={"Cookie": token}).status, 404)

    def test_unknown_cookie_is_rejected(self) -> None:
        anonymous = Client(self.app, credentials=None)
        response = anonymous.get("/api/items", headers={"Cookie": f"{SESSION_COOKIE}=not-a-real-token"})
        self.assertEqual(response.status, 401)

    def test_basic_credentials_still_work(self) -> None:
        response = self.client.get("/api/items")
        self.assertEqual(response.status, 200)

    # ------------------------------------------------------------------ revoke
    def test_logout_revokes_the_cookie(self) -> None:
        token = cookie_of(self.client.post("/api/login", {"username": "admin", "password": "s3cret"}))
        anonymous = Client(self.app, credentials=None)
        logged_out = anonymous.post("/api/logout", {}, headers={"Cookie": token})
        self.assertEqual(logged_out.status, 200)
        self.assertEqual(anonymous.get("/api/items", headers={"Cookie": token}).status, 401)

    def test_expired_sessions_are_dropped(self) -> None:
        token = self.app.sessions.issue("admin", max_age=-10)
        self.assertIsNone(self.app.sessions.username_for(token))
        self.assertEqual(self.app.db.query_one("SELECT COUNT(*) FROM auth_sessions")[0], 0)

    def test_tokens_are_stored_hashed(self) -> None:
        token = self.app.sessions.issue("admin")
        rows = [str(row["token_hash"]) for row in self.app.db.query("SELECT token_hash FROM auth_sessions")]
        self.assertNotIn(token, rows)
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(rows[0]), 64)

    def test_revoking_one_session_keeps_others(self) -> None:
        first = self.app.sessions.issue("admin")
        second = self.app.sessions.issue("admin")
        self.app.sessions.revoke(first)
        self.assertIsNone(self.app.sessions.username_for(first))
        self.assertEqual(self.app.sessions.username_for(second), "admin")

    def test_disabled_auth_reports_authenticated_without_cookies(self) -> None:
        storage = TempStorage(auth_enabled=False)
        self.addCleanup(storage.cleanup)
        app = storage.app()
        response = Client(app, credentials=None).get("/api/session")
        self.assertEqual(response.json()["authenticated"], True)
        self.assertEqual(Client(app, credentials=None).get("/api/items").status, 200)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
