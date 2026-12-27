"""The programs of the companion apps (Thalamus, Colliculus) as Spine calls them: where one is, and
how a call of a moment runs without a window."""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path


def find_program(command: str, argv0: str | None = None) -> Path | None:
    """The program `command` (on Windows with .exe): the one in the folder of the running program
    `argv0` (default sys.argv[0]), where uv puts all tools, else the one on PATH (the folder is
    often missing from PATH when the app runs from its bundle); None when it is not installed. The
    folder is the one of `argv0` as called, not of the file a link points to: uv's folder holds
    links into the tools' environments."""
    name = f"{command}.exe" if sys.platform == "win32" else command
    own = Path(sys.argv[0] if argv0 is None else argv0).absolute().parent / name
    if own.is_file():
        return own
    found = shutil.which(command)
    return None if found is None else Path(found)


def no_window() -> dict:
    """Popen's arguments for a call of a moment: on Windows without a console window."""
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
