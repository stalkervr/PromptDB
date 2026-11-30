"""Application object: configuration, database, services, routes and dispatch."""

from __future__ import annotations

import logging
import threading
from .api import backups as backups_api
from .api import items as items_api
from .api import groups as groups_api
from .api import library as library_api
from .api import tags as tags_api
from .api import system as system_api
from .api import uploads as uploads_api
from .auth import SESSION_COOKIE, Authenticator, SessionStore
from .config import Config
from .db import Database
from .errors import AppError, Forbidden
from .media.storage import MediaStorage
from .media.uploads import UploadStore
from .web.request import Request
from .web.response import Response, error_response
from .web.router import Router
from .web.static import serve_static

log = logging.getLogger("promptdb.app")

CSRF_HEADER = "x-requested-with"
PUBLIC_PATHS = {"/api/health", "/api/session", "/api/login", "/api/logout"}


class Application:
    def __init__(self, config: Config):
        self.config = config
        self.db = Database(config.database_path, config.migrations_dir)
        self.db.migrate()
        self.auth = Authenticator(
            enabled=config.auth_enabled,
            username=config.username,
            password_hash=config.password_hash,
        )
        self.sessions = SessionStore(self.db)
        self.storage = MediaStorage(config)
        self.uploads = UploadStore(config, self.storage)
        self.storage.cleanup_uploads()
        self.backup_lock = threading.Lock()
        self.router = Router()
        system_api.register(self)
        backups_api.register(self)
        uploads_api.register(self)
        items_api.register(self)
        groups_api.register(self)
        library_api.register(self)
        tags_api.register(self)

    def setting_int(self, key: str, fallback: int) -> int:
        raw = self.db.get_setting(key)
        try:
            return int(raw) if raw else fallback
        except (TypeError, ValueError):
            return fallback

    # -------------------------------------------------------------- dispatch
    def handle(self, request: Request) -> Response:
        try:
            return self._dispatch(request)
        except AppError as exc:
            return error_response(exc.code, exc.message, exc.status, exc.headers)
        except Exception:
            log.exception("unhandled error for %s %s", request.method, request.path)
            return error_response("internal_error", "internal server error", 500)

    def _dispatch(self, request: Request) -> Response:
        path = request.path

        if request.method == "OPTIONS":
            return Response(status=204, headers={"Content-Length": "0", "Allow": "GET,HEAD,POST,PATCH,PUT,DELETE,OPTIONS"})

        protected = path.startswith("/api/") or path.startswith("/media/")
        if protected:
            # CSRF guard applies to every API mutation, public endpoints included.
            if request.is_mutating and not request.header(CSRF_HEADER):
                raise Forbidden("missing X-Requested-With header (CSRF protection)")
            if path not in PUBLIC_PATHS:
                self.require_auth(request)
            elif request.method in ("GET", "HEAD", "OPTIONS"):
                request.drain()

        if not (path.startswith("/api/") or path.startswith("/media/")):
            return serve_static(self.config.static_dir, path, if_none_match=request.header("if-none-match"))

        handler, params = self.router.match(request.method, path)
        return handler(self, request, params)

    # ---------------------------------------------------------------- auth gate
    def is_authenticated(self, request: Request) -> bool:
        """True when the request carries valid Basic credentials or a live session cookie."""
        if not self.auth.enabled:
            return True
        if self.auth.check(request.basic_credentials()):
            return True
        return self.sessions.username_for(request.cookies().get(SESSION_COOKIE)) == self.auth.username

    def require_auth(self, request: Request) -> None:
        if self.is_authenticated(request):
            return
        self.auth.authenticate(request.basic_credentials(), realm=self.config.auth_realm)
