"""Response value object plus JSON/text/file helpers."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Callable, Iterable

DEFAULT_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "SAMEORIGIN",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; "
        "style-src 'self'; script-src 'self'; connect-src 'self'; worker-src 'none'; "
        "base-uri 'none'; form-action 'self'; frame-ancestors 'self'"
    ),
}


@dataclass
class Response:
    status: int = 200
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes | Iterable[bytes] | None = None
    # Optional callback invoked after the body has been written (used for cleanup).
    on_finish: Callable[[], None] | None = None

    def with_header(self, name: str, value: str) -> "Response":
        self.headers[name] = value
        return self


def json_response(payload: object, status: int = 200, headers: dict[str, str] | None = None) -> Response:
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    merged = {"Content-Type": "application/json; charset=utf-8", "Content-Length": str(len(body))}
    merged.update(headers or {})
    return Response(status=status, headers=merged, body=body)


def text_response(text: str, status: int = 200, content_type: str = "text/plain; charset=utf-8") -> Response:
    body = text.encode("utf-8")
    return Response(
        status=status,
        headers={"Content-Type": content_type, "Content-Length": str(len(body))},
        body=body,
    )


def no_content() -> Response:
    return Response(status=204, headers={"Content-Length": "0"})


def error_response(code: str, message: str, status: int, headers: dict[str, str] | None = None) -> Response:
    merged = {"Cache-Control": "no-store"}
    merged.update(headers or {})
    return json_response({"error": {"code": code, "message": message}}, status=status, headers=merged)
