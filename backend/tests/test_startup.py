"""How the app is started and how it stops (spec §16: it has to be runnable).

``start.py`` in the repository root is the entry point people expect, and it is
exercised here as a subprocess so a broken ``sys.path`` cannot hide. The stop side
matters just as much: the signal handler used to call ``server.shutdown()`` from the
thread that was inside ``serve_forever()`` — the deadlock ``socketserver`` warns
about — and the process then survived its own Ctrl+C. Since the sandbox has no
sockets at all, ``serve()`` runs against a stub server instead of a bound port.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from pathlib import Path

from app import cli
from app.web import server as server_module
from tests.support import make_config

ROOT = Path(__file__).resolve().parents[2]


class EntryPointTests(unittest.TestCase):
    """`python start.py` has to work from any directory, without PYTHONPATH."""

    def setUp(self) -> None:
        self.home = tempfile.TemporaryDirectory(prefix="promptdb-start-")
        self.addCleanup(self.home.cleanup)
        self.env = {
            key: value
            for key, value in os.environ.items()
            if key not in {"PYTHONPATH", "PROMPTDB_DATA_DIR", "PROMPTDB_HOME"}
        }
        self.env["PROMPTDB_HOME"] = self.home.name
        self.env["AUTH_ENABLED"] = "false"

    def run_entry_point(self, *arguments: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(ROOT / "start.py"), *arguments],
            cwd=tempfile.gettempdir(),
            env=self.env,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_the_entry_point_is_a_plain_script_in_the_root(self) -> None:
        script = ROOT / "start.py"
        self.assertTrue(script.is_file())
        self.assertTrue(os.access(script, os.X_OK), "start.py is not executable")
        self.assertTrue(script.read_text(encoding="utf-8").startswith("#!"))

    def test_a_command_runs_without_pythonpath(self) -> None:
        done = self.run_entry_point("stats")
        self.assertEqual(done.returncode, 0, done.stderr)
        payload = json.loads(done.stdout)
        self.assertEqual(payload["items"], 0)
        # The repository root is where ./data lives, wherever the script was called from.
        self.assertTrue((Path(self.home.name) / "data" / "library.db").is_file(), done.stderr)

    def test_a_bare_call_serves_the_library(self) -> None:
        probe = (
            "import sys; sys.path.insert(0, %r); import start;"
            "print(','.join(start.command_line(sys.argv[1:])))" % str(ROOT)
        )
        bare = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, timeout=30)
        listed = subprocess.run([sys.executable, "-c", probe, "stats"], capture_output=True, text=True, timeout=30)
        self.assertEqual(bare.stdout.strip(), "serve")
        self.assertEqual(listed.stdout.strip(), "stats")


class StopTests(unittest.TestCase):
    """Ctrl+C and SIGTERM have to leave serve_forever and close everything."""

    def setUp(self) -> None:
        self.root = tempfile.TemporaryDirectory(prefix="promptdb-stop-")
        self.addCleanup(self.root.cleanup)
        self.config = make_config(Path(self.root.name))
        self.handlers = {number: signal.getsignal(number) for number in (signal.SIGINT, signal.SIGTERM)}
        self.addCleanup(self.reset_handlers)

    def reset_handlers(self) -> None:
        for number, handler in self.handlers.items():
            signal.signal(number, handler)

    def serve_under_a_stub(self, signum: signal.Signals) -> dict:
        """Run the real serve(); the stub stands in for the listening socket."""
        seen: dict = {}

        class StubServer:
            def __init__(self, host: str, port: int, app) -> None:
                self.closed = False
                self.interrupted = False
                seen["server"] = self

            def serve_forever(self, poll_interval: float | None = None) -> None:
                try:
                    for _ in range(60):  # at most six seconds: the signal must arrive
                        time.sleep(0.1)
                except KeyboardInterrupt:
                    self.interrupted = True
                    raise
                raise AssertionError("serve_forever ran on: no signal stopped it")

            def server_close(self) -> None:
                self.closed = True

            def shutdown(self) -> None:
                raise AssertionError("shutdown() must be called from another thread")

        original = server_module.PromptDBServer
        server_module.PromptDBServer = StubServer
        try:
            # os.kill reaches the process through the same path a terminal uses.
            threading.Timer(0.3, lambda: os.kill(os.getpid(), signum)).start()
            with self.assertLogs("promptdb", level="INFO") as logs:
                return {"code": cli.serve(self.config), "server": seen["server"], "logs": logs.output}
        finally:
            server_module.PromptDBServer = original

    def test_ctrl_c_stops_the_server(self) -> None:
        result = self.serve_under_a_stub(signal.SIGINT)
        self.assertEqual(result["code"], 0)
        self.assertTrue(result["server"].interrupted, "serve_forever was not interrupted")
        self.assertTrue(result["server"].closed, "the listening socket was not closed")
        self.assertTrue(any("shutting down" in line for line in result["logs"]))
        self.assertTrue(any("stopped" in line for line in result["logs"]))

    def test_sigterm_stops_the_server(self) -> None:
        result = self.serve_under_a_stub(signal.SIGTERM)
        self.assertEqual(result["code"], 0)
        self.assertTrue(result["server"].closed, "the listening socket was not closed")

    def test_the_handlers_raise_instead_of_calling_shutdown(self) -> None:
        # The deadlock was structural: shutdown() waits for the poll loop, and the
        # handler runs inside that loop. A handler must therefore never call it.
        cli.install_signal_handlers(__import__("logging").getLogger("promptdb"))
        for signum in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(signal=signum.name):
                with self.assertRaises(KeyboardInterrupt):
                    os.kill(os.getpid(), signum)

    def test_a_data_directory_the_process_cannot_write_stops_with_a_hint(self) -> None:
        # SQLite answers such a directory with "unable to open database file", which says
        # nothing about ownership; the answer has to name the variable to fix.
        if os.geteuid() == 0:
            self.skipTest("root ignores the read-only directory")
        os.chmod(self.config.data_dir, 0o500)
        self.addCleanup(os.chmod, self.config.data_dir, 0o700)
        with self.assertLogs("promptdb", level="ERROR") as logs:
            self.assertEqual(cli.serve(self.config), 1)
        self.assertTrue(any("not writable" in line for line in logs.output), logs.output)
        self.assertTrue(any("PROMPTDB_UID" in line for line in logs.output), logs.output)


class UnwritableLibraryTests(unittest.TestCase):
    """A library this uid may not write is a configuration problem, not a crash."""

    def setUp(self) -> None:
        self.root = tempfile.TemporaryDirectory(prefix="promptdb-locked-")
        self.addCleanup(self.root.cleanup)
        self.data = Path(self.root.name) / "data"
        self.data.mkdir(mode=0o500)  # Docker leaves a bind mount like this
        self.addCleanup(self.data.chmod, 0o700)

    def test_every_command_stops_with_the_hint(self) -> None:
        if os.geteuid() == 0:
            self.skipTest("root ignores the read-only directory")
        overrides = {
            "PROMPTDB_DATA_DIR": str(self.data),
            "PROMPTDB_BACKUP_DIR": str(Path(self.root.name) / "backups"),
        }
        for command in ("serve", "migrate", "stats", "previews"):
            with self.subTest(command=command):
                with mock.patch.dict(os.environ, overrides), self.assertLogs("promptdb", level="ERROR") as logs:
                    self.assertEqual(cli.main([command]), 1)
                self.assertTrue(any("not writable" in line for line in logs.output), logs.output)
                self.assertTrue(any("PROMPTDB_UID" in line for line in logs.output), logs.output)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
