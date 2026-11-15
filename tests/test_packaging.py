# tests/test_packaging.py
import importlib
import re
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).parent.parent


def _pyproject() -> dict:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def test_console_script_declared_and_resolvable():
    target = _pyproject()["project"]["scripts"]["spine"]
    assert target == "spine.cli:main"
    mod_name, func_name = target.split(":")
    func = getattr(importlib.import_module(mod_name), func_name)
    assert callable(func)


def test_build_backend_declared():
    # Without [build-system] uv treats the project as virtual and installs no entry points, so
    # `uv run --extra app spine-app` would find no spine-app.
    build = _pyproject()["build-system"]
    assert build["build-backend"] == "setuptools.build_meta"
    assert "setuptools>=61" in build["requires"]


def test_app_script_and_extra_declared():
    data = _pyproject()
    target = data["project"]["gui-scripts"]["spine-app"]
    # Not also a console script: the two would claim the same file.
    assert "spine-app" not in data["project"].get("scripts", {})
    assert target == "spine_app.launcher:main"
    # The entry point resolves to a function without the app extra, also where it is installed: in
    # a fresh interpreter that cannot import Flask or waitress. So launcher imports them only
    # within main, and the layers below web import without them.
    mod_name, func_name = target.split(":")
    probe = "\n".join([
        "import importlib, sys",
        "sys.modules.update(flask=None, waitress=None)",
        f"assert callable(getattr(importlib.import_module({mod_name!r}), {func_name!r}))",
        "import spine_app.instance",
        "import spine_app.settings",
        "import spine_app.queries.overview",
    ])
    out = subprocess.run([sys.executable, "-c", probe], cwd=ROOT, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    names = {re.match(r"[A-Za-z0-9._-]+", req).group() for req in
             data["project"]["optional-dependencies"]["app"]}
    assert {"flask", "waitress"} <= names
    # The in-loop stop of launcher.serve relies on waitress internals; a major release may move
    # them.
    assert "waitress>=3.0,<4" in data["project"]["optional-dependencies"]["app"]
    patterns = data["tool"]["setuptools"]["package-data"]["spine_app.web"]
    assert {"templates/*.html", "static/*.css"} <= set(patterns)
