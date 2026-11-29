"""Tiny regex based router."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable

from ..errors import MethodNotAllowed, NotFound

_PATTERN_PART = re.compile(r"^\{(?P<name>[a-zA-Z_][a-zA-Z0-9_]*)\}$")


@dataclass
class Route:
    method: str
    regex: re.Pattern[str]
    handler: Callable


class Router:
    def __init__(self) -> None:
        self.routes: list[Route] = []

    def add(self, method: str, path: str, handler: Callable) -> None:
        parts = []
        for segment in path.strip("/").split("/"):
            match = _PATTERN_PART.match(segment)
            if match:
                parts.append(f"(?P<{match.group('name')}>[^/]+)")
            else:
                parts.append(re.escape(segment))
        regex = re.compile("^/" + "/".join(parts) + "/?$")
        self.routes.append(Route(method=method.upper(), regex=regex, handler=handler))

    def match(self, method: str, path: str) -> tuple[Callable, dict[str, str]]:
        allowed: set[str] = set()
        for route in self.routes:
            found = route.regex.match(path)
            if not found:
                continue
            if route.method != method.upper():
                allowed.add(route.method)
                continue
            return route.handler, found.groupdict()
        if allowed:
            methods = ", ".join(sorted(allowed))
            raise MethodNotAllowed(f"{method} is not allowed for {path}", headers={"Allow": methods})
        raise NotFound(f"no route for {path}")
