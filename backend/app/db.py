"""SQLite access layer: connections, pragmas, migrations, tiny query helpers."""

from __future__ import annotations

import logging
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger("promptdb.db")

FTS_PROBE_SQL = "CREATE VIRTUAL TABLE __fts_probe USING fts5(x)"


def split_sql_script(script: str) -> list[str]:
    """Split a .sql migration into statements, keeping trigger bodies intact."""
    statements: list[str] = []
    buffer: list[str] = []
    depth = 0
    quote: str | None = None
    in_line_comment = False
    in_block_comment = False
    index = 0
    length = len(script)

    def word_boundary(start: int, size: int) -> bool:
        before = script[start - 1] if start > 0 else " "
        after = script[start + size] if start + size < length else " "
        return not (before.isalnum() or before == "_") and not (after.isalnum() or after == "_")

    while index < length:
        char = script[index]
        if quote is not None:
            buffer.append(char)
            if char == quote:
                if index + 1 < length and script[index + 1] == quote:
                    buffer.append(script[index + 1])
                    index += 1
                    quote = quote
                else:
                    quote = None
            index += 1
            continue
        if in_line_comment:
            if char == "\n":
                in_line_comment = False
                buffer.append(char)
            index += 1
            continue
        if in_block_comment:
            if char == "*" and index + 1 < length and script[index + 1] == "/":
                in_block_comment = False
                index += 2
            else:
                index += 1
            continue
        if char == "-" and script[index : index + 2] == "--":
            in_line_comment = True
            index += 2
            continue
        if char == "/" and script[index : index + 2] == "/*":
            in_block_comment = True
            index += 2
            continue
        if char in ("'", '"', "`"):
            quote = char
            buffer.append(char)
            index += 1
            continue
        if depth == 0 and char == ";":
            statement = "".join(buffer).strip()
            if statement:
                statements.append(statement)
            buffer = []
            index += 1
            continue
        upper = script[index : index + 5].upper()
        if upper == "BEGIN" and word_boundary(index, 5):
            depth += 1
            buffer.append(script[index : index + 5])
            index += 5
            continue
        upper3 = script[index : index + 3].upper()
        if upper3 == "END" and word_boundary(index, 3):
            depth = max(0, depth - 1)
            buffer.append(script[index : index + 3])
            index += 3
            continue
        buffer.append(char)
        index += 1

    tail = "".join(buffer).strip()
    if tail:
        statements.append(tail)
    return statements



def now_iso() -> str:
    """Uniform, lexicographically sortable UTC timestamps.

    Milliseconds matter: a bulk import creates many rows inside one second, and
    both the "newest first" sort and the ``?v=`` thumbnail cache key rely on
    these values being distinct.
    """
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Database:
    """One SQLite file, one connection per worker thread (WAL mode)."""

    def __init__(self, path: Path, migrations_dir: Path):
        self.path = Path(path)
        self.migrations_dir = Path(migrations_dir)
        self._local = threading.local()
        self._connections: list[sqlite3.Connection] = []
        self._lock = threading.Lock()
        self._fts_enabled: bool | None = None

    # ---------------------------------------------------------------- connect
    @property
    def connection(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = self._open()
            self._local.conn = conn
            with self._lock:
                self._connections.append(conn)
        return conn

    def _open(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.path), timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 30000")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA temp_store = MEMORY")
        conn.execute("PRAGMA cache_size = -20000")
        return conn

    def reopen(self) -> None:
        """Close every thread's handle so the next query opens a fresh database.

        Used after a restore replaced the file underneath the running server.
        """
        self.close()
        self._fts_enabled = None

    def close(self) -> None:
        with self._lock:
            for conn in self._connections:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
            self._connections.clear()
        self._local = threading.local()

    # ------------------------------------------------------------- migrations
    def migrate(self) -> list[str]:
        conn = self.connection
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                name        TEXT PRIMARY KEY,
                applied_at  TEXT NOT NULL
            )
            """
        )
        applied = {row["name"] for row in conn.execute("SELECT name FROM schema_migrations")}
        done: list[str] = []
        for migration in sorted(self.migrations_dir.glob("*.sql")):
            name = migration.name
            if name in applied:
                continue
            statements = split_sql_script(migration.read_text(encoding="utf-8"))
            try:
                with self.transaction():
                    for statement in statements:
                        conn.execute(statement)
            except sqlite3.OperationalError as exc:
                if not self._is_missing_module(exc):
                    raise
                # Optional feature (e.g. fts5 not compiled in): remember and continue,
                # search falls back to LIKE queries.
                log.warning("migration %s skipped: %s", name, exc)
                self._fts_enabled = False
            with self.transaction():
                conn.execute(
                    "INSERT INTO schema_migrations (name, applied_at) VALUES (?, ?)", (name, now_iso())
                )
            done.append(name)
        if done:
            log.info("applied migrations: %s", ", ".join(done))
        return done

    @staticmethod
    def _is_missing_module(exc: sqlite3.OperationalError) -> bool:
        return "no such module" in str(exc).lower()

    def fts_enabled(self) -> bool:
        if self._fts_enabled is None:
            conn = self.connection
            try:
                conn.execute("DROP TABLE IF EXISTS __fts_probe")
                conn.execute(FTS_PROBE_SQL)
                conn.execute("DROP TABLE __fts_probe")
                self._fts_enabled = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'media_search'"
                ).fetchone() is not None
            except sqlite3.OperationalError:
                self._fts_enabled = False
        return self._fts_enabled

    # ---------------------------------------------------------------- helpers
    @contextmanager
    def transaction(self):
        conn = self.connection
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")

    def query(self, sql: str, params: tuple | dict = ()) -> list[sqlite3.Row]:
        return self.connection.execute(sql, params).fetchall()

    def query_one(self, sql: str, params: tuple | dict = ()) -> sqlite3.Row | None:
        return self.connection.execute(sql, params).fetchone()

    def execute(self, sql: str, params: tuple | dict = ()) -> sqlite3.Cursor:
        return self.connection.execute(sql, params)

    def insert(self, sql: str, params: tuple | dict = ()) -> int:
        """Execute an INSERT and return the new rowid."""
        return self.connection.execute(sql, params).lastrowid

    # --------------------------------------------------------------- settings
    def get_setting(self, key: str, default: str | None = None) -> str | None:
        return self._get_value("app_settings", key, default)

    def set_setting(self, key: str, value: str) -> None:
        self._put_value("app_settings", key, value)

    def all_settings(self) -> dict[str, str]:
        return self._all_values("app_settings")

    # ----------------------------------------------------------------- config
    def get_config(self, key: str, default: str | None = None) -> str | None:
        return self._get_value("app_config", key, default)

    def set_config(self, key: str, value: str) -> None:
        self._put_value("app_config", key, value)

    def all_config(self) -> dict[str, str]:
        return self._all_values("app_config")

    # ``app_settings`` (preferences) and ``app_config`` (instance settings chosen in
    # the first-run window) are the same shape, so one pair of helpers covers both.
    def _get_value(self, table: str, key: str, default: str | None) -> str | None:
        row = self.query_one(f"SELECT value FROM {table} WHERE key = ?", (key,))
        return row["value"] if row else default

    def _put_value(self, table: str, key: str, value: str) -> None:
        self.execute(
            f"""
            INSERT INTO {table} (key, value, updated_at) VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
            """,
            (key, value, now_iso()),
        )

    def _all_values(self, table: str) -> dict[str, str]:
        return {row["key"]: row["value"] for row in self.query(f"SELECT key, value FROM {table}")}
