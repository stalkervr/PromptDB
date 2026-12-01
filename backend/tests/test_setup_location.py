"""Where the library lives, and what happens when the window chooses another folder.

The environment says where PromptDB should look; the first-run window may put the
library on another disk. That has to survive a restart without the operator editing
anything, so the move is recorded twice — a pointer file beside the database that was
found first, and a `data_dir` row inside the database itself.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from app import setup
from app.app import Application
from app.config import Config
from app.errors import ValidationError
from tests.support import Client, multipart_body, sample_jpeg, sample_png


class EnvCase(unittest.TestCase):
    """The real environment through Config.from_env(), in a temporary home."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="promptdb-where-")
        self.home = Path(self._tmp.name).resolve()
        self.addCleanup(self._tmp.cleanup)
        self._saved = dict(os.environ)
        self.addCleanup(self._restore_env)
        self.clear()
        os.environ["PROMPTDB_HOME"] = str(self.home)

    def _restore_env(self) -> None:
        os.environ.clear()
        os.environ.update(self._saved)

    def clear(self) -> None:
        for name in [key for key in os.environ if key.startswith("PROMPTDB_")]:
            os.environ.pop(name, None)

    def new_app(self) -> Application:
        application = Application(Config.from_env())
        self.addCleanup(application.db.close)
        return application


def put_file(client: Client, payload: bytes, name: str, mime: str) -> dict:
    response = client.request(
        "POST",
        "/api/uploads",
        headers={"Content-Type": "multipart/form-data; boundary=TestBoundary42"},
        body=multipart_body({}, [("file", name, mime, payload)]),
    )
    assert response.status == 201, response.text
    return response.json()


class FromEnvRootTests(EnvCase):
    def test_a_given_root_replaces_only_the_root(self) -> None:
        elsewhere = self.home / "disk-2"
        os.environ["PROMPTDB_THUMBS_DIR"] = str(self.home / "thumbs-nvme")
        config = Config.from_env(data_dir=elsewhere)

        self.assertEqual(config.data_dir, elsewhere)
        self.assertEqual(config.database_path, elsewhere / "library.db")
        self.assertEqual(config.originals_dir, elsewhere / "originals")
        self.assertEqual(config.thumbnails_dir, self.home / "thumbs-nvme", "a path set by hand keeps its meaning")

    def test_the_environment_still_decides_when_nothing_was_moved(self) -> None:
        os.environ["PROMPTDB_DATA_DIR"] = str(self.home / "library")
        self.assertEqual(setup.startup_config().data_dir, self.home / "library")


class MovedLibraryTests(EnvCase):
    def setUp(self) -> None:
        super().setUp()
        self.instance = self.new_app()
        # nothing in this environment hands over credentials, so the window has to
        # have been answered — exactly the state a first run is in when it chooses a folder
        self.instance.accounts.store("owner", password="chosen once")
        self.target = self.home / "mnt" / "data_2" / "PromptDB"
        self.anchor = self.home / "data"

    def client(self) -> Client:
        return Client(self.instance, credentials=("owner", "chosen once"))

    def test_a_moved_library_is_found_on_the_next_start(self) -> None:
        report = setup.move_library(self.instance, self.target)
        self.assertTrue(report["moved"])
        self.assertTrue((self.target / "library.db").is_file())
        self.assertEqual(self.instance.config.data_dir, self.target)

        again = Application(setup.startup_config())
        self.addCleanup(again.db.close)
        self.assertEqual(again.config.data_dir, self.target)
        self.assertEqual(again.accounts.username(), "owner", "the user travels with the library")
        self.assertEqual(self.anchor.joinpath(setup.LOCATION_FILE).read_text(encoding="utf-8").strip(), str(self.target))

    def test_the_row_inside_the_database_is_enough_without_the_file(self) -> None:
        setup.move_library(self.instance, self.target)
        (self.anchor / setup.LOCATION_FILE).unlink()
        self.assertEqual(setup.startup_config().data_dir, self.target)

    def test_uploads_after_the_move_land_in_the_new_folder(self) -> None:
        setup.move_library(self.instance, self.target)
        client = self.client()
        upload = put_file(client, sample_png(), "photo.png", "image/png")
        client.post("/api/items", {"upload_id": upload["upload_id"], "title": "moved"})

        self.assertEqual(len(list((self.target / "originals").rglob("*.png"))), 1)
        self.assertFalse(list((self.anchor / "originals").rglob("*.png")), "the old folder stays empty")

    def test_a_library_with_materials_is_left_where_it_is(self) -> None:
        client = self.client()
        upload = put_file(client, sample_jpeg(), "photo.jpg", "image/jpeg")
        client.post("/api/items", {"upload_id": upload["upload_id"], "title": "keep me"})

        with self.assertRaises(ValidationError) as caught:
            setup.move_library(self.instance, self.target)
        self.assertIn("empty", str(caught.exception))
        self.assertFalse((self.target / "library.db").exists())
        self.assertEqual(self.instance.config.data_dir, self.anchor)

    def test_a_folder_that_cannot_be_written_is_refused_before_anything_moves(self) -> None:
        blocked = self.home / "locked"
        blocked.mkdir()
        blocked.chmod(0o500)
        self.addCleanup(blocked.chmod, 0o700)

        with self.assertRaises(ValidationError) as caught:
            setup.plan_data_dir(self.instance, str(blocked / "library"))
        self.assertIn("cannot be created", str(caught.exception))
        self.assertFalse((self.anchor / setup.LOCATION_FILE).exists())

    def test_a_relative_folder_is_taken_against_the_library_root(self) -> None:
        self.assertEqual(setup.plan_data_dir(self.instance, "on-the-same-disk"), self.home / "on-the-same-disk")

    def test_moving_nowhere_is_not_a_move(self) -> None:
        report = setup.move_library(self.instance, self.anchor)
        self.assertFalse(report["moved"])
        self.assertFalse((self.anchor / setup.LOCATION_FILE).exists())

    def test_a_pointer_to_a_missing_folder_falls_back_with_a_warning(self) -> None:
        self.anchor.mkdir(parents=True, exist_ok=True)
        (self.anchor / setup.LOCATION_FILE).write_text(str(self.home / "gone"), encoding="utf-8")

        with self.assertLogs("promptdb.setup", level="WARNING") as logs:
            config = setup.startup_config()
        self.assertEqual(config.data_dir, self.anchor)
        self.assertTrue(any("no database there" in line for line in logs.output), logs.output)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
