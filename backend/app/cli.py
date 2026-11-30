"""Command line interface: serve, migrate, hash-password, stats, previews."""

from __future__ import annotations

import argparse
import getpass
import json
import logging
import signal
import sys

from .app import Application
from .auth import hash_password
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
    hash_cmd = subparsers.add_parser("hash-password", help="print a scrypt hash for PROMPTDB_PASSWORD_HASH")
    hash_cmd.add_argument("--password", help="password to hash (prompted when omitted)")
    derive_cmd = subparsers.add_parser("previews", help="rebuild missing thumbnails and video preview frames")
    derive_cmd.add_argument("--force", action="store_true", help="rebuild derived files that already exist")
    return parser


def main(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    config = Config.from_env()
    setup_logging(config.log_level)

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
    if args.command == "hash-password":
        password = args.password or getpass.getpass("password: ")
        print(hash_password(password))
        return 0
    return 2


def serve(config: Config) -> int:
    from . import backups
    from .web.server import PromptDBServer

    app = Application(config)
    server = PromptDBServer(config.host, config.port, app)
    watchdog = backups.Watchdog(app)
    watchdog.start()
    log = logging.getLogger("promptdb")
    log.info("PromptDB %s listening on http://%s:%s", config.version, config.host, config.port)
    log.info("data dir: %s | auth: %s", config.data_dir, "on" if config.auth_enabled else "off")
    if backups.auto_enabled(app):
        log.info("daily backup: %s to %s, keeping %s", backups.app_time(app), backups.directory(app), backups.keep(app))
    else:
        log.info("daily backup: off (turn it on in Settings)")

    stopping = {"done": False}

    def stop(signum, _frame):
        if stopping["done"]:
            return
        stopping["done"] = True
        log.info("signal %s received, shutting down", signum)
        server.shutdown()

    for signum in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(signum, stop)
        except ValueError:  # not the main thread
            pass

    try:
        server.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        stop(signal.SIGINT, None)
    finally:
        watchdog.stop()
        watchdog.join(timeout=5)
        server.server_close()
        app.db.close()
    return 0
