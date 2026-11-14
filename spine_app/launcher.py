# spine_app/launcher.py
"""The start of the app (spine-app). A placeholder until the launcher is built: the entry point
already resolves, and it imports nothing beyond the standard library."""
from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    """Say on stderr that the launcher is not built yet; exit code 2."""
    print("spine-app: not built yet", file=sys.stderr)
    return 2
