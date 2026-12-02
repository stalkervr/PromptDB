"""The first-run window: what is reachable before it is answered, and what it stores.

An instance nobody has configured used to invent a password on every start. Now it
serves one window and nothing else: every API route but its own answers 409 until the
form is accepted, and the answers end up in the database, ready for the next start.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from app import setup
from app.app import Application
from app.config import Config
from tests.support import Client

PASSWORD = "первый пароль"


class WindowCase(unittest.TestCase):
    """A fresh instance whose window has not been answered yet.

    A subclass adds the environment of one deployment (``ENV``), which is how a fixed
    container and a free host are compared without repeating the storage boilerplate.
    """

    ENV: dict[str, str] = {}

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="promptdb-window-")
        self.home = Path(self._tmp.name).resolve()
        self.addCleanup(self._tmp.cleanup)
        self._saved = dict(os.environ)
        self.addCleanup(self._restore_env)
        for name in [key for key in os.environ if key.startswith("PROMPTDB_")]:
            os.environ.pop(name, None)
        os.environ["PROMPTDB_HOME"] = str(self.home)
        os.environ.update(self.ENV)
        self.app = Application(Config.from_env())
        self.addCleanup(self.app.db.close)
        self.anonymous = Client(self.app, credentials=None)

    def _restore_env(self) -> None:
        os.environ.clear()
        os.environ.update(self._saved)

    def answers(self, **overrides) -> dict:
        body = {
            "username": "owner",
            "password": PASSWORD,
            "password_confirm": PASSWORD,
            "auth_enabled": True,
            "backup_auto_enabled": True,
            "backup_time": "03:15",
            "backup_keep": 3,
        }
        body.update(overrides)
        return body

    def post(self, body: dict):
        return self.anonymous.post("/api/setup", body)


class UnconfiguredTests(WindowCase):
    # ------------------------------------------------------------------ closed
    def test_every_route_but_the_window_is_closed(self) -> None:
        for path in ("/api/items", "/api/stats", "/api/groups", "/api/settings", "/api/backups", "/media/originals/x.png"):
            with self.subTest(path=path):
                response = self.anonymous.get(path, auth=("admin", "anything"))
                self.assertEqual(response.status, 409, path)
                self.assertEqual(response.json()["error"]["code"], "setup_required")

    def test_the_shell_and_the_health_probe_stay_available(self) -> None:
        self.assertEqual(self.anonymous.get("/", auth=None).status, 200)
        self.assertEqual(self.anonymous.get("/js/main.js", auth=None).status, 200)
        health = self.anonymous.json("GET", "/api/health", auth=None)
        self.assertEqual(health["status"], "ok")

    def test_the_session_says_the_window_is_owed(self) -> None:
        session = self.anonymous.json("GET", "/api/session", auth=None)
        self.assertIs(session["setup_required"], True)
        self.assertFalse(session["authenticated"])

    def test_the_window_reports_its_own_defaults(self) -> None:
        suggestions = self.anonymous.json("GET", "/api/setup", auth=None)
        self.assertTrue(suggestions["setup_required"])
        offered = suggestions["suggestions"]
        self.assertEqual(offered["username"], "admin")
        self.assertEqual(Path(offered["data_dir"]), self.app.config.data_dir)
        self.assertEqual(Path(offered["backup_dir"]), self.app.config.backup_dir)
        self.assertEqual(offered["port"], self.app.config.port)
        self.assertEqual(offered["backup_time"], "00:00")
        self.assertTrue(offered["backup_auto_enabled"])
        self.assertEqual(offered["limits"]["library"]["items_per_page"], [1, 500])
        # On a host the two folders are the operator's to choose, so the window asks for them.
        self.assertIs(offered["fixed_folders"], False)
        # A path typed into the window has to be creatable by the process itself, so the
        # folders that really can be written are reported next to the two defaults.
        self.assertIn(str(self.app.config.data_dir), offered["writable_roots"])

    def test_the_window_is_not_open_to_writes_without_the_csrf_header(self) -> None:
        response = self.anonymous.request("POST", "/api/setup", body=b"{}", csrf=False, headers={"Content-Type": "application/json"})
        self.assertEqual(response.status, 403)

    # ---------------------------------------------------------------- answered
    def test_answering_once_opens_the_library(self) -> None:
        response = self.post(self.answers())
        self.assertEqual(response.status, 200, response.text)
        result = response.json()
        self.assertTrue(result["configured"])
        self.assertEqual(result["username"], "owner")
        self.assertFalse(result["moved"]["moved"])
        self.assertFalse(result["listen"]["restart_required"])

        signed_in = Client(self.app, credentials=("owner", PASSWORD))
        self.assertEqual(signed_in.get("/api/stats").status, 200)
        self.assertEqual(self.anonymous.get("/api/stats", auth=None).status, 401)
        self.assertEqual(self.app.accounts.username(), "owner")
        self.assertEqual(self.app.db.get_config("auth_enabled"), "1")
        self.assertTrue(self.app.db.get_config("setup_completed_at"))

    def test_the_other_answers_are_stored_not_just_echoed(self) -> None:
        self.post(self.answers(items_per_page=24, thumbnail_max_edge=256, backup_dir=str(self.home / "copies")))
        settings = Client(self.app, credentials=("owner", PASSWORD)).json("GET", "/api/settings")
        self.assertEqual(settings["items_per_page"], 24)
        self.assertEqual(settings["thumbnail_max_edge"], 256)

        copies = Client(self.app, credentials=("owner", PASSWORD)).json("GET", "/api/backups")
        self.assertEqual(Path(copies["dir"]), self.home / "copies")
        self.assertEqual(copies["keep"], 3)
        self.assertEqual(copies["auto_time"], "03:15")
        self.assertTrue(copies["auto_enabled"])

    def test_a_password_free_instance_never_asks_again(self) -> None:
        response = self.post(self.answers(auth_enabled=False, password="", password_confirm=""))
        self.assertEqual(response.status, 200, response.text)
        self.assertFalse(response.json()["auth_enabled"])
        self.assertEqual(self.anonymous.json("GET", "/api/stats", auth=None)["items"], 0)

    def test_an_empty_password_is_a_choice_not_a_mistake(self) -> None:
        response = self.post(self.answers(password="", password_confirm=""))
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(Client(self.app, credentials=("owner", "")).get("/api/stats").status, 200)

    def test_a_bad_answer_stores_nothing(self) -> None:
        for broken in (
            {"password": None},
            {"password_confirm": "something else"},
            {"username": "two words: and a colon"},
            {"port": 99999},
            {"items_per_page": 0},
            {"backup_time": "25:00"},
            {"backup_keep": 999},
        ):
            with self.subTest(**broken):
                response = self.post(self.answers(**broken))
                self.assertEqual(response.status, 422, response.text)
                self.assertTrue(self.app.setup_required)
                self.assertEqual(self.app.accounts.count(), 0, "a rejected form leaves the instance unconfigured")

    def test_the_window_closes_itself(self) -> None:
        self.post(self.answers())
        again = self.post(self.answers(password="another"))
        self.assertEqual(again.status, 409)
        self.assertIn("already configured", again.json()["error"]["message"])
        self.assertEqual(Client(self.app, credentials=("owner", PASSWORD)).get("/api/stats").status, 200, "the first answer still stands")

    def test_another_port_is_reported_as_needing_a_restart(self) -> None:
        result = self.post(self.answers(port=self.app.config.port + 1)).json()
        self.assertTrue(result["listen"]["restart_required"])
        self.assertEqual(self.app.db.get_config("port"), str(self.app.config.port + 1))

    def test_a_folder_on_another_disk_moves_the_library(self) -> None:
        target = self.home / "big-disk"
        result = self.post(self.answers(data_dir=str(target))).json()
        self.assertTrue(result["moved"]["moved"])
        self.assertEqual(Path(result["data_dir"]), target)
        self.assertEqual(self.app.config.data_dir, target)

        again = Application(setup.startup_config())
        self.addCleanup(again.db.close)
        self.assertEqual(again.config.data_dir, target)
        self.assertFalse(again.setup_required)
        self.assertEqual(again.accounts.username(), "owner")

    def test_a_folder_this_process_may_not_create_is_explained(self) -> None:
        # A folder the browser invented but the process cannot create used to answer a bare
        # "[Errno 13] Permission denied: /mnt/data_2". The message keeps that reason and adds
        # the folders which do work here.
        if os.geteuid() == 0:
            self.skipTest("root is never refused a folder")
        locked = self.home / "locked"
        locked.mkdir(mode=0o500)
        self.addCleanup(locked.chmod, 0o700)

        response = self.post(self.answers(backup_dir=str(locked / "copies")))
        self.assertEqual(response.status, 422, response.text)
        message = response.json()["error"]["message"]
        self.assertIn("Permission denied", message)
        self.assertIn("may not create folders there", message)
        self.assertIn(str(self.app.config.data_dir), message)
        self.assertTrue(self.app.setup_required)


class FixedFoldersTests(WindowCase):
    """The Docker case: the stack owns both folders, so the window cannot move them.

    ``PROMPTDB_FIXED_FOLDERS`` is what the image sets for its own mounts. A path typed into
    the browser would be a path in an image layer — writable for a moment, gone on the next
    recreate — so the folders are reported instead of asked for, and an answer that tries to
    move one is refused with the place where it really is set.
    """

    ENV = {"PROMPTDB_FIXED_FOLDERS": "1"}

    def test_the_window_shows_the_folders_instead_of_asking(self) -> None:
        offered = self.anonymous.json("GET", "/api/setup", auth=None)["suggestions"]
        self.assertIs(offered["fixed_folders"], True)
        # Still reported: an operator choosing a host folder has to know which name the
        # container answers to.
        self.assertEqual(Path(offered["data_dir"]), self.app.config.data_dir)
        self.assertEqual(Path(offered["backup_dir"]), self.app.config.backup_dir)

    def test_the_rest_of_the_window_is_still_answered(self) -> None:
        response = self.post(self.answers(backup_keep=5, backup_time="01:30", items_per_page=18))
        self.assertEqual(response.status, 200, response.text)
        self.assertFalse(response.json()["moved"]["moved"])

        signed_in = Client(self.app, credentials=("owner", PASSWORD))
        copies = signed_in.json("GET", "/api/backups")
        self.assertEqual(copies["keep"], 5)
        self.assertEqual(copies["auto_time"], "01:30")
        self.assertEqual(Path(copies["dir"]), self.app.config.backup_dir)
        self.assertEqual(signed_in.json("GET", "/api/settings")["items_per_page"], 18)

    def test_a_folder_the_deployment_owns_is_refused_with_the_place_that_sets_it(self) -> None:
        for answer in ({"backup_dir": str(self.home / "copies")}, {"data_dir": str(self.home / "disk")}):
            with self.subTest(**answer):
                response = self.post(self.answers(**answer))
                self.assertEqual(response.status, 422, response.text)
                message = response.json()["error"]["message"]
                self.assertIn("docker-compose.yml", message, "the fix has to be findable in the message")
                self.assertIn("x-folders:", message, "the message has to name the block that sets the folders")
                self.assertTrue(self.app.setup_required)
                self.assertEqual(self.app.accounts.count(), 0, "a refused folder leaves the instance unconfigured")

    def test_the_folders_as_they_already_are_are_not_a_change(self) -> None:
        # An API client that sends the whole form back, folders included, must not be told
        # it moved something it did not move.
        response = self.post(
            self.answers(data_dir=str(self.app.config.data_dir), backup_dir=str(self.app.config.backup_dir))
        )
        self.assertEqual(response.status, 200, response.text)
        self.assertFalse(response.json()["moved"]["moved"])
        self.assertEqual(Path(response.json()["data_dir"]), self.app.config.data_dir)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
