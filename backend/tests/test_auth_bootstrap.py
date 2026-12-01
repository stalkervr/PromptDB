"""What the server does about credentials when nobody configured any.

The first `docker compose up` used to print a random password that stopped working
as soon as the container was recreated, which pushed people into generating a scrypt
hash by hand before the app would run at all. These checks pin the quiet path: no
.env, no hash, and a login that still works after a restart.
"""

from __future__ import annotations

import os
import re
import tempfile
import unittest
from pathlib import Path

from app.auth import PASSWORD_FILE, Authenticator, hash_password, resolve_password_hash, verify_password


class PasswordResolutionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="promptdb-bootstrap-")
        self.data_dir = Path(self._tmp.name) / "data"
        self.data_dir.mkdir()
        self.addCleanup(self._tmp.cleanup)

    def resolve(self, **overrides) -> str:
        values = dict(enabled=True, data_dir=self.data_dir, username="admin", password="", password_hash="")
        values.update(overrides)
        return resolve_password_hash(**values)

    def test_an_explicit_hash_is_used_as_is(self) -> None:
        stored = hash_password("configured")
        self.assertEqual(self.resolve(password_hash=stored), stored)
        self.assertFalse((self.data_dir / PASSWORD_FILE).exists(), "a configured instance invents nothing")

    def test_a_plain_password_from_the_environment_is_hashed(self) -> None:
        resolved = self.resolve(password="hunter2 hunter2")
        self.assertTrue(verify_password("hunter2 hunter2", resolved))
        self.assertFalse(verify_password("wrong", resolved))
        self.assertFalse((self.data_dir / PASSWORD_FILE).exists())

    def test_the_generated_password_is_written_to_the_data_directory(self) -> None:
        with self.assertLogs("promptdb.auth", level="WARNING") as logs:
            resolved = self.resolve()
        path = self.data_dir / PASSWORD_FILE
        self.assertTrue(path.is_file())
        secret = path.read_text(encoding="utf-8").strip()
        self.assertTrue(secret)
        self.assertTrue(verify_password(secret, resolved))
        self.assertEqual(path.stat().st_mode & 0o777, 0o600, "a password file must not be world readable")
        self.assertTrue(any(secret in line for line in logs.output), "the log has to show the password")

    def test_a_restart_keeps_the_same_password(self) -> None:
        with self.assertLogs("promptdb.auth", level="WARNING"):
            first = self.resolve()
        again = self.resolve()
        # The hash is salted, so only the password behind it is stable across restarts.
        secret = (self.data_dir / PASSWORD_FILE).read_text(encoding="utf-8").strip()
        self.assertTrue(verify_password(secret, first))
        self.assertTrue(verify_password(secret, again))
        self.assertEqual(len(list(self.data_dir.glob(PASSWORD_FILE))), 1)

    def test_an_empty_password_file_is_treated_as_the_first_start(self) -> None:
        (self.data_dir / PASSWORD_FILE).write_text("  \n", encoding="utf-8")
        with self.assertLogs("promptdb.auth", level="WARNING"):
            resolved = self.resolve()
        self.assertTrue(verify_password((self.data_dir / PASSWORD_FILE).read_text(encoding="utf-8").strip(), resolved))

    def test_auth_disabled_invents_nothing(self) -> None:
        self.assertEqual(self.resolve(enabled=False), "")
        self.assertFalse((self.data_dir / PASSWORD_FILE).exists())

    def test_the_unwritable_data_directory_does_not_lose_the_password(self) -> None:
        # The password is useless if the file cannot be written, so it still has to be
        # generated and logged rather than the start failing over a chmod.
        if os.geteuid() == 0:
            self.skipTest("root ignores the read-only directory")
        os.chmod(self.data_dir, 0o500)
        self.addCleanup(os.chmod, self.data_dir, 0o700)
        with self.assertLogs("promptdb.auth", level="WARNING") as logs:
            resolved = self.resolve()
        self.assertTrue(any("only exists in the log" in line for line in logs.output))
        shown = re.search(r"generated one for user 'admin': (\S+)", "\n".join(logs.output))
        self.assertIsNotNone(shown, logs.output)
        self.assertTrue(verify_password(shown.group(1), resolved))

    def test_the_server_logs_in_with_the_resolved_password(self) -> None:
        with self.assertLogs("promptdb.auth", level="WARNING"):
            resolved = self.resolve()
        auth = Authenticator(enabled=True, username="admin", password_hash=resolved)
        secret = (self.data_dir / PASSWORD_FILE).read_text(encoding="utf-8").strip()
        self.assertTrue(auth.check(("admin", secret)))
        self.assertFalse(auth.check(("admin", secret + "x")))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
