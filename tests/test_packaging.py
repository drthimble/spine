# tests/test_packaging.py
import importlib
import re
import shutil
import subprocess
import sys
import tomllib
import zipfile
from fnmatch import fnmatch
from pathlib import Path

import pytest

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
        "import spine_app.app_table",
        "import spine_app.queries.overview",
    ])
    out = subprocess.run([sys.executable, "-c", probe], cwd=ROOT, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    names = {re.match(r"[A-Za-z0-9._-]+", req).group() for req in
             data["project"]["optional-dependencies"]["app"]}
    assert {"flask", "waitress", "tomlkit"} <= names
    # The in-loop stop of launcher.serve relies on waitress internals; a major release may move
    # them.
    assert "waitress>=3.0,<4" in data["project"]["optional-dependencies"]["app"]
    patterns = data["tool"]["setuptools"]["package-data"]["spine_app.web"]
    assert {"templates/*.html", "static/*.css", "static/*.js", "static/*.svg",
            "static/*.ico"} <= set(patterns)


def test_every_language_pack_file_is_package_data():
    from spine.wiki.language import SHIPPED_LANGUAGES
    patterns = _pyproject()["tool"]["setuptools"]["package-data"]["spine.wiki"]
    files = [file for file in (ROOT / "spine" / "wiki" / "lang").rglob("*") if file.is_file()]
    assert files and SHIPPED_LANGUAGES == ROOT / "spine" / "wiki" / "lang"
    for file in files:
        rel = file.relative_to(ROOT / "spine" / "wiki").as_posix()
        assert any(fnmatch(rel, pattern) for pattern in patterns), rel


def _build_dependency_not_cached(stderr: str) -> bool:
    """Whether a failed `uv build --offline` failed for a build dependency missing from uv's
    cache (it says so: "… was not found in the cache …", "… the network was disabled …"), not
    for the project itself."""
    return "not found in the cache" in stderr or "network was disabled" in stderr


@pytest.mark.skipif(shutil.which("uv") is None, reason="builds the wheel with uv")
def test_wheel_ships_the_app_files(tmp_path):
    # Built from a copy of the sources, so the build leaves nothing in the repository (build/,
    # *.egg-info); --offline: uv takes setuptools from its cache.
    src = tmp_path / "src"
    src.mkdir()
    shutil.copy(ROOT / "pyproject.toml", src)
    for package in ("spine", "spine_app"):
        shutil.copytree(ROOT / package, src / package,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    out = subprocess.run(["uv", "build", "--wheel", "--offline",
                          "--out-dir", str(tmp_path / "dist"), str(src)],
                         capture_output=True, text=True)
    if out.returncode != 0 and _build_dependency_not_cached(out.stderr):
        pytest.skip("uv's cache lacks a build dependency (setuptools) for an offline build")
    assert out.returncode == 0, out.stderr
    [wheel] = (tmp_path / "dist").glob("*.whl")
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
    assert {"spine_app/web/static/htmx.min.js", "spine_app/web/static/app.css",
            "spine_app/web/static/app.js", "spine_app/web/static/spine-logo.svg",
            "spine_app/web/static/spine.ico", "spine_app/web/templates/_run.html", "spine_app/web/templates/quit_running.html",
            "spine_app/web/templates/overview.html", "spine/enrich/thinking_off.json",
            "spine/wiki/lang/de/pack.toml", "spine/wiki/lang/en/year.md"} <= names


def test_a_missing_build_dependency_is_told_apart_from_a_build_error():
    # uv's words when setuptools is not in its cache (uv 0.13); any other failure is an error.
    uncached = ("  × Failed to resolve requirements from `build-system.requires`\n"
                "  ╰─▶ Because setuptools was not found in the cache and you require "
                "setuptools>=61, we can conclude that your requirements are unsatisfiable.\n\n"
                "      hint: Packages were unavailable because the network was disabled. When "
                "the network is disabled, registry packages may only be read from the cache.\n")
    assert _build_dependency_not_cached(uncached)
    assert not _build_dependency_not_cached("error: Failed to build `spine`: invalid "
                                            "pyproject.toml\n")
