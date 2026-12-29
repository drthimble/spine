# tests/test_packaging.py
import importlib
import re
import shutil
import subprocess
import sys
import tomllib
import zipfile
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
    assert build["build-backend"] == "hatchling.build"
    assert "hatchling>=1.27" in build["requires"]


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
    out = subprocess.run([sys.executable, "-c", probe], cwd=ROOT, capture_output=True, text=True,
                         check=False)
    assert out.returncode == 0, out.stderr
    names = {re.match(r"[A-Za-z0-9._-]+", req).group() for req in
             data["project"]["optional-dependencies"]["app"]}
    assert {"flask", "waitress", "tomlkit"} <= names
    # The in-loop stop of launcher.serve relies on waitress internals; a major release may move
    # them.
    assert "waitress>=3.0,<4" in data["project"]["optional-dependencies"]["app"]


def test_the_language_packs_ship_from_the_package():
    from spine.wiki.language import SHIPPED_LANGUAGES
    assert SHIPPED_LANGUAGES == ROOT / "spine" / "wiki" / "lang"


def _build_dependency_not_cached(stderr: str) -> bool:
    """Whether a failed `uv build --offline` failed for a build dependency missing from uv's
    cache (it says so: "… was not found in the cache …", "… the network was disabled …"), not
    for the project itself."""
    return "not found in the cache" in stderr or "network was disabled" in stderr


@pytest.mark.skipif(shutil.which("uv") is None, reason="builds the wheel with uv")
def test_wheel_ships_every_file_of_the_packages(tmp_path):
    # Built from a copy of the sources, so the build leaves nothing in the repository; --offline:
    # uv takes hatchling from its cache.
    src = tmp_path / "src"
    src.mkdir()
    for name in ("pyproject.toml", "README.md", "LICENSE", "NOTICE", ".gitignore"):
        shutil.copy(ROOT / name, src)
    for package in ("spine", "spine_app"):
        shutil.copytree(ROOT / package, src / package,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    out = subprocess.run(["uv", "build", "--wheel", "--offline",
                          "--out-dir", str(tmp_path / "dist"), str(src)],
                         capture_output=True, check=False, text=True)
    if out.returncode != 0 and _build_dependency_not_cached(out.stderr):
        pytest.skip("uv's cache lacks a build dependency (hatchling) for an offline build")
    assert out.returncode == 0, out.stderr
    [wheel] = (tmp_path / "dist").glob("*.whl")
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
    # The prompts, templates, language packs, catalogs and static files as well as the code.
    files = {file.relative_to(src).as_posix() for package in ("spine", "spine_app")
             for file in (src / package).rglob("*") if file.is_file()}
    assert {"spine_app/web/static/htmx.min.js", "spine_app/web/templates/_run.html",
            "spine_app/i18n/de.toml", "spine/enrich/thinking_off.json",
            "spine/wiki/lang/de/pack.toml", "spine/wiki/lang/en/year.md"} <= files
    assert files == {name for name in names if not name.startswith("drthimble_spine-")}
