"""Command line interface: serve, migrate, stats, previews, reset-password."""

from __future__ import annotations

import argparse
import getpass
import json
import logging
import os
import signal
import sys
from . import setup
from .app import Application
from .config import Config
from .db import Database

LOG_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"


def setup_logging(level: str) -> None:
    logging.basicConfig(level=getattr(logging, level.upper(), logging.INFO), format=LOG_FORMAT, stream=sys.stderr)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="promptdb", description="Self-hosted AI prompt library")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("serve", help="run the HTTP server")
    subparsers.add_parser("migrate", help="apply database migrations")
    subparsers.add_parser("stats", help="print library counters")
    reset_cmd = subparsers.add_parser("reset-password", help="set a new login password for the instance")
    reset_cmd.add_argument("--username", help="name to store with it (the current one when omitted)")
    reset_cmd.add_argument("--password", help="new password (prompted when omitted)")
    derive_cmd = subparsers.add_parser("previews", help="rebuild missing thumbnails and video preview frames")
    derive_cmd.add_argument("--force", action="store_true", help="rebuild derived files that already exist")
    return parser


def main(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    # The environment only points at a library; setup_config() follows the record of a
    # folder the first-run window picked, so every command opens the same one.
    config = setup.startup_config()
    setup_logging(config.log_level)
    log = logging.getLogger("promptdb")

    # Every subcommand opens the library, and ensure_dirs() only reports a directory this
    # uid may not write instead of raising about it. Checking once here is what keeps
    # `stats`, `previews` or `migrate` from dying inside SQLite, as serve() used to.
    if not writable(config, log):
        return 1

    if args.command == "serve":
        return serve(config)
    if args.command == "migrate":
        db = Database(config.database_path, config.migrations_dir)
        applied = db.migrate()
        print("applied:", ", ".join(applied) if applied else "nothing (already up to date)")
        print("fts5:", "enabled" if db.fts_enabled() else "unavailable (LIKE search fallback)")
        db.close()
        return 0
    if args.command == "stats":
        app = Application(config)
        from .api.system import stats as stats_handler

        payload = stats_handler(app, None, None)
        print(json.dumps(json.loads(payload.body.decode("utf-8")), indent=2))
        app.db.close()
        return 0
    if args.command == "previews":
        from .media import derive

        app = Application(config)
        try:
            report = derive.regenerate(app, force=args.force)
            print(report.as_text())
            if report.skipped:
                print(derive.missing_tool_hint())
        finally:
            app.db.close()
        return 0
    if args.command == "reset-password":
        # The browser window is the normal way in; this is the way back when the
        # password is forgotten, or for an instance nobody has opened yet.
        app = Application(config)
        try:
            username = args.username or app.accounts.username() or config.username
            password = args.password or getpass.getpass("new password: ")
            app.accounts.store(username, password=password)
            print(f"login is now {username!r}; sign out elsewhere to use it")
        finally:
            app.db.close()
        return 0
    return 2


def serve(config: Config) -> int:
    from . import backups
    from .web.server import PromptDBServer

    log = logging.getLogger("promptdb")
    if not writable(config, log):
        return 1
    app = Application(config)
    host, port = setup.listen(app)
    server = PromptDBServer(host, port, app)

    if app.setup_required:
        log.info("this instance has not been configured yet — open http://%s:%s to set it up", host, port)

    watchdog = backups.Watchdog(app)
    watchdog.start()
    log.info("PromptDB %s listening on http://%s:%s", config.version, host, port)
    log.info("data dir: %s | auth: %s", config.data_dir, "on" if app.auth.enabled else "off")
    if backups.auto_enabled(app):
        log.info("daily backup: %s to %s, keeping %s", backups.app_time(app), backups.directory(app), backups.keep(app))
    else:
        log.info("daily backup: off (turn it on in Settings)")

    install_signal_handlers(log)

    try:
        server.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        pass  # install_signal_handlers() already said which signal arrived
    finally:
        try:
            # A second Ctrl+C now ends the process at once, should a step below
            # ever block: the decision to stop has already been taken.
            signal.signal(signal.SIGINT, signal.SIG_DFL)
        except ValueError:  # not the main thread
            pass
        watchdog.stop()
        watchdog.join(timeout=5)
        server.server_close()
        app.db.close()
    log.info("stopped")
    return 0


def writable(config: Config, log: logging.Logger) -> bool:
    """Say what is wrong before SQLite answers with ``unable to open database file``.

    The usual cause is a bind mount: Docker creates a missing host folder as root, or the
    container runs as a uid that does not own it. Both are fixed by one command on the host
    or by the two mounted folders of ``docker-compose.yml``. The process cannot see the host
    path from inside, so the message names both fixes and the uid that is asking.
    """
    if os.access(config.data_dir, os.W_OK):
        return True
    log.error("the data directory %s is not writable by uid %s", config.data_dir, os.getuid())
    log.error("in Docker that is the host folder mounted here — on the host: sudo chown -R %s:%s <data folder>", os.getuid(), os.getgid())
    log.error(
        "or run the container as the owner of that folder: PROMPTDB_UID=%s PROMPTDB_GID=%s (`make perms` does both for a checkout started with make)",
        os.getuid(),
        os.getgid(),
    )
    return False


def install_signal_handlers(log: logging.Logger) -> None:
    """Make Ctrl+C and ``kill`` end the process rather than hang it.

    ``socketserver`` requires ``shutdown()`` to be called from a thread *other*
    than the one inside ``serve_forever()``: called from a signal handler it waits
    for the poll loop to finish, while that loop is exactly what is blocked — the
    process then sits there until the terminal window is closed. Raising out of the
    handler stops the loop the way a terminal application is expected to, and every
    resource is released once, in ``serve()``.
    """

    def stop(signum, _frame):
        log.info("signal %s received, shutting down", signum)
        raise KeyboardInterrupt

    for signum in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(signum, stop)
        except ValueError:  # not the main thread: the caller owns the signals
            pass
