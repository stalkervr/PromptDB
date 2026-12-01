"""Test helpers.

The dev sandbox has no network at all (even loopback sockets are blocked), so
requests are pushed through the real ``PromptDBHandler`` with in-memory streams.
That exercises request parsing, routing, response framing and keep-alive without
binding a port.
"""

from __future__ import annotations

import base64
import io
import json
import unittest
import tempfile
from pathlib import Path
from typing import Any

from app.app import Application
from app.auth import hash_password
from app.config import Config
from app.web.server import PromptDBHandler


#: variables set for the host (compose, scripts, docs) rather than for the app
HOST_ONLY_VARS = {
    "PROMPTDB_BIND",
    "PROMPTDB_DATA_HOST",
    "PROMPTDB_BACKUP_HOST",
    "PROMPTDB_UID",
    "PROMPTDB_GID",
    "PROMPTDB_CHOWN",
    "PROMPTDB_BACKUP_KEEP",
    "PROMPTDB_PASSWORD",
}


def make_config(root: Path, **overrides) -> Config:
    values: dict[str, Any] = dict(
        data_dir=root / "data",
        originals_dir=root / "data" / "originals",
        thumbnails_dir=root / "data" / "thumbs",
        previews_dir=root / "data" / "previews",
        uploads_dir=root / "data" / "uploads",
        backup_dir=root / "backups",
        migrations_dir=Path(__file__).resolve().parent.parent / "migrations",
        static_dir=root / "web",
        database_path=root / "data" / "library.db",
        host="127.0.0.1",
        port=0,
        public_base_url="",
        max_upload_bytes=5 * 1024 * 1024,
        items_per_page=10,
        thumbnail_max_edge=64,
        auth_enabled=True,
        username="admin",
        password_hash=hash_password("s3cret"),
        auth_realm="PromptDB",
        ffmpeg_path="ffmpeg",
        ffprobe_path="ffprobe",
        log_level="critical",
        version="test",
    )
    values.update(overrides)
    config = Config(**values)
    config.ensure_dirs()
    (root / "web").mkdir(parents=True, exist_ok=True)
    return config


class _FakeServer:
    server_name = "localhost"
    server_port = 80
    server_version = "PromptDB-test"
    sys_version = ""

    def __init__(self, app: Application):
        self.app = app


class Client:
    """Minimal raw-HTTP client driving PromptDBHandler directly."""

    def __init__(self, app: Application, *, credentials: tuple[str, str] | None = ("admin", "s3cret")):
        self.app = app
        self.credentials = credentials

    # ------------------------------------------------------------------ public
    def request(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        body: bytes | None = None,
        auth: tuple[str, str] | None = "keep",
        csrf: bool = True,
    ):
        merged: dict[str, str] = {"Host": "testserver"}
        effective_auth = self.credentials if auth == "keep" else auth
        if effective_auth:
            raw = f"{effective_auth[0]}:{effective_auth[1]}".encode("utf-8")
            merged["Authorization"] = "Basic " + base64.b64encode(raw).decode()
        merged.update(headers or {})
        if method in ("GET", "HEAD", "OPTIONS"):
            merged.pop("X-Requested-With", None)
        elif not csrf:
            merged.pop("X-Requested-With", None)
        elif "X-Requested-With" not in merged:
            merged["X-Requested-With"] = "fetch"
        if body is not None and "Content-Length" not in merged:
            merged["Content-Length"] = str(len(body))
        raw_request = _raw_request(method, path, merged, body)
        status, response_headers, response_body = _exchange(self.app, raw_request)
        return Response(status, response_headers, response_body)

    def get(self, path: str, **kwargs):
        return self.request("GET", path, **kwargs)

    def post(self, path: str, payload: dict | None = None, **kwargs):
        body, headers = _json(payload)
        headers.update(kwargs.pop("headers", {}))
        return self.request("POST", path, headers=headers, body=body, **kwargs)

    def put(self, path: str, payload: dict | None = None, **kwargs):
        body, headers = _json(payload)
        headers.update(kwargs.pop("headers", {}))
        return self.request("PUT", path, headers=headers, body=body, **kwargs)

    def patch(self, path: str, payload: dict | None = None, **kwargs):
        body, headers = _json(payload)
        headers.update(kwargs.pop("headers", {}))
        return self.request("PATCH", path, headers=headers, body=body, **kwargs)

    def delete(self, path: str, **kwargs):
        return self.request("DELETE", path, **kwargs)

    def json(self, method: str, path: str, **kwargs) -> Any:
        response = self.request(method, path, **kwargs)
        return response.json()


class Response:
    def __init__(self, status: int, headers: dict[str, str], body: bytes):
        self.status = status
        self.headers = headers
        self.body = body

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", "replace")

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8")) if self.body else None

    def header(self, name: str) -> str | None:
        for key, value in self.headers.items():
            if key.lower() == name.lower():
                return value
        return None

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<Response {self.status} {self.body[:120]!r}>"


def _json(payload: dict | None) -> tuple[bytes, dict[str, str]]:
    body = json.dumps(payload if payload is not None else {}).encode("utf-8")
    return body, {"Content-Type": "application/json", "X-Requested-With": "fetch"}


def _raw_request(method: str, path: str, headers: dict[str, str], body: bytes | None) -> bytes:
    lines = [f"{method} {path} HTTP/1.1"]
    for name, value in headers.items():
        lines.append(f"{name}: {value}")
    head = "\r\n".join(lines).encode("utf-8") + b"\r\n\r\n"
    return head + (body or b"")


def _exchange(app: Application, raw_request: bytes) -> tuple[int, dict[str, str], bytes]:
    handler = PromptDBHandler.__new__(PromptDBHandler)
    handler.server = _FakeServer(app)
    handler.client_address = ("127.0.0.1", 5555)
    handler.server_name = "localhost"
    handler.server_port = 80
    handler.request_version = "HTTP/1.1"
    handler.close_connection = True
    handler.command = None
    handler.requestline = ""
    handler.rfile = io.BytesIO(raw_request)
    handler.wfile = io.BytesIO()
    handler.handle_one_request()

    raw_response = handler.wfile.getvalue()
    head, _, body = raw_response.partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    status = int(lines[0].split(" ", 2)[1])
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            key, _, value = line.partition(":")
            headers[key.strip()] = value.strip()
    return status, headers, body


class TempStorage:
    """Temp directory helper used by every test."""

    def __init__(self, **config_overrides):
        self._tmp = tempfile.TemporaryDirectory(prefix="promptdb-test-")
        self.root = Path(self._tmp.name)
        self.config = make_config(self.root, **config_overrides)

    def app(self) -> Application:
        return Application(self.config)

    def cleanup(self) -> None:
        self._tmp.cleanup()


class LibraryTestCase(unittest.TestCase):
    """Shared fixtures: temp data dir, running app, authenticated client, item helpers."""

    config_overrides: dict[str, Any] = {}
    #: a library is seeded with Persons / Environment / Style on the home page;
    #: tests that count groups start without them and say so
    default_groups = True

    def setUp(self) -> None:
        self.storage = TempStorage(**self.config_overrides)
        self.app = self.storage.app()
        self.client = Client(self.app)
        if not self.default_groups:
            for row in self.app.db.query("SELECT id FROM groups"):
                self.app.db.execute("DELETE FROM groups WHERE id = ?", (row["id"],))

    def tearDown(self) -> None:
        self.app.db.close()
        self.storage.cleanup()

    def upload(self, payload: bytes, name: str | None = None, mime: str | None = None) -> dict:
        name = name or guess_name(payload)
        mime = mime or ("image/jpeg" if name.endswith((".jpg", ".jpeg")) else "image/png")
        response = self.client.request(
            "POST",
            "/api/uploads",
            headers={"Content-Type": "multipart/form-data; boundary=TestBoundary42"},
            body=multipart_body({}, [("file", name, mime, payload)]),
        )
        assert response.status == 201, response.text
        return response.json()

    def create_item(self, payload: bytes, **fields) -> dict:
        body = {"upload_id": self.upload(payload)["upload_id"], **fields}
        response = self.client.post("/api/items", body)
        assert response.status == 201, response.text
        return response.json()


def guess_name(payload: bytes) -> str:
    return "photo.jpg" if payload[:3] == b"\xff\xd8\xff" else "photo.png"


def multipart_body(fields: dict[str, str], files: list[tuple[str, str, str, bytes]], boundary: str = "TestBoundary42") -> bytes:
    """Build a multipart/form-data body: files are (field, filename, mime, data)."""
    parts: list[bytes] = []
    for name, value in fields.items():
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode("utf-8")
        )
    for field, filename, mime, data in files:
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"; filename=\"{filename}\"\r\n"
            f"Content-Type: {mime}\r\n\r\n".encode("utf-8")
            + data
            + b"\r\n"
        )
    return b"".join(parts) + f"--{boundary}--\r\n".encode("utf-8")


def sample_png(size=(240, 160), color=(30, 90, 200), text: dict[str, str] | None = None) -> bytes:
    import io as _io

    from PIL import Image
    from PIL.PngImagePlugin import PngInfo

    image = Image.new("RGBA", size, color + (255,))
    buffer = _io.BytesIO()
    info = PngInfo()
    for key, value in (text or {}).items():
        info.add_text(key, value)
    image.save(buffer, format="PNG", pnginfo=info)
    return buffer.getvalue()


def sample_jpeg(size=(160, 240)) -> bytes:
    import io as _io

    from PIL import Image

    image = Image.new("RGB", size, (200, 40, 40))
    buffer = _io.BytesIO()
    image.save(buffer, format="JPEG", quality=70)
    return buffer.getvalue()
