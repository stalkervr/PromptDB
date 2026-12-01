"""Deployment artifacts: backup/restore scripts, demo seeding, compose contract.

The scripts are shell/python, not application code, but they are part of what
the specification promises (self-hosted + backups), so they are executed here
against a real library instead of being reviewed by eye.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import tarfile
import unittest
from pathlib import Path

from app.media import metadata
from app.media.formats import sniff
from tests.support import HOST_ONLY_VARS, Client, LibraryTestCase, sample_jpeg, sample_png

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"


def run(*argv: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable if argv[0].endswith(".py") else "bash", *argv], capture_output=True, text=True)


class BackupRestoreTests(LibraryTestCase):
    default_groups = False
    def setUp(self) -> None:
        super().setUp()
        self.first = self.create_item(sample_png(size=(300, 200)), title="arch", prompt="mountain lake", tags=["nature"], groups=["Trip"])
        self.second = self.create_item(sample_jpeg(size=(200, 300)), title="badge", prompt="circle logo", tags=["logo"])
        self.backup_dir = self.storage.root / "backups"

    def test_backup_then_restore_recovers_the_whole_library(self) -> None:
        self.app.db.close()

        result = run(str(SCRIPTS / "backup.sh"), "--data", str(self.app.config.data_dir), "--out", str(self.backup_dir))
        self.assertEqual(result.returncode, 0, result.stderr)
        archives = sorted(self.backup_dir.glob("promptdb-*.tar.gz"))
        self.assertEqual(len(archives), 1, result.stdout)
        self.assertTrue((self.backup_dir / "latest.tar.gz").is_symlink() or (self.backup_dir / "latest.tar.gz").exists())

        with tarfile.open(archives[0]) as bundle:
            members = set(bundle.getnames())
            self.assertIn("./library.db", members)
            self.assertIn("./manifest.json", members)
            self.assertTrue(any(name.startswith("./thumbs/") for name in members), "thumbnails must be part of the backup")
            self.assertTrue(any(name.startswith("./originals/") for name in members), "originals must be part of the backup")
            manifest = json.loads(bundle.extractfile("./manifest.json").read().decode("utf-8"))
        self.assertEqual(manifest["tables"]["media_items"], 2)
        self.assertEqual(manifest["tables"]["tags"], 2)

        # wipe the library, then restore it
        for path in sorted(self.app.config.data_dir.rglob("*"), reverse=True):
            if path.is_file():
                path.unlink()
        self.assertFalse(any(self.app.config.originals_dir.rglob("*.jpg")))

        restored = run(
            str(SCRIPTS / "restore.sh"),
            "--from",
            str(archives[0]),
            "--data",
            str(self.app.config.data_dir),
            "--force",
        )
        self.assertEqual(restored.returncode, 0, restored.stderr)

        reopened_app = self.storage.app()
        reopened = Client(reopened_app)
        try:
            stats = reopened.json("GET", "/api/stats")
            self.assertEqual(stats["items"], 2)
            self.assertEqual(stats["tags"], 2)
            self.assertEqual(stats["groups"], 1)
            detail = reopened.get(f"/api/items/{self.first['id']}").json()
            self.assertEqual(detail["prompt"], "mountain lake")
            self.assertEqual([tag["name"] for tag in detail["tags"]], ["nature"])
            self.assertEqual([group["name"] for group in detail["groups"]], ["Trip"])
            self.assertEqual(reopened.get(detail["thumb_url"]).status, 200)
            self.assertEqual(reopened.get(detail["file_url"]).status, 200)
        finally:
            reopened_app.db.close()

    def test_restore_refuses_to_clobber_a_library_without_force(self) -> None:
        self.app.db.close()
        self.assertEqual(run(str(SCRIPTS / "backup.sh"), "--data", str(self.app.config.data_dir), "--out", str(self.backup_dir)).returncode, 0)
        archive = next(iter(sorted(self.backup_dir.glob("promptdb-*.tar.gz"))))
        refused = run(str(SCRIPTS / "restore.sh"), "--from", str(archive), "--data", str(self.app.config.data_dir))
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("not empty", refused.stderr)
        originals = [path for path in self.app.config.originals_dir.rglob("*") if path.is_file()]
        self.assertEqual(len(originals), 2, "the live library must stay untouched")

    def test_old_backups_are_pruned(self) -> None:
        self.app.db.close()
        for _ in range(3):
            self.assertEqual(
                run(str(SCRIPTS / "backup.sh"), "--data", str(self.app.config.data_dir), "--out", str(self.backup_dir), "--keep", "2").returncode,
                0,
            )
        self.assertEqual(len(list(self.backup_dir.glob("promptdb-*.tar.gz"))), 2)

    def test_backup_without_a_database_reports_clearly(self) -> None:
        result = run(str(SCRIPTS / "backup.sh"), "--data", str(self.storage.root / "nowhere"), "--out", str(self.backup_dir))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no data directory", result.stderr)


class DemoSeedTests(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile

        self._tmp = tempfile.TemporaryDirectory(prefix="promptdb-seed-")
        self.addCleanup(self._tmp.cleanup)
        self.out = Path(self._tmp.name) / "demo"

        spec = importlib.util.spec_from_file_location("seed_demo", SCRIPTS / "seed_demo.py")
        self.assertTrue(spec and spec.loader)
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)

    def test_generated_files_carry_parameters_the_app_can_read(self) -> None:
        self.assertEqual(self.module.main(["--count", "6", "--seed", "3", "--write-only", str(self.out)]), 0)
        manifest = json.loads((self.out / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(len(manifest), 6)

        hinted = 0
        for record in manifest:
            path = self.out / record["file_name"]
            self.assertTrue(path.is_file(), f"{record['file_name']} was not written")
            sniffed = sniff(path)
            self.assertIsNotNone(sniffed, record["file_name"])
            self.assertEqual(sniffed.extension, path.suffix.lower(), record["file_name"])
            self.assertEqual(sniffed.mime_type, record["mime_type"], record["file_name"])
            if not record["use_metadata_hints"]:
                continue
            hinted += 1
            hints = metadata.extract(path)
            self.assertTrue(hints.prompt, record["file_name"])
            self.assertIsInstance(hints.steps, int)
            self.assertTrue(hints.seed)
            self.assertTrue(hints.model_name)
        self.assertGreaterEqual(hinted, 1, "at least one demo file must exercise metadata extraction")

    def test_count_is_validated(self) -> None:
        with self.assertRaises(SystemExit):
            self.module.main(["--count", "0", "--write-only", str(self.out)])


class ComposeContractTests(unittest.TestCase):
    def test_compose_only_sets_settings_the_app_understands(self) -> None:
        supported = set(re.findall(r'_env(?:_int|_bool|_path)?\("([A-Z_]+)"', (ROOT / "backend/app/config.py").read_text(encoding="utf-8")))
        self.assertIn("PROMPTDB_PORT", supported)
        for name in ("docker-compose.yml", ".env.example"):
            used = set(re.findall(r"\b(PROMPTDB_[A-Z_]+|AUTH_ENABLED)\b", (ROOT / name).read_text(encoding="utf-8")))
            unknown = used - supported - HOST_ONLY_VARS
            self.assertEqual(unknown, set(), f"{name} mentions settings the app never reads: {sorted(unknown)}")

    def test_dockerfile_starts_the_server_and_health_checks_a_public_route(self) -> None:
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn('CMD ["serve"]', dockerfile)
        self.assertIn("ENTRYPOINT [\"python3\", \"-m\", \"app\"]", dockerfile)
        self.assertIn("/api/health", dockerfile)
        self.assertIn("USER promptdb", dockerfile)
        self.assertIn("VOLUME", dockerfile)
        self.assertIn("ffmpeg", dockerfile)
        compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("/data", compose)
        self.assertIn("PROMPTDB_DATA_DIR: /data", compose)

    def test_make_and_compose_agree_on_the_host_folders(self) -> None:
        # The library may live on another disk, but backup/restore/perms must still
        # point at the copy the container is serving: make reads the same .env that
        # compose interpolates, and creates the folders before Docker does (as root).
        make = (ROOT / "Makefile").read_text(encoding="utf-8")
        self.assertIn("-include .env", make)
        self.assertIn("DATA_DIR ?= $(PROMPTDB_DATA_HOST)", make)
        self.assertIn("BACKUP_DIR ?= $(PROMPTDB_BACKUP_HOST)", make)
        self.assertIn("chown -R $(CONTAINER_USER)", make)
        self.assertIn("mkdir -p $(DATA_DIR) $(BACKUP_DIR)", make)

    def test_pillow_reaches_the_interpreter_that_runs_the_app(self) -> None:
        # Pillow is optional at import time, so a broken install does not stop the
        # container: the library simply loses every thumbnail. "pip install --prefix"
        # without a real venv writes to a directory the interpreter never searches,
        # hence the plain install plus an import that fails the build.
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertNotIn("--prefix", dockerfile)
        self.assertIn("pip install --no-cache-dir", dockerfile)
        self.assertIn("import PIL.Image", dockerfile)
        self.assertIn("python -m app --help", dockerfile)

    def test_the_container_keeps_its_backup_directory_outside_the_image(self) -> None:
        # Settings → Backups is only useful if the archives outlive the container,
        # and the app refuses to write them under /data, so the image needs its own
        # writable folder that compose mounts from the host.
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("PROMPTDB_BACKUP_DIR=/backups", dockerfile)
        self.assertIn("/backups", dockerfile.split("chown -R promptdb:promptdb")[1].splitlines()[0])

        compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("PROMPTDB_BACKUP_DIR: /backups", compose)
        self.assertIn("${PROMPTDB_BACKUP_HOST:-./backups}:/backups", compose)

    def test_the_container_does_not_ask_for_folders_it_cannot_create(self) -> None:
        # A folder typed into the first-run window of a container is a folder inside the
        # image: writable for a moment, gone on the next recreate. The deployment therefore
        # declares both folders fixed, and the window reports them instead of asking.
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("PROMPTDB_FIXED_FOLDERS=1", dockerfile)

        compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("PROMPTDB_FIXED_FOLDERS: ${PROMPTDB_FIXED_FOLDERS:-1}", compose)
        # compose interpolates .env, so an operator who really wants to choose a subfolder
        # inside a mounted disk can undo the declaration without rebuilding the image.
        self.assertIn("${PROMPTDB_DATA_HOST:-./data}:/data", compose)

    def test_a_fresh_clone_needs_no_configuration(self) -> None:
        # The first start used to mean: copy .env, edit the uid/gid so the container can
        # write ./data, hash a password by hand. Two commands have to be enough, so the
        # pieces that made it work are pinned here.
        example = (ROOT / ".env.example").read_text(encoding="utf-8")
        active = [line for line in example.splitlines() if line.strip() and not line.startswith("#")]
        self.assertEqual(active, [], ".env.example is a list of options, not a form to fill in")

        make = (ROOT / "Makefile").read_text(encoding="utf-8")
        self.assertIn("$(shell id -u)", make, "make must run the container as the caller, not as 10001")
        self.assertIn("up: dirs", make, "the folders must exist before Docker creates them as root")
        self.assertIn("$(or $(TZ)", make, "the instance should use the host's timezone, not UTC")

        compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("${PROMPTDB_UID:-1000}", compose, "a bare docker compose up must be able to write ./data")

    def test_the_bind_mounts_are_owned_by_the_uid_the_app_runs_as(self) -> None:
        # A fresh clone used to end in "Permission denied: /data/originals": a bind mount
        # brings the owner it has on the host, and the application container is not root, so
        # the first start needed a hand-edited .env. The image carries docker/perms.sh, and
        # compose runs it as root for the one chown before the library opens SQLite.
        compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("perms:", compose)
        self.assertIn("/app/docker/perms.sh", compose)
        self.assertIn("user: root", compose)
        self.assertIn("condition: service_completed_successfully", compose)

        script = ROOT / "docker/perms.sh"
        self.assertTrue(script.is_file(), "the image needs the script the perms service runs")
        self.assertTrue(os.access(script, os.X_OK), "docker/perms.sh is not executable")
        text = script.read_text(encoding="utf-8")
        self.assertIn("chown -R", text)
        self.assertIn("PROMPTDB_CHOWN", text, "the chown has to be switchable off")
        self.assertIn("PROMPTDB_UID", text, "the target uid comes from the stack, not from the script")

        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("COPY docker/perms.sh", dockerfile)
        self.assertIn("chmod 0755 /app/docker/perms.sh", dockerfile)
        self.assertIn("PROMPTDB_UID=1000", dockerfile, "the image account must be the uid compose defaults to")

    def test_requirements_match_the_only_runtime_dependency(self) -> None:
        text = (ROOT / "backend/requirements.txt").read_text(encoding="utf-8")
        packages = [line.split("#")[0].strip() for line in text.splitlines() if line.strip() and not line.startswith("#")]
        self.assertEqual([package.split(">")[0].split("=")[0] for package in packages], ["Pillow"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
