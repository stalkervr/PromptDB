"""Streaming multipart/form-data parser.

File parts are streamed to a temporary file, so memory stays flat even for large
uploads. The whole request body is always drained, keeping HTTP/1.1 keep-alive safe.
"""

from __future__ import annotations

import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

from ..errors import BadRequest, PayloadTooLarge

_NAME_RE = re.compile(r'(?i)\b(?P<key>name|filename)\s*=\s*"(?P<value>[^"]*)"')
_MAX_HEADER_BYTES = 16 * 1024
_CHUNK = 64 * 1024


@dataclass
class FileField:
    name: str
    filename: str
    content_type: str
    size: int
    path: Path

    def unlink(self) -> None:
        try:
            os.unlink(self.path)
        except OSError:
            pass


class _BoundedReader:
    """Reads exactly `content_length` bytes; `buf` only ever holds unread bytes."""

    def __init__(self, stream, content_length: int):
        self.stream = stream
        self.remaining = max(0, content_length)
        self.buf = bytearray()
        self.eof = False

    def fill(self, minimum: int = _CHUNK) -> None:
        while len(self.buf) < minimum and self._read_some():
            pass

    def _read_some(self) -> bool:
        if self.eof or self.remaining <= 0:
            self.eof = True
            return False
        chunk = self.stream.read(min(_CHUNK, self.remaining))
        if not chunk:
            self.eof = True
            return False
        self.remaining -= len(chunk)
        self.buf.extend(chunk)
        return True

    def find(self, needle: bytes, start: int = 0) -> int:
        while True:
            index = self.buf.find(needle, start)
            if index >= 0:
                return index
            if self.eof:
                return -1
            start = max(0, len(self.buf) - len(needle) + 1)
            self._read_some()

    def find_delimiter(self, terminator: bytes) -> int:
        """Boundary search that ignores lines merely *prefixed* by the boundary."""
        start = 0
        while True:
            index = self.find(terminator, start)
            if index < 0:
                return -1
            self.fill(index + len(terminator) + 2)
            after = bytes(self.buf[index + len(terminator) : index + len(terminator) + 2])
            if after in (b"\r\n", b"--") or (self.eof and len(self.buf) - (index + len(terminator)) <= 2):
                return index
            start = index + 1

    def consume(self, count: int) -> None:
        if count <= 0:
            return
        del self.buf[:count]

    def peek(self, count: int) -> bytes:
        self.fill(count)
        return bytes(self.buf[:count])

    def read_until(self, needle: bytes, limit: int) -> bytes:
        index = self.find(needle)
        if index < 0:
            raise BadRequest("truncated request body")
        if index > limit:
            raise PayloadTooLarge("request field is too large")
        data = bytes(self.buf[:index])
        self.consume(index + len(needle))
        return data

    def drain(self) -> None:
        """Discard the rest of the body so the connection can be reused."""
        self.buf.clear()
        while self._read_some():
            self.buf.clear()


def parse_content_disposition(value: str) -> tuple[str, str | None]:
    name = ""
    filename: str | None = None
    for found in _NAME_RE.finditer(value or ""):
        if found.group("key").lower() == "name":
            name = found.group("value")
        else:
            filename = found.group("value")
    return name, filename


def parse_multipart(
    stream,
    boundary: bytes,
    content_length: int,
    *,
    max_file_bytes: int,
    tmp_dir: Path,
    max_fields: int = 64,
    max_field_bytes: int = 1024 * 1024,
) -> tuple[dict[str, list[str]], list[FileField]]:
    reader = _BoundedReader(stream, content_length)
    delimiter = b"--" + boundary
    terminator = b"\r\n" + delimiter

    index = reader.find(delimiter)
    if index < 0:
        raise BadRequest("malformed multipart body: boundary not found")
    reader.consume(index + len(delimiter))

    fields: dict[str, list[str]] = {}
    files: list[FileField] = []

    try:
        while True:
            # positioned right after a boundary delimiter
            marker = reader.peek(2)
            if marker == b"--":
                reader.consume(2)
                break
            if marker != b"\r\n":
                raise BadRequest("malformed multipart body: bad boundary terminator")
            reader.consume(2)

            headers = _parse_headers(_read_part_headers(reader))
            name, filename = parse_content_disposition(headers.get("content-disposition", ""))
            if not name:
                raise BadRequest("multipart part without a name")

            if filename is None:
                value = _read_bytes_until(reader, terminator, max_field_bytes)
                fields.setdefault(name, []).append(value.decode("utf-8", "replace"))
                if len(fields) > max_fields:
                    raise BadRequest("too many multipart fields")
            else:
                files.append(_read_file_part(reader, name, filename, headers, max_file_bytes, tmp_dir, terminator))

            reader.fill(len(terminator))
            if bytes(reader.buf[: len(terminator)]) != terminator:
                raise BadRequest("malformed multipart body: part not terminated")
            reader.consume(len(terminator))
    finally:
        reader.drain()

    return fields, files


def _read_bytes_until(reader: _BoundedReader, terminator: bytes, limit: int) -> bytes:
    index = reader.find_delimiter(terminator)
    if index < 0:
        raise BadRequest("truncated request body")
    if index > limit:
        raise PayloadTooLarge("request field is too large")
    data = bytes(reader.buf[:index])
    reader.consume(index)
    return data


def _read_part_headers(reader: _BoundedReader) -> str:
    blob = reader.read_until(b"\r\n\r\n", _MAX_HEADER_BYTES)
    try:
        # RFC 7578 sends part headers as UTF-8, which is what makes a filename
        # in any alphabet arrive intact
        return blob.decode("utf-8")
    except UnicodeDecodeError:  # old clients quote raw latin-1 bytes
        return blob.decode("latin-1")


def _parse_headers(blob: str) -> dict[str, str]:
    headers: dict[str, str] = {}
    for line in blob.split("\r\n"):
        if not line or ":" not in line:
            continue
        key, _, value = line.partition(":")
        headers[key.strip().lower()] = value.strip()
    return headers


def _read_file_part(
    reader: _BoundedReader,
    name: str,
    filename: str,
    headers: dict[str, str],
    max_file_bytes: int,
    tmp_dir: Path,
    terminator: bytes,
) -> FileField:
    tmp_dir.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(dir=str(tmp_dir), prefix="upload-", suffix=".part", delete=False)
    total = 0
    try:
        with handle:
            while True:
                index = reader.find_delimiter(terminator)
                if index >= 0:
                    total += _write(handle, bytes(reader.buf[:index]), total, max_file_bytes, name)
                    reader.consume(index)
                    break
                if reader.eof:
                    raise BadRequest("truncated multipart body")
                safe = max(0, len(reader.buf) - (len(terminator) - 1))
                if safe:
                    total += _write(handle, bytes(reader.buf[:safe]), total, max_file_bytes, name)
                    reader.consume(safe)
                reader._read_some()
    except BaseException:
        try:
            os.unlink(handle.name)
        except OSError:
            pass
        raise

    content_type = (headers.get("content-type") or "application/octet-stream").split(";")[0].strip()
    return FileField(name=name, filename=filename, content_type=content_type, size=total, path=Path(handle.name))


def _write(handle, data: bytes, already: int, limit: int, name: str) -> int:
    if not data:
        return 0
    if already + len(data) > limit:
        raise PayloadTooLarge(f"field {name!r} exceeds the allowed upload size")
    handle.write(data)
    return len(data)
