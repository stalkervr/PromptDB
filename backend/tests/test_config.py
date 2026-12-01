"""Environment driven configuration (spec §14): defaults, ranges, path roots.

`Config.from_env()` decides where the whole library lives and whether the server
asks for credentials, so a silently misread variable is a data-loss risk.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from app import paths
from app.config import Config


class EnvCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="promptdb-config-")
        self.home = Path(self._tmp.name).resolve()
        self.addCleanup(self._tmp.cleanup)
        self._saved = dict(os.environ)
        self.addCleanup(self._restore)
        self.clear()

    def _restore(self) -> None:
        os.environ.clear()
        os.environ.update(self._saved)

    def clear(self) -> None:
        for name in [key for key in os.environ if key.startswith("PROMPTDB_")] + ["AUTH_ENABLED"]:
            os.environ.pop(name, None)

    def env(self, **values: str | None) -> Config:
        self.clear()
        os.environ["PROMPTDB_HOME"] = str(self.home)
        for name, value in values.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        return Config.from_env()


class DefaultsTests(EnvCase):
    def test_the_defaults_are_the_documented_ones(self) -> None:
        config = self.env()
        self.assertEqual((config.host, config.port), ("0.0.0.0", 8765))
        self.assertEqual(config.max_upload_mb, 100)
        self.assertEqual(config.items_per_page, 60)
        self.assertEqual(config.thumbnail_max_edge, 480)
        self.assertEqual(config.public_base_url, "")
        self.assertEqual(config.log_level, "info")
        self.assertTrue(config.version)

    def test_auth_is_on_and_starts_without_a_password(self) -> None:
        config = self.env()
        self.assertTrue(config.auth_enabled)
        self.assertEqual(config.username, "admin")
        self.assertEqual(config.password_hash, "")
        self.assertEqual(config.auth_realm, "PromptDB")
        self.assertFalse(config.cookie_secure)

    def test_every_storage_path_lives_under_the_data_directory(self) -> None:
        config = self.env()
        self.assertEqual(config.data_dir, self.home / "data")
        self.assertEqual(config.database_path, self.home / "data" / "library.db")
        for path in (config.originals_dir, config.thumbnails_dir, config.previews_dir, config.uploads_dir):
            self.assertEqual(path.parent, config.data_dir)

    def test_starting_creates_the_directory_tree(self) -> None:
        config = self.env()
        for path in (config.data_dir, config.database_path.parent, config.originals_dir, config.uploads_dir):
            self.assertTrue(path.is_dir(), f"{path} was not created")
        config.ensure_dirs()  # idempotent

    def test_migrations_ship_with_the_package(self) -> None:
        names = sorted(path.name for path in self.env().migrations_dir.glob("*.sql"))
        self.assertTrue(names)
        self.assertTrue(names[0].startswith("0001"), names)


class OverrideTests(EnvCase):
    def test_relative_paths_are_resolved_against_the_home(self) -> None:
        config = self.env(PROMPTDB_DATA_DIR="library", PROMPTDB_DB_PATH="library/main.sqlite")
        self.assertEqual(config.data_dir, self.home / "library")
        self.assertEqual(config.database_path, self.home / "library" / "main.sqlite")
        self.assertEqual(config.originals_dir, self.home / "library" / "originals")

    def test_absolute_paths_win_over_the_data_directory(self) -> None:
        elsewhere = (self.home / "media-disk").resolve()
        config = self.env(
            PROMPTDB_ORIGINALS_DIR=str(elsewhere),
            PROMPTDB_THUMBS_DIR="thumbs-fast",
            PROMPTDB_STATIC_DIR=str(self.home / "assets"),
        )
        self.assertEqual(config.originals_dir, elsewhere)
        self.assertEqual(config.thumbnails_dir, self.home / "thumbs-fast")
        self.assertEqual(config.static_dir, self.home / "assets")

    def test_numbers_are_stripped_and_uppercase_levels_are_accepted(self) -> None:
        config = self.env(PROMPTDB_PORT=" 8790 ", PROMPTDB_LOG_LEVEL="WARNING", PROMPTDB_BASE_URL=" https://example.com/db ")
        self.assertEqual(config.port, 8790)
        self.assertEqual(config.log_level, "warning")
        self.assertEqual(config.public_base_url, "https://example.com/db")

    def test_empty_values_mean_the_default(self) -> None:
        config = self.env(PROMPTDB_PORT="", PROMPTDB_ITEMS_PER_PAGE="", PROMPTDB_USERNAME="", PROMPTDB_BASE_URL="")
        self.assertEqual(config.port, 8765)
        self.assertEqual(config.items_per_page, 60)
        self.assertEqual(config.username, "admin")
        self.assertEqual(config.public_base_url, "")

    def test_switches_accept_the_usual_spellings(self) -> None:
        self.assertFalse(self.env(AUTH_ENABLED="false").auth_enabled)
        self.assertFalse(self.env(AUTH_ENABLED="0").auth_enabled)
        self.assertTrue(self.env(AUTH_ENABLED="yes").auth_enabled)
        self.assertTrue(self.env(PROMPTDB_COOKIE_SECURE="true").cookie_secure)
        self.assertFalse(self.env(PROMPTDB_COOKIE_SECURE="no").cookie_secure)

    def test_the_folders_are_fixed_when_the_deployment_says_so(self) -> None:
        # Inside a container the library and the copies are the mounted folders, so the image
        # declares them fixed rather than letting the browser name a path in its own layer.
        self.assertIs(self.env(PROMPTDB_FIXED_FOLDERS="1").fixed_folders, True)
        self.assertIs(self.env(PROMPTDB_FIXED_FOLDERS="off").fixed_folders, False)
        # Unset: the process decides for itself, which is how a hand-written compose file
        # or a podman run behaves without declaring anything.
        self.assertIs(self.env(PROMPTDB_FIXED_FOLDERS="").fixed_folders, paths.in_container())


class ValidationTests(EnvCase):
    def assert_rejected(self, name: str, value: str, fragment: str) -> None:
        with self.assertRaises(ValueError) as caught:
            self.env(**{name: value})
        self.assertIn(name, str(caught.exception))
        self.assertIn(fragment, str(caught.exception))

    def test_non_numeric_values_name_the_variable(self) -> None:
        self.assert_rejected("PROMPTDB_PORT", "87ab", "must be an integer")
        self.assert_rejected("PROMPTDB_MAX_UPLOAD_MB", "hundred", "must be an integer")

    def test_out_of_range_values_are_refused(self) -> None:
        self.assert_rejected("PROMPTDB_PORT", "0", "must be >=")
        self.assert_rejected("PROMPTDB_PORT", "70000", "must be <=")
        self.assert_rejected("PROMPTDB_MAX_UPLOAD_MB", "4096", "must be <=")
        self.assert_rejected("PROMPTDB_ITEMS_PER_PAGE", "0", "must be >=")
        self.assert_rejected("PROMPTDB_THUMBNAIL_MAX_EDGE", "32", "must be >=")
        self.assert_rejected("PROMPTDB_THUMBNAIL_MAX_EDGE", "8192", "must be <=")

    def test_a_bad_configuration_never_partially_creates_the_library(self) -> None:
        with self.assertRaises(ValueError):
            self.env(PROMPTDB_ITEMS_PER_PAGE="0")
        self.assertFalse((self.home / "data").exists())

    def test_a_directory_this_process_may_not_create_is_reported(self) -> None:
        # A bind mount owned by another uid is the everyday case. from_env() has to hand
        # back a usable Config so the CLI can print the fix instead of a traceback.
        if os.geteuid() == 0:
            self.skipTest("root ignores the read-only directory")
        locked = self.home / "locked"
        locked.mkdir(mode=0o500)
        self.addCleanup(locked.chmod, 0o700)
        with self.assertLogs("promptdb.config", level="WARNING") as logs:
            config = self.env(PROMPTDB_DATA_DIR=str(locked / "library"))
        self.assertFalse(config.data_dir.exists())
        problems = config.ensure_dirs()
        self.assertTrue(problems, "ensure_dirs() claimed it had created the tree")
        self.assertEqual(problems[0][0], config.data_dir)
        self.assertTrue(any(str(config.data_dir) in line for line in logs.output), logs.output)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
