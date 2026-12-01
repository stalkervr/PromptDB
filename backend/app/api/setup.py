"""The first-run window's two endpoints (spec §14).

Both are public on purpose: there is nothing to authenticate against until the window
has been answered. Everything else stays closed until then, and the window closes
itself — once the instance has a user, ``POST /api/setup`` refuses and the settings
belong to the Settings page.
"""

from __future__ import annotations

from .. import __version__, setup
from ..errors import Conflict
from ..web.response import Response, json_response


def register(app) -> None:
    app.router.add("GET", "/api/setup", status)
    app.router.add("POST", "/api/setup", submit)


def status(app, request, params) -> Response:
    return json_response(
        {
            "setup_required": app.setup_required,
            "version": __version__,
            "suggestions": setup.suggestions(app) if app.setup_required else None,
        }
    )


def submit(app, request, params) -> Response:
    if not app.setup_required:
        raise Conflict("this instance is already configured — change these values in Settings")
    return json_response(setup.apply(app, request.json() or {}))
