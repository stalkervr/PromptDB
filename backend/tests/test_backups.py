"""Copies made by the running application: layout, retention, download (spec §15).

The archive shape is a contract, not an implementation detail: ``scripts/backup.sh``
and ``scripts/restore.sh`` understand the same members, so an archive written here
has to be readable by them and the other way round.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import tarfile
import time
import unittest
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

from app import backups
from tests.support import Client, LibraryTestCase, TempStorage, sample_jpeg, sample_png

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"


def members(archive: Path) -> set[str]:
    with tarfile.open(archive) as bundle:
        return set(bundle.getnames())


def read_manifest(archive: Path) -> dict:
    with tarfile.open(archive) as bundle:
        return json.loads(bundle.extractfile("./manifest.json").read().decode("utf-8"))


class BackupCopyTests(LibraryTestCase):
    default_groups = False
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

    def test_the_settings_form_sends_what_the_inputs_hold(self) -> None:
        # A browser sends every control as text, including the time input, and it
        # leaves the folder field empty when the stored one should stay put.
        response = self.client.put(
            "/api/backups/settings",
            {"keep": "3", "auto_enabled": True, "auto_time": "01:30", "dir": ""},
        )
        self.assertEqual(response.status, 422, "an empty folder is not a folder")

        response = self.client.put("/api/backups/settings", {"keep": "3", "auto_enabled": True, "auto_time": "01:30"})
        self.assertEqual(response.status, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["keep"], 3)
        self.assertEqual(payload["auto_time"], "01:30")
        self.assertEqual(payload["next_run"], date.today().isoformat())

    def test_the_folder_shown_by_the_panel_is_the_one_the_server_uses(self) -> None:
        listing = self.client.get("/api/backups").json()
        self.assertEqual(listing["dir"], str(self.app.config.backup_dir))
        self.assertTrue(listing["max_keep"] >= backups.DEFAULT_KEEP)
        self.assertEqual(listing["archives"], [])
        self.assertEqual(listing["last"]["file"], "")
        # The panel prints these next to the folder field, so a typed path that belongs to
        # another uid is answered with the folders that really can be written.
        self.assertIn(str(self.app.config.data_dir), listing["writable_roots"])

    def test_a_relative_directory_is_taken_relative_to_the_library(self) -> None:
        response = self.client.put("/api/backups/settings", {"dir": "other-copies"})
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual(response.json()["dir"], str((self.app.config.data_dir.parent / "other-copies").resolve()))

    def test_the_backup_directory_may_not_live_inside_the_data_directory(self) -> None:
        response = self.client.put("/api/backups/settings", {"dir": str(self.app.config.data_dir / "backups")})
        self.assertEqual(response.status, 422)
        self.assertIn("data directory", response.json()["error"]["message"])

    def test_a_folder_this_process_may_not_create_names_the_folders_it_may(self) -> None:
        # The usual container surprise: the mount belongs to another uid, so the mkdir the
        # browser asked for answers "[Errno 13] Permission denied". Alone that is not
        # fixable, so the message has to name the folders which do work here.
        if os.geteuid() == 0:
            self.skipTest("root is never refused a folder")
        locked = self.app.config.data_dir.parent / "locked"
        locked.mkdir(mode=0o500)

        response = self.client.put("/api/backups/settings", {"dir": str(locked / "copies")})
        locked.chmod(0o700)
        self.assertEqual(response.status, 422, response.text)
        message = response.json()["error"]["message"]
        self.assertIn("Permission denied", message, "the reason itself must stay visible")
        self.assertIn("may not create folders there", message)
        self.assertIn(str(self.app.config.data_dir), message, "the usable folders have to be named")
        self.assertIn("mounted folders", message)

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


class BackupRestoreTests(LibraryTestCase):
    default_groups = False
    def setUp(self) -> None:
        super().setUp()
        self.client.put("/api/backups/settings", {"keep": 5, "auto_enabled": False})
        self.first = self.create_item(sample_png(size=(300, 200)), title="arch", prompt="mountain lake", groups=["Trip"])
        self.second = self.create_item(sample_jpeg(size=(200, 300)), title="badge", prompt="circle logo")
        self.archive = self.client.post("/api/backups", {}).json()["archive"]["name"]

    def test_the_library_comes_back_with_its_files(self) -> None:
        for item in (self.first, self.second):
            self.assertEqual(self.client.delete(f"/api/items/{item['id']}").status, 204)
        self.assertEqual(self.client.json("GET", "/api/items?home=all")["total"], 0)

        restored = self.client.post("/api/backups/restore", {"name": self.archive})
        self.assertEqual(restored.status, 200, restored.text)
        payload = restored.json()
        self.assertEqual(payload["from"], self.archive)
        self.assertEqual(payload["counts"]["media_items"], 2)
        self.assertEqual(payload["counts"]["groups"], 1)

        feed = self.client.json("GET", "/api/items?home=all")
        self.assertEqual(feed["total"], 2)
        titles = sorted(item["title"] for item in feed["items"])
        self.assertEqual(titles, ["arch", "badge"])

        # the originals were restored with the database, so the file is served again
        restored_item = next(item for item in feed["items"] if item["title"] == "arch")
        served = self.client.request("GET", restored_item["file_url"])
        self.assertEqual(served.status, 200)
        self.assertEqual(served.body[:2], b"\x89P")

    def test_the_state_before_the_restore_is_kept(self) -> None:
        self.client.delete(f"/api/items/{self.second['id']}")
        payload = self.client.post("/api/backups/restore", {"name": self.archive}).json()

        kept = self.app.config.data_dir.parent / payload["kept"]
        self.assertTrue(kept.is_dir())
        self.assertIn(".before-restore.", kept.name)
        # the library as it was a second ago is one archive away, too
        safety = self.app.config.backup_dir / payload["safety"]
        self.assertTrue(safety.is_file())
        self.assertIn("-before-restore", safety.name)
        self.assertEqual(read_manifest(safety)["tables"]["media_items"], 1)

    def test_an_archive_without_a_database_is_refused(self) -> None:
        bogus = self.app.config.backup_dir / "promptdb-20200101-000000Z.tar.gz"
        bogus.parent.mkdir(parents=True, exist_ok=True)
        with tarfile.open(bogus, "w:gz") as bundle:
            bundle.addfile(tarfile.TarInfo("./manifest.json"), io.BytesIO(b"{}"))

        response = self.client.post("/api/backups/restore", {"name": bogus.name})
        self.assertEqual(response.status, 422, response.text)
        self.assertIn("library.db", response.json()["error"]["message"])
        self.assertEqual(self.client.json("GET", "/api/items?home=all")["total"], 2)

    def test_a_corrupted_archive_leaves_the_library_alone(self) -> None:
        broken = self.app.config.backup_dir / "promptdb-20200102-000000Z.tar.gz"
        broken.write_bytes(b"\x1f\x8b this is not a tar archive")
        response = self.client.post("/api/backups/restore", {"name": broken.name})
        self.assertEqual(response.status, 422)
        self.assertIn("cannot be read", response.json()["error"]["message"])
        self.assertEqual(self.client.json("GET", "/api/items?home=all")["total"], 2)

    def test_an_unknown_name_is_not_a_restore(self) -> None:
        self.assertEqual(self.client.post("/api/backups/restore", {"name": "promptdb-nope.tar.gz"}).status, 404)
        self.assertEqual(self.client.post("/api/backups/restore", {"name": "../../etc/passwd"}).status, 422)
        self.assertEqual(self.client.post("/api/backups/restore", {}).status, 422)

    def test_the_restored_library_still_answers_on_the_same_connection(self) -> None:
        self.client.post("/api/backups/restore", {"name": self.archive})
        self.assertEqual(self.client.json("GET", "/api/health")["status"], "ok")
        stats = self.client.json("GET", "/api/stats")
        self.assertEqual(stats["items"], 2)
        self.assertEqual(stats["groups"], 1)


class RestoreScopeTests(unittest.TestCase):
    def test_a_restore_refuses_a_library_split_across_directories(self) -> None:
        # An archive holds the data directory. When an operator has pointed the
        # originals somewhere else, a copy cannot contain them, and putting only
        # part of the library back would break the link between rows and files.
        from dataclasses import replace

        storage = TempStorage()
        app = storage.app()
        try:
            name = Client(app).post("/api/backups", {}).json()["archive"]["name"]
            app.config = replace(app.config, originals_dir=storage.root / "media")

            response = Client(app).post("/api/backups/restore", {"name": name})
            self.assertEqual(response.status, 422, response.text)
            self.assertIn("scripts/restore.sh", response.json()["error"]["message"])
            self.assertEqual(Client(app).json("GET", "/api/health")["status"], "ok")
        finally:
            app.db.close()
            storage.cleanup()


class BackupScheduleTests(LibraryTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.client.put("/api/backups/settings", {"keep": 5, "auto_enabled": True, "auto_time": "00:00"})
        self.create_item(sample_png(size=(240, 160)), title="sched", prompt="night sky")
        self.watchdog = backups.Watchdog(self.app, interval=0.05)

    def names(self) -> list[str]:
        return [archive["name"] for archive in self.client.json("GET", "/api/backups")["archives"]]

    def test_one_copy_per_local_day(self) -> None:
        morning = datetime(2026, 11, 30, 9, 0)
        self.assertEqual(backups.due(self.app, morning), date(2026, 11, 30))

        self.assertTrue(self.watchdog.tick(morning))
        self.assertIsNone(backups.due(self.app, morning))
        self.assertIsNone(self.watchdog.tick(datetime(2026, 11, 30, 23, 59)))
        self.assertEqual(len(self.names()), 1, "starting late must not run twice for one day")

        self.assertTrue(self.watchdog.tick(datetime(2026, 12, 1, 0, 1)))
        self.assertEqual(len(self.names()), 2)

    def test_the_scheduled_moment_has_to_arrive_first(self) -> None:
        self.client.put("/api/backups/settings", {"auto_time": "23:30"})
        self.assertIsNone(backups.due(self.app, datetime(2026, 11, 30, 23, 29)))
        self.assertEqual(backups.due(self.app, datetime(2026, 11, 30, 23, 30)), date(2026, 11, 30))
        # next_run answers for the running clock: today while the moment is still
        # ahead of it, and today as a pending copy once the moment has passed.
        self.assertEqual(self.client.json("GET", "/api/backups")["next_run"], date.today().isoformat())

    def test_the_schedule_can_be_turned_off(self) -> None:
        self.client.put("/api/backups/settings", {"auto_enabled": False})
        self.assertIsNone(backups.due(self.app, datetime(2026, 11, 30, 23, 59)))
        self.assertIsNone(self.watchdog.tick(datetime(2026, 11, 30, 23, 59)))
        self.assertEqual(self.names(), [])
        self.assertEqual(self.client.json("GET", "/api/backups")["next_run"], "")

    def test_the_schedule_is_stored_in_the_library(self) -> None:
        stored = self.app.db.all_settings()
        self.assertEqual(stored["backup_auto_enabled"], "1")
        self.assertEqual(stored["backup_time"], "00:00")
        self.assertIn("backup_keep", stored)

    def test_a_failing_copy_is_reported_instead_of_taking_the_thread_down(self) -> None:
        self.app.config = replace(self.app.config, database_path=self.storage.root / "gone.db")
        self.assertIsNone(self.watchdog.tick(datetime(2026, 11, 30, 9, 0)))
        self.assertEqual(self.names(), [])
        last = self.client.json("GET", "/api/backups")["last"]
        self.assertTrue(last["status"].startswith("failed:"))
        self.assertEqual(last["file"], "")
        # the day counts as served: a broken path must not be retried every 30 s
        self.assertIsNone(self.watchdog.tick(datetime(2026, 11, 30, 9, 5)))

    def test_a_manual_copy_holds_the_schedule_back(self) -> None:
        with backups.library_lock(self.app):
            self.assertIsNone(self.watchdog.tick(datetime(2026, 11, 30, 9, 0)))
        self.assertEqual(self.names(), [])
        self.assertTrue(self.watchdog.tick(datetime(2026, 11, 30, 9, 0)))
        self.assertEqual(len(self.names()), 1)

    def test_the_thread_actually_writes_the_copy(self) -> None:
        self.client.put("/api/backups/settings", {"auto_time": datetime.now().strftime("%H:%M")})
        watchdog = backups.Watchdog(self.app, interval=0.05)
        watchdog.start()
        try:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and not self.names():
                time.sleep(0.05)
        finally:
            watchdog.stop()
            watchdog.join(timeout=2)
        self.assertFalse(watchdog.is_alive())
        self.assertEqual(len(self.names()), 1)
        self.assertEqual(self.client.json("GET", "/api/backups")["last"]["status"], "scheduled")

    def test_the_server_starts_and_stops_the_watchdog(self) -> None:
        source = (ROOT / "backend/app/cli.py").read_text(encoding="utf-8")
        self.assertIn("backups.Watchdog(app)", source)
        self.assertIn("watchdog.stop()", source)
        self.assertIn("watchdog.join(", source)


class BackupServiceRulesTests(unittest.TestCase):
    def test_only_one_copy_or_restore_runs_at_a_time(self) -> None:
        # The lock is not reentrant on purpose: a restore that also takes a safety
        # copy holds it once, and any second writer is turned away instead of
        # interleaving with a half-written archive.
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
