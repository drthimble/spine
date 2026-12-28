"""The import graph of spine has no cycle: the core modules import none of the packages, the
enrichment and the wiki never load the sinks, the wiring never loads the CLI, and every module can
be imported first. Beyond spine itself, spine imports only the standard library."""
import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

# In one fresh interpreter: for every module of spine, forget all of spine, import that module
# first, and note the spine modules it loaded (or why it failed).
_PROBE = """
import importlib, json, pkgutil, sys
import spine
loaded = {}
def broken(name):          # a package whose walk raised: report it, do not stop
    loaded[name] = f"{type(sys.exc_info()[1]).__name__}: {sys.exc_info()[1]}"
names = sorted(m.name for m in pkgutil.walk_packages(spine.__path__, "spine.", onerror=broken))
for name in names:
    for key in [k for k in sys.modules if k == "spine" or k.startswith("spine.")]:
        del sys.modules[key]
    try:
        importlib.import_module(name)
    except Exception as exc:
        loaded[name] = f"{type(exc).__name__}: {exc}"
    else:
        loaded[name] = sorted(k for k in sys.modules if k.startswith("spine."))
print(json.dumps(loaded))
"""


@pytest.fixture(scope="module")
def loaded() -> dict:
    out = subprocess.run([sys.executable, "-c", _PROBE], cwd=ROOT, capture_output=True, text=True,
                         check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_every_module_imports_first(loaded):
    assert {name: why for name, why in loaded.items() if isinstance(why, str)} == {}


def test_the_enrichment_and_the_wiki_never_load_the_sinks(loaded):
    sinks = {name: [m for m in mods if m == "spine.sink" or m.startswith("spine.sink.")]
             for name, mods in loaded.items()
             if name.startswith(("spine.enrich", "spine.wiki")) and isinstance(mods, list)}
    assert {name: mods for name, mods in sinks.items() if mods} == {}


def test_the_wiring_never_loads_the_cli(loaded):
    assert "spine.cli" not in loaded["spine.wiring"]


@pytest.mark.parametrize("name, modules", [
    ("spine.schema", ["spine.schema"]),
    ("spine.tables", ["spine.tables"]),
    ("spine.log", ["spine.log", "spine.schema", "spine.tables"]),
    ("spine.branches", ["spine.branches", "spine.schema"]),
    ("spine.template", ["spine.template"]),
    ("spine.errtext", ["spine.errtext"]),
    ("spine.fsio", ["spine.fsio"]),
    ("spine.secret", ["spine.errtext", "spine.secret"]),
    ("spine.request", ["spine.request"]),
    ("spine.probe", ["spine.errtext", "spine.probe", "spine.request"]),
], ids=["schema", "tables", "log", "branches", "template", "errtext", "fsio", "secret", "request",
        "probe"])
def test_a_core_module_loads_only_core_modules(loaded, name, modules):
    assert loaded[name] == modules


def _imports(path: Path) -> list[tuple[int, str]]:
    """The absolute imports of the module at `path`: (line, module name)."""
    found = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
        if isinstance(node, ast.Import):
            found += [(node.lineno, alias.name) for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            found.append((node.lineno, node.module))
    return found


def test_core_imports_only_the_standard_library():
    """Every import of a module under spine/ names the standard library or spine: the core
    installs without packages, also now that spine_app (with Flask) sits next to it."""
    allowed = sys.stdlib_module_names | {"spine"}
    foreign = []
    for path in sorted((ROOT / "spine").rglob("*.py")):
        foreign += [f"{path.relative_to(ROOT).as_posix()}:{line} {name}"
                    for line, name in _imports(path) if name.split(".")[0] not in allowed]
    assert foreign == []


def test_only_web_imports_flask_and_only_config_edit_tomlkit():
    """Only spine_app/web (and the launcher, within main) use Flask; only config_edit and
    its toml_file, which write spine.toml keeping its comments, use tomlkit."""
    found = []
    for path in sorted((ROOT / "spine_app").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        for line, name in _imports(path):
            top = name.split(".")[0]
            if (top == "flask" and not rel.startswith(("spine_app/web/", "spine_app/launcher"))
                    or top == "tomlkit" and rel not in ("spine_app/config_edit.py", "spine_app/toml_file.py")):
                found.append(f"{rel}:{line} {name}")
    assert found == []
