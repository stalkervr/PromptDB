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
import tempfile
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
        used = set(re.findall(r"\b(PROMPTDB_[A-Z_]+|AUTH_ENABLED)\b", (ROOT / "docker-compose.yml").read_text(encoding="utf-8")))
        unknown = used - supported - HOST_ONLY_VARS
        self.assertEqual(unknown, set(), f"docker-compose.yml mentions settings the app never reads: {sorted(unknown)}")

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

    def test_make_reads_the_host_folders_from_the_compose_file(self) -> None:
        # The library may live on another disk, but backup/restore/perms must still point
        # at the copy the container is serving. The compose file is the only place the two
        # host paths are written down; the Makefile asks scripts/compose-folders.py for
        # them, so there is no second copy that can drift to another disk. make also
        # creates the folders before Docker does (as root).
        compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        pairs = re.findall(r"^\s*- (/[^:\s]+):(/data|/backups)$", compose, re.MULTILINE)
        mounted = {container: host for host, container in pairs}
        self.assertEqual(sorted(mounted), ["/backups", "/data"], "both folders have to be mounted")
        # One pair of lines for the whole stack: written twice, the container and the host
        # commands end up on two different folders, and a backup of the wrong library is a
        # backup that reports no error.
        self.assertEqual(len(pairs), 2, "each folder is chosen in exactly one place")

        make = (ROOT / "Makefile").read_text(encoding="utf-8")
        self.assertIn("scripts/compose-folders.py", make, "make must ask the compose file where the library is")
        self.assertIn("DATA_DIR ?= $(word 1,$(COMPOSE_FOLDERS))", make)
        self.assertIn("BACKUP_DIR ?= $(word 2,$(COMPOSE_FOLDERS))", make)
        self.assertNotIn("/mnt/data_2", make, "a host folder written in two files is a folder that can drift")
        self.assertIn("chown -R $(CONTAINER_USER)", make)
        self.assertIn("mkdir -p $(DATA_DIR) $(BACKUP_DIR)", make)

        printed = subprocess.run(
            [sys.executable, str(ROOT / "scripts/compose-folders.py")],
            capture_output=True,
            text=True,
            cwd=ROOT,
            check=True,
        ).stdout.split()
        self.assertEqual(printed, [mounted["/data"], mounted["/backups"]], "make must get the mounted folders, not a guess")

    def test_the_service_mounts_the_declared_folders(self) -> None:
        # The pair is declared once, in an anchor near the top of the file, and the service
        # merges it. That is what keeps "move the library to another disk" a one-place edit
        # for the container and for scripts/compose-folders.py alike.
        compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("x-folders: &folders", compose, "the folders are declared once, in an anchor")
        live = [line for line in compose.splitlines() if not line.lstrip().startswith("#")]
        self.assertEqual(sum("<<: *folders" in line for line in live), 1, "the service has to merge that declaration")

        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML is needed to resolve the merge key")
        declared = yaml.safe_load(compose)
        self.assertEqual(list(declared["services"]), ["promptdb"], "one container, started and stopped by hand")
        self.assertEqual(
            declared["services"]["promptdb"]["volumes"],
            declared["x-folders"]["volumes"],
            "the container must mount the folders the file declares",
        )

    def test_a_named_volume_is_reported_rather_than_guessed(self) -> None:
        # Mounting a named volume is a legitimate reading of the compose file, and then
        # the host commands have no folder to work with. Silence here is what turns into a
        # "backup succeeded" line about an empty directory.
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "docker-compose.yml"
            path.write_text(
                "services:\n  promptdb:\n    volumes:\n      - promptdb-data:/data\n      - /srv/copies:/backups\n",
                encoding="utf-8",
            )
            result = subprocess.run(
                [sys.executable, str(ROOT / "scripts/compose-folders.py"), "--file", str(path)],
                capture_output=True,
                text=True,
                check=False,
            )
        self.assertEqual(result.returncode, 1)
        self.assertIn("/data", result.stderr)
        self.assertIn("not mounted from a host folder", result.stderr)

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
        self.assertRegex(compose, r"(?m)^\s*- \S+:/backups$", "the archives have to live on the host, not in the image")

    def test_the_container_does_not_ask_for_folders_it_cannot_create(self) -> None:
        # A folder typed into the first-run window of a container is a folder inside the
        # image: writable for a moment, gone on the next recreate. The deployment therefore
        # declares both folders fixed, and the window reports them instead of asking.
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("PROMPTDB_FIXED_FOLDERS=1", dockerfile)

        compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn('PROMPTDB_FIXED_FOLDERS: "1"', compose)
        # The disk is chosen by a mounted folder, written literally rather than defaulted
        # from a file that may not be where compose is running.
        self.assertRegex(compose, r"(?m)^\s*- /[^:\s]+:/data$", "the library folder is a bind mount")

    def test_the_stack_is_configured_in_one_file(self) -> None:
        # There used to be a second file: copy .env.example, edit it, and hope compose is
        # run from the directory that holds it. A .env in another directory silently falls
        # back to ./data next to the compose file, which is how a library ends up on the
        # wrong disk. So the file is gone and nothing is interpolated any more: what the
        # stack runs with is what this file says.
        self.assertFalse((ROOT / ".env.example").exists(), "the compose file is the only place settings live")

        compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        live = [line for line in compose.splitlines() if not line.lstrip().startswith("#")]
        self.assertNotIn("${", "\n".join(live), "an interpolated default hides where a value came from")

        make = (ROOT / "Makefile").read_text(encoding="utf-8")
        for stale in ("-include .env", ".env.example", "make config"):
            self.assertNotIn(stale, make)

    def test_a_fresh_clone_needs_no_configuration(self) -> None:
        # Two commands have to be enough: build, then up. No password to hash by hand (the
        # first-run window asks for it), no uid to edit so the container can write the
        # folders, no folder to create before Docker invents them as root.
        make = (ROOT / "Makefile").read_text(encoding="utf-8")
        self.assertIn("$(COMPOSE) build", make)
        self.assertIn("$(COMPOSE) up -d", make)
        self.assertIn("up: dirs", make, "the folders must exist before Docker creates them as root")
        self.assertIn("TZ: Asia/", (ROOT / "docker-compose.yml").read_text(encoding="utf-8"), "the daily copy needs a zone to be read in")
        self.assertIn('user: "1000:1000"', (ROOT / "docker-compose.yml").read_text(encoding="utf-8"), "a bare docker compose up must be able to write the folders it mounts")

    def test_the_stack_leaves_the_ownership_to_the_operator(self) -> None:
        # The stack used to raise a second container, as root, for a single chown before the
        # library opened. Nobody who creates the folders on the host and hands them to
        # 1000:1000 ever needed that, so the stack is one service again and nothing in it runs
        # as root. What has to stay is the way back: the script in the image, make perms on
        # the host, and a command that says which folder is not writable.
        compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        live = "\n".join(line for line in compose.splitlines() if not line.lstrip().startswith("#"))
        for gone in ("depends_on:", "service_completed_successfully", "user: root", "perms:"):
            self.assertNotIn(gone, live, f"the stack runs one container; {gone} is left over")
        self.assertIn("docker compose run --rm --user root --entrypoint /app/docker/perms.sh promptdb", compose)

        script = ROOT / "docker/perms.sh"
        self.assertTrue(script.is_file(), "the image needs the script for the chown by hand")
        self.assertTrue(os.access(script, os.X_OK), "docker/perms.sh is not executable")
        text = script.read_text(encoding="utf-8")
        self.assertIn("chown -R", text)
        self.assertIn("PROMPTDB_CHOWN", text, "the chown has to be switchable off")
        self.assertIn("PROMPTDB_UID", text, "the target uid comes from the caller, not from the script")

        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("COPY docker/perms.sh", dockerfile)
        self.assertIn("chmod 0755 /app/docker/perms.sh", dockerfile)
        self.assertIn("PROMPTDB_UID=1000", dockerfile, "the image account must be the uid compose defaults to")

        make = (ROOT / "Makefile").read_text(encoding="utf-8")
        self.assertIn("perms: folders", make, "make perms is now the documented way to fix an owner")
        self.assertIn("chown -R $(CONTAINER_USER)", make)

    def test_requirements_match_the_only_runtime_dependency(self) -> None:
        text = (ROOT / "backend/requirements.txt").read_text(encoding="utf-8")
        packages = [line.split("#")[0].strip() for line in text.splitlines() if line.strip() and not line.startswith("#")]
        self.assertEqual([package.split(">")[0].split("=")[0] for package in packages], ["Pillow"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
