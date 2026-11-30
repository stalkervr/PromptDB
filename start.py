#!/usr/bin/env python3
"""Start PromptDB from the repository root: python start.py [command].

The backend package lives in ``backend/``, so this file puts it on ``sys.path`` —
the job ``PYTHONPATH=backend`` used to do by hand — and hands the arguments to the
command line interface. Without arguments it runs the HTTP server:

    python start.py                 # serve on http://0.0.0.0:8765
    python start.py stats           # library counters
    python start.py --help          # the whole command list

The process changes into the repository root first, because the default paths
(``./data``, ``./backups``, the frontend in ``./web``) are relative to it; running
``python /elsewhere/PromptDB/start.py`` therefore still opens the same library.
Ctrl+C (or SIGTERM) stops the server cleanly.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT / "backend"))

from app.cli import main  # noqa: E402 - only importable after the path above


def command_line(argv: list[str]) -> list[str]:
    """A bare ``start.py`` serves the library; anything else is a subcommand."""
    return argv or ["serve"]


if __name__ == "__main__":
    raise SystemExit(main(command_line(sys.argv[1:])))
