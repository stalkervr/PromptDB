"""Request object: query parsing, JSON body, raw body and multipart access."""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, unquote

from ..errors import BadRequest, PayloadTooLarge, Unauthorized
from .multipart import FileField, parse_multipart

_MAX_JSON_BYTES = 512 * 1024
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


@dataclass
class Request:
    method: str
    path: str
    raw_query: str
    headers: dict[str, str]
    stream: Any
    content_length: int
    remote_addr: str
    body_consumed: bool = False
    _query: dict[str, list[str]] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        self._query = parse_qs(self.raw_query, keep_blank_values=True)

    # ------------------------------------------------------------------ query
    def query(self, name: str, default: str | None = None) -> str | None:
        values = self._query.get(name)
        return values[0] if values else default

    def query_list(self, name: str) -> list[str]:
        values: list[str] = []
        for raw in self._query.get(name, []):
            values.extend(part for part in raw.split(",") if part.strip())
        return values

    # ----------------------------------------------------------------- cookies
    def cookies(self) -> dict[str, str]:
        raw = self.headers.get("cookie", "")
        if not raw:
            return {}
        parsed: dict[str, str] = {}
        for chunk in raw.split(";"):
            name, separator, value = chunk.partition("=")
            if separator:
                parsed[name.strip()] = unquote(value.strip())
        return parsed

    def int_query(self, name: str, default: int, *, minimum: int, maximum: int) -> int:
        raw = self.query(name)
        if raw is None or raw == "":
            return default
        try:
            value = int(raw)
        except ValueError:
            raise BadRequest(f"{name} must be an integer") from None
        if value < minimum or value > maximum:
            raise BadRequest(f"{name} must be between {minimum} and {maximum}")
        return value

    @property
    def is_mutating(self) -> bool:
        return self.method not in SAFE_METHODS

    @property
    def content_type(self) -> str:
        return self.headers.get("content-type", "").split(";")[0].strip().lower()

    def header(self, name: str, default: str | None = None) -> str | None:
        return self.headers.get(name.lower(), default)

    # ------------------------------------------------------------- credentials
    def basic_credentials(self) -> tuple[str, str] | None:
        value = self.headers.get("authorization", "")
        if not value.lower().startswith("basic "):
            return None
        try:
            decoded = base64.b64decode(value[6:].strip(), validate=True).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            raise Unauthorized("malformed Authorization header") from None
        user, _, password = decoded.partition(":")
        return user, password

    # ------------------------------------------------------------------- bodies
    def _read_body(self, limit: int) -> bytes:
        if self.body_consumed:
            raise BadRequest("request body already consumed")
        if self.content_length > limit:
            raise PayloadTooLarge("request body is too large")
        data = self.stream.read(self.content_length) if self.content_length else b""
        self.body_consumed = True
        return data

    def json(self) -> dict:
        if self.content_length == 0:
            return {}
        if self.content_type not in ("application/json", "text/json"):
            raise BadRequest("expected Content-Type: application/json")
        raw = self._read_body(_MAX_JSON_BYTES)
        if not raw.strip():
            return {}
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise BadRequest(f"invalid JSON body: {exc}") from None
        if not isinstance(payload, dict):
            raise BadRequest("JSON body must be an object")
        return payload

    def raw_body(self, limit: int) -> bytes:
        return self._read_body(limit)

    def multipart(self, *, max_file_bytes: int, tmp_dir) -> tuple[dict[str, list[str]], list[FileField]]:
        boundary = _boundary_from_header(self.headers.get("content-type", ""))
        if not boundary:
            raise BadRequest("multipart/form-data request without a boundary")
        if self.content_length <= 0:
            raise BadRequest("multipart requests require Content-Length")
        self.body_consumed = True
        return parse_multipart(self.stream, boundary, self.content_length, max_file_bytes=max_file_bytes, tmp_dir=tmp_dir)

    def drain(self) -> None:
        """Consume whatever is left of the body so keep-alive stays correct."""
        if self.body_consumed:
            return
        remaining = max(0, self.content_length)
        while remaining > 0:
            chunk = self.stream.read(min(65536, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
        self.body_consumed = True


def _boundary_from_header(content_type: str) -> bytes | None:
    for part in content_type.split(";")[1:]:
        key, _, value = part.strip().partition("=")
        if key.lower() == "boundary":
            value = value.strip().strip('"')
            return unquote(value).encode("latin-1")
    return None
