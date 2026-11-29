"""Threaded HTTP/1.1 server built on the standard library."""

from __future__ import annotations

import logging
import socket
import socketserver
import time
from http.server import BaseHTTPRequestHandler
from urllib.parse import urlsplit

from ..errors import AppError
from .request import Request
from .response import DEFAULT_HEADERS, Response, error_response

log = logging.getLogger("promptdb.http")

PROTECTED_PREFIXES = ("/api/", "/media/")
PUBLIC_PATHS = {"/api/health", "/api/session"}
CSRF_HEADER = "x-requested-with"


class PromptDBHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "PromptDB"
    sys_version = ""
    timeout = 90

    # --------------------------------------------------------------- dispatch
    def do_GET(self) -> None:
        self._process("GET")

    def do_HEAD(self) -> None:
        self._process("HEAD")

    def do_POST(self) -> None:
        self._process("POST")

    def do_PUT(self) -> None:
        self._process("PUT")

    def do_PATCH(self) -> None:
        self._process("PATCH")

    def do_DELETE(self) -> None:
        self._process("DELETE")

    def do_OPTIONS(self) -> None:
        self._process("OPTIONS")

    def _process(self, method: str) -> None:
        split = urlsplit(self.path)
        headers = {(key.lower()): value for key, value in self.headers.items()}
        request = Request(
            method=method,
            path=split.path,
            raw_query=split.query,
            headers=headers,
            stream=self.rfile,
            content_length=int(headers.get("content-length") or 0),
            remote_addr=self.client_address[0] if self.client_address else "-",
        )
        started = time.monotonic()
        try:
            response = self.server.app.handle(request)
        except AppError as exc:
            response = error_response(exc.code, exc.message, exc.status, exc.headers)
        except BrokenPipeError:
            log.info("%s %s -> client disconnected", method, request.path)
            self.close_connection = True
            return
        except Exception:  # pragma: no cover - defensive safety net
            log.exception("unhandled error while serving %s %s", method, request.path)
            response = error_response("internal_error", "internal server error", 500)
        finally:
            try:
                request.drain()
            except Exception:  # pragma: no cover
                self.close_connection = True

        try:
            self._send(response, include_body=method != "HEAD")
        except BrokenPipeError:
            self.close_connection = True
        finally:
            if response.on_finish:
                try:
                    response.on_finish()
                except Exception:  # pragma: no cover
                    log.exception("post-response cleanup failed")
            close_body = getattr(response.body, "close", None)
            if close_body is not None:
                # HEAD/304 responses never iterate the body: close the open file handle.
                close_body()
            log.info(
                "%s %s%s -> %s (%.1f ms)",
                method,
                request.path,
                f"?{request.raw_query}" if request.raw_query else "",
                response.status,
                (time.monotonic() - started) * 1000,
            )

    # ------------------------------------------------------------------ output
    def _send(self, response: Response, *, include_body: bool) -> None:
        self.send_response_only(response.status)
        sent_headers = set()
        for name, value in DEFAULT_HEADERS.items():
            if name.lower() not in {key.lower() for key in response.headers}:
                self.send_header(name, value)
        for name, value in response.headers.items():
            self.send_header(name, value)
            sent_headers.add(name.lower())
        if "content-length" not in sent_headers and response.status not in (204, 304):
            self.send_header("Content-Length", "0")
        self.end_headers()
        if not include_body or response.status in (204, 304):
            return
        body = response.body
        if body is None:
            return
        if isinstance(body, (bytes, bytearray)):
            self.wfile.write(bytes(body))
            return
        for chunk in body:
            if chunk:
                self.wfile.write(chunk)

    def log_message(self, format: str, *args) -> None:  # noqa: A002 - stdlib signature
        log.debug("%s - %s", self.address_string(), format % args)


class PromptDBServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, host: str, port: int, app):
        self.app = app
        self.address_family = socket.AF_INET6 if ":" in host else socket.AF_INET
        super().__init__((host, port), PromptDBHandler)
