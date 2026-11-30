"""Copies made by the running application: layout, retention, download (spec §15).

The archive shape is a contract, not an implementation detail: ``scripts/backup.sh``
and ``scripts/restore.sh`` understand the same members, so an archive written here
has to be readable by them and the other way round.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tarfile
import unittest
from pathlib import Path

from app import backups
from tests.support import Client, LibraryTestCase, sample_jpeg, sample_png

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"


def members(archive: Path) -> set[str]:
    with tarfile.open(archive) as bundle:
        return set(bundle.getnames())


def read_manifest(archive: Path) -> dict:
    with tarfile.open(archive) as bundle:
        return json.loads(bundle.extractfile("./manifest.json").read().decode("utf-8"))


class BackupCopyTests(LibraryTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.client.put("/api/backups/settings", {"keep": 5, "auto_enabled": False})
        self.create_item(sample_png(size=(300, 200)), title="arch", prompt="mountain lake", groups=["Trip"])
        self.create_item(sample_jpeg(size=(200, 300)), title="badge", prompt="circle logo")

    # ------------------------------------------------------------------- create
    def test_a_copy_holds_the_database_files_and_a_manifest(self) -> None:
        created = self.client.post("/api/backups", {})
        self.assertEqual(created.status, 201, created.text)
        name = created.json()["archive"]["name"]
        self.assertTrue(name.startswith("promptdb-") and name.endswith(".tar.gz"))
        self.assertGreater(created.json()["archive"]["bytes"], 0)

        archive = self.app.config.backup_dir / name
        self.assertTrue(archive.is_file())
        names = members(archive)
        self.assertIn("./library.db", names)
        self.assertIn("./manifest.json", names)
        self.assertTrue(any(name.startswith("./originals/") for name in names), "originals belong in a copy")
        self.assertTrue(any(name.startswith("./thumbs/") for name in names), "thumbnails belong in a copy")

    def test_a_copy_skips_the_live_wal_pair_and_pending_uploads(self) -> None:
        pending = self.app.config.uploads_dir / "half-uploaded.jpg"
        pending.write_bytes(b"not a whole file")
        name = self.client.post("/api/backups", {}).json()["archive"]["name"]

        names = members(self.app.config.backup_dir / name)
        self.assertNotIn("./library.db-wal", names)
        self.assertNotIn("./library.db-shm", names)
        self.assertFalse(any(part == "uploads" for item in names for part in item.split("/")), "uploads are not library data")

    def test_the_manifest_counts_the_library(self) -> None:
        name = self.client.post("/api/backups", {}).json()["archive"]["name"]
        manifest = read_manifest(self.app.config.backup_dir / name)
        self.assertEqual(manifest["tables"]["media_items"], 2)
        self.assertEqual(manifest["tables"]["groups"], 1)
        self.assertIn("created_utc", manifest)
        # what the library believed at the moment of the copy, last-run bookkeeping
        # aside: those two keys are only written once the archive already exists.
        self.assertEqual(manifest["settings"], {"backup_auto_enabled": "0", "backup_keep": "5"})
        self.assertEqual(manifest["tables"]["app_settings"], len(manifest["settings"]))

    def test_a_copy_is_readable_by_the_restore_script(self) -> None:
        name = self.client.post("/api/backups", {}).json()["archive"]["name"]
        listing = subprocess.run(
            ["bash", str(SCRIPTS / "restore.sh"), "--from", str(self.app.config.backup_dir / name), "--list"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(listing.returncode, 0, listing.stderr)
        self.assertIn("./library.db", listing.stdout)
        self.assertIn("./manifest.json", listing.stdout)

    def test_latest_points_at_the_newest_copy(self) -> None:
        first = self.client.post("/api/backups", {}).json()["archive"]["name"]
        second = self.client.post("/api/backups", {}).json()["archive"]["name"]
        link = self.app.config.backup_dir / backups.LATEST
        self.assertTrue(link.is_file())
        self.assertEqual(str(link.readlink() if link.is_symlink() else link.read_text()).strip(), second)
        self.assertNotEqual(first, second)

    # ---------------------------------------------------------------- retention
    def test_retention_keeps_only_the_two_newest(self) -> None:
        self.client.put("/api/backups/settings", {"keep": 2})
        written = [self.client.post("/api/backups", {}).json()["archive"]["name"] for _ in range(3)]

        payload = self.client.json("GET", "/api/backups")
        kept = [archive["name"] for archive in payload["archives"]]
        self.assertEqual(len(kept), 2)
        self.assertEqual(sorted(kept), sorted(written[1:]))
        self.assertNotIn(written[0], kept)
        # the newest copy is listed first: the UI offers it as the restore candidate.
        # Names are only sorted by themselves, so "…Z-1" (a second collision) is
        # newer than "…Z" even though it sorts before it.
        self.assertEqual(payload["archives"][0]["name"], written[-1])

    def test_keep_zero_retains_everything(self) -> None:
        self.client.put("/api/backups/settings", {"keep": 0})
        for _ in range(3):
            self.client.post("/api/backups", {})
        self.assertEqual(len(self.client.json("GET", "/api/backups")["archives"]), 3)

    # ----------------------------------------------------------------- settings
    def test_settings_are_persisted_and_the_directory_is_created(self) -> None:
        target = self.storage.root / "elsewhere" / "copies"
        response = self.client.put(
            "/api/backups/settings",
            {"dir": str(target), "keep": 1, "auto_enabled": True, "auto_time": "03:15"},
        )
        self.assertEqual(response.status, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["dir"], str(target))
        self.assertEqual(payload["keep"], 1)
        self.assertTrue(payload["auto_enabled"])
        self.assertEqual(payload["auto_time"], "03:15")

        name = self.client.post("/api/backups", {}).json()["archive"]["name"]
        self.assertTrue((target / name).is_file())

    def test_a_relative_directory_is_taken_relative_to_the_library(self) -> None:
        response = self.client.put("/api/backups/settings", {"dir": "other-copies"})
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(response.json()["dir"], str((self.app.config.data_dir.parent / "other-copies").resolve()))

    def test_the_backup_directory_may_not_live_inside_the_data_directory(self) -> None:
        response = self.client.put("/api/backups/settings", {"dir": str(self.app.config.data_dir / "backups")})
        self.assertEqual(response.status, 422)
        self.assertIn("data directory", response.json()["error"]["message"])

    def test_the_schedule_is_validated(self) -> None:
        for value in ("25:00", "3:00pm", "0700", ""):
            response = self.client.put("/api/backups/settings", {"auto_time": value})
            self.assertEqual(response.status, 422, f"{value!r} should not be accepted")
        bad_keep = self.client.put("/api/backups/settings", {"keep": 400})
        self.assertEqual(bad_keep.status, 422)
        empty = self.client.put("/api/backups/settings", {})
        self.assertEqual(empty.status, 422)

    # ------------------------------------------------------------------ delete
    def test_a_copy_can_be_deleted_and_an_unknown_one_cannot(self) -> None:
        name = self.client.post("/api/backups", {}).json()["archive"]["name"]
        removed = self.client.delete(f"/api/backups/{name}")
        self.assertEqual(removed.status, 200, removed.text)
        self.assertEqual(removed.json()["removed"], name)
        self.assertFalse((self.app.config.backup_dir / name).exists())

        self.assertEqual(self.client.delete("/api/backups/promptdb-nope.tar.gz").status, 404)
        self.assertEqual(self.client.delete("/api/backups/..%2Fsecret.tar.gz").status, 422)

    def test_an_archive_can_be_taken_away_for_another_host(self) -> None:
        name = self.client.post("/api/backups", {}).json()["archive"]["name"]
        response = self.client.request("GET", f"/api/backups/{name}/download")
        self.assertEqual(response.status, 200)
        self.assertEqual(response.header("Content-Disposition"), f'attachment; filename="{name}"')
        self.assertEqual(response.body[:2], b"\x1f\x8b")

        head = self.client.request("HEAD", f"/api/backups/{name}/download")
        self.assertEqual(head.status, 200)
        self.assertEqual(int(head.header("Content-Length")), len(response.body))
        self.assertEqual(self.client.request("GET", "/api/backups/promptdb-nope.tar.gz/download").status, 404)


class BackupServiceRulesTests(unittest.TestCase):
    def test_only_one_copy_or_restore_runs_at_a_time(self) -> None:
        # The lock is not reentrant on purpose: a restore that also takes a safety
        # copy holds it once, and any second writer is told to wait instead of
        # interleaving with a half-written archive.
        from tests.support import TempStorage

        storage = TempStorage()
        app = storage.app()
        try:
            with backups.library_lock(app):
                with self.assertRaises(backups.Conflict):
                    backups.library_lock(app).__enter__()
            with backups.library_lock(app) as second:
                self.assertIsNone(second)
        finally:
            app.db.close()
            storage.cleanup()

    def test_the_app_reads_the_backup_directory_from_the_environment(self) -> None:
        # scripts/backup.sh has always taken PROMPTDB_BACKUP_DIR; the app now uses
        # the same variable, so a cron job and the UI cannot point at two places.
        source = (ROOT / "backend/app/config.py").read_text(encoding="utf-8")
        self.assertIn('_env_path("PROMPTDB_BACKUP_DIR"', source)
        self.assertIn("backup_dir: Path", source)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
