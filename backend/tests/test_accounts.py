"""Where the instance keeps its credentials (spec §13, §14).

The password used to come from the environment, or be invented on every start, which
made a recreated container change the login. Now the answer to the first-run window
is a row in `users`, and whether a password is asked for at all is the `auth_enabled`
row of `app_config`. These checks pin that order: the table wins, the environment
only seeds it once.
"""

from __future__ import annotations

import unittest

from app.auth import (
    PASSWORD_MAX,
    USERNAME_MAX,
    Authenticator,
    clean_password,
    clean_username,
    hash_password,
    verify_password,
)
from app.errors import ValidationError
from tests.support import Client, LibraryTestCase, TempStorage


class HashingTests(unittest.TestCase):
    def test_a_password_round_trips_through_the_stored_form(self) -> None:
        stored = hash_password("hunter2 hunter2")
        self.assertTrue(stored.startswith("scrypt$"))
        self.assertTrue(verify_password("hunter2 hunter2", stored))
        self.assertFalse(verify_password("hunter3", stored))

    def test_a_broken_hash_is_rejected_rather_than_raising(self) -> None:
        for stored in ("", "nonsense", "scrypt$x$8$1$c2FsdA==$c2FsdA=="):
            self.assertFalse(verify_password("anything", stored), stored)


class CleaningTests(unittest.TestCase):
    def test_a_name_is_stripped_but_otherwise_the_owner_choice(self) -> None:
        self.assertEqual(clean_username("  Мария К.  "), "Мария К.")
        self.assertEqual(clean_username("a"), "a")

    def test_a_name_that_breaks_the_basic_header_is_refused(self) -> None:
        for name in ("", "   ", "admin:x", "a" * (USERNAME_MAX + 1), "line\nbreak"):
            with self.subTest(name=name), self.assertRaises(ValidationError):
                clean_username(name)

    def test_a_password_has_no_rule_beyond_fitting_the_header(self) -> None:
        self.assertEqual(clean_password(""), "")
        self.assertEqual(clean_password("x"), "x")
        self.assertEqual(clean_password("  spaced  "), "  spaced  ")
        self.assertTrue(clean_password("p" * PASSWORD_MAX))
        with self.assertRaises(ValidationError):
            clean_password("p" * (PASSWORD_MAX + 1))


class EmptyInstanceTests(LibraryTestCase):
    """A library nobody has answered yet: no password in the environment, so no user."""

    config_overrides = {"password_hash": "", "password": ""}

    def test_nothing_is_invented_when_the_environment_says_nothing(self) -> None:
        self.assertEqual(self.app.accounts.count(), 0)
        self.assertIsNone(self.app.accounts.username())
        self.assertTrue(self.app.setup_required, "an instance without a user waits for its window")
        # Nothing to authenticate against, so the answer is not "sign in" but "answer
        # the first-run window" — the library behind it does not exist yet.
        for kwargs in ({"auth": ("admin", "anything")}, {"auth": None, "headers": {"Cookie": "promptdb_session=whatever"}}):
            with self.subTest(**{"case": str(kwargs)}):
                response = self.client.get("/api/stats", **kwargs)
                self.assertEqual(response.status, 409, "credentials do not open an unconfigured instance")
                self.assertEqual(response.json()["error"]["code"], "setup_required")

    def test_resetting_a_password_needs_a_user(self) -> None:
        with self.assertRaises(ValidationError):
            self.app.accounts.set_password("nobody here")

    def test_answering_the_window_opens_the_library(self) -> None:
        self.app.accounts.store("owner", password="x")
        self.assertFalse(self.app.refresh_setup_state(), "answering the window ends the wait")
        anonymous = Client(self.app, credentials=None)
        self.assertEqual(anonymous.get("/api/stats", auth=("owner", "x")).status, 200)
        self.assertEqual(anonymous.get("/api/stats", auth=("owner", "y")).status, 401)
        bogus = anonymous.get("/api/stats", auth=None, headers={"Cookie": "promptdb_session=whatever"})
        self.assertEqual(bogus.status, 401, "no user means no cookie is valid either")

    def test_a_missing_user_cannot_log_in_even_with_the_right_name(self) -> None:
        auth = Authenticator(self.app.db, default_enabled=True)
        self.assertFalse(auth.check(("admin", "")))
        self.assertFalse(auth.check(("admin", "whatever")))


class StoredCredentialsTests(LibraryTestCase):
    def test_the_window_stores_one_row_and_the_login_works(self) -> None:
        self.app.accounts.store("owner", password="открытый текст")
        self.assertFalse(self.app.setup_required)
        self.assertEqual(self.app.accounts.username(), "owner")
        self.assertEqual(self.app.accounts.count(), 1)

        anonymous = Client(self.app, credentials=None)
        self.assertEqual(anonymous.get("/api/stats", auth=None).status, 401)
        self.assertEqual(anonymous.get("/api/stats", auth=("owner", "открытый текст")).status, 200)
        self.assertEqual(anonymous.get("/api/stats", auth=("owner", "nope")).status, 401)

    def test_storing_again_replaces_the_user_and_revokes_the_cookies(self) -> None:
        self.app.accounts.store("first", password="one")
        token = self.app.sessions.issue("first")
        self.app.accounts.store("second", password="two")

        self.assertEqual(self.app.accounts.count(), 1, "the library has exactly one user")
        self.assertEqual(self.app.accounts.username(), "second")
        self.assertIsNone(self.app.sessions.username_for(token), "an old cookie must not outlive the user")

    def test_a_password_hash_from_the_environment_seeds_the_user(self) -> None:
        storage = TempStorage(password_hash=hash_password("automation"))
        app = storage.app()
        self.addCleanup(app.db.close)
        self.assertFalse(app.setup_required)
        self.assertEqual(app.accounts.username(), "admin")
        self.assertTrue(verify_password("automation", app.accounts.password_hash()))
        self.assertEqual(Client(app, credentials=("admin", "automation")).json("GET", "/api/stats")["items"], 0)

    def test_a_plain_password_from_the_environment_is_hashed_once(self) -> None:
        storage = TempStorage(password="typed in a start script", password_hash="")
        app = storage.app()
        self.addCleanup(app.db.close)
        self.assertTrue(verify_password("typed in a start script", app.accounts.password_hash()))
        self.assertNotEqual(app.accounts.password_hash(), "typed in a start script")

    def test_an_existing_user_is_never_overwritten_by_the_environment(self) -> None:
        self.app.accounts.store("owner", password="chosen in the browser")
        again = self.storage.app()
        self.addCleanup(again.db.close)
        self.assertEqual(again.accounts.username(), "owner")
        self.assertTrue(verify_password("chosen in the browser", again.accounts.password_hash()))

    def test_resetting_the_password_ends_the_other_sessions(self) -> None:
        self.app.accounts.store("owner", password="old")
        token = self.app.sessions.issue("owner")
        self.app.accounts.set_password("new")
        self.assertIsNone(self.app.sessions.username_for(token))
        self.assertEqual(Client(self.app, credentials=None).get("/api/stats", auth=("owner", "new")).status, 200)


class AuthEnabledTests(LibraryTestCase):
    def test_the_stored_choice_decides_whether_a_password_is_asked(self) -> None:
        self.app.accounts.store("owner", password="secret")
        self.assertTrue(self.app.auth.enabled, "the default comes from the environment")

        for stored, expected in (("0", False), ("false", False), ("off", False), ("1", True), ("true", True)):
            with self.subTest(stored=stored):
                self.app.db.set_config("auth_enabled", stored)
                self.assertEqual(self.app.auth.enabled, expected)
                anonymous = Client(self.app, credentials=None)
                self.assertEqual(anonymous.get("/api/stats", auth=None).status, 200 if not expected else 401)

    def test_the_environment_is_only_the_default(self) -> None:
        storage = TempStorage(auth_enabled=False)
        app = storage.app()
        self.addCleanup(app.db.close)
        self.assertFalse(app.auth.enabled)
        app.db.set_config("auth_enabled", "1")
        self.assertTrue(app.auth.enabled, "a stored preference outranks the variable")

    def test_the_session_reports_the_stored_user_name(self) -> None:
        self.app.accounts.store("owner", password="secret")
        anonymous = Client(self.app, credentials=None).json("GET", "/api/session", auth=None)
        self.assertEqual(anonymous["username"], "owner")
        self.assertIs(anonymous["setup_required"], False)

        token = self.app.sessions.issue("owner")
        with_cookie = Client(self.app, credentials=None).get(
            "/api/session", headers={"Cookie": f"promptdb_session={token}"}
        )
        self.assertTrue(with_cookie.json()["authenticated"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
