"""Application object: configuration, database, services, routes and dispatch."""

from __future__ import annotations

import logging
from .api import items as items_api
from .api import groups as groups_api
from .api import tags as tags_api
from .api import system as system_api
from .api import uploads as uploads_api
from .auth import Authenticator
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
PUBLIC_PATHS = {"/api/health", "/api/session"}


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
        self.storage = MediaStorage(config)
        self.uploads = UploadStore(config, self.storage)
        self.storage.cleanup_uploads()
        self.router = Router()
        system_api.register(self)
        uploads_api.register(self)
        items_api.register(self)
        groups_api.register(self)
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
        if protected and path not in PUBLIC_PATHS:
            self.auth.authenticate(request.basic_credentials(), realm=self.config.auth_realm)
            if request.is_mutating and not request.header(CSRF_HEADER):
                raise Forbidden("missing X-Requested-With header (CSRF protection)")
        elif path.startswith("/api/"):
            request.drain()

        if not (path.startswith("/api/") or path.startswith("/media/")):
            return serve_static(self.config.static_dir, path, if_none_match=request.header("if-none-match"))

        handler, params = self.router.match(request.method, path)
        return handler(self, request, params)
