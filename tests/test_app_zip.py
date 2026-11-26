# tests/test_app_zip.py
"""tools/build_app_zip.py: assemble() against small fake wheels, main() against a missing uv and
a stub uv (a sh script that writes fake wheels), so no test runs the real build."""
import importlib.util
import os
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("build_app_zip",
                                               ROOT / "tools" / "build_app_zip.py")
build_app_zip = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build_app_zip)

WHEEL = "spine-0.1.0-py3-none-any.whl"
THALAMUS_WHEEL = "thalamus-0.1.0-py3-none-any.whl"
FILES = {WHEEL, THALAMUS_WHEEL, "install.sh", "install.ps1", "install.cmd", "README.txt",
         "spine.icns"}
posix_only = pytest.mark.skipif(os.name == "nt", reason="the stub uv is a sh script")


def _fake_wheel(folder: Path, name: str = WHEEL) -> Path:
    wheel = folder / name
    wheel.write_bytes(b"PK\x03\x04 not a real wheel \r\n\x00\xff")
    return wheel


def _assemble(tmp_path: Path, thalamus: str = THALAMUS_WHEEL) -> zipfile.ZipFile:
    out = tmp_path / "out"
    out.mkdir()
    path = build_app_zip.assemble(_fake_wheel(tmp_path), _fake_wheel(tmp_path, thalamus), out)
    assert path == out / "spine-app-0.1.0.zip"
    return zipfile.ZipFile(path)


def _thalamus_checkout(folder: Path, name: str = "thalamus") -> Path:
    """A folder with the pyproject.toml of a Thalamus checkout (or, with another name, of some
    other project)."""
    folder.mkdir()
    (folder / "pyproject.toml").write_text(
        f'[project]\nname = "{name}"\nversion = "0.1.0"\n\n'
        '[project.scripts]\nthalamus = "thalamus.cli:main"\n', encoding="utf-8")
    return folder


def test_zip_holds_the_wheel_and_the_scripts(tmp_path):
    with _assemble(tmp_path) as z:
        names = z.namelist()
        assert names[0] == "spine-app-0.1.0/"
        assert sorted(names[1:]) == sorted(f"spine-app-0.1.0/{f}" for f in FILES)
        assert z.read(f"spine-app-0.1.0/{WHEEL}") == (tmp_path / WHEEL).read_bytes()
        assert (z.read(f"spine-app-0.1.0/{THALAMUS_WHEEL}")
                == (tmp_path / THALAMUS_WHEEL).read_bytes())
        assert z.getinfo("spine-app-0.1.0/install.ps1").compress_type == zipfile.ZIP_DEFLATED
        # The bundle's icon, byte for byte.
        icns = z.read("spine-app-0.1.0/spine.icns")
        assert icns == (build_app_zip.INSTALLER / "spine.icns").read_bytes()
        assert icns.startswith(b"icns")


def test_an_existing_zip_is_replaced(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "spine-app-0.1.0.zip").write_bytes(b"stale")
    path = build_app_zip.assemble(_fake_wheel(tmp_path), _fake_wheel(tmp_path, THALAMUS_WHEEL),
                                  out)
    with zipfile.ZipFile(path) as z:
        assert z.testzip() is None
    assert sorted(p.name for p in out.iterdir()) == ["spine-app-0.1.0.zip"]


def test_line_endings_and_modes(tmp_path):
    with _assemble(tmp_path) as z:
        def read(name):
            return z.read(f"spine-app-0.1.0/{name}")

        def mode(name):
            return (z.getinfo(f"spine-app-0.1.0/{name}").external_attr >> 16) & 0o777

        for name in ("install.ps1", "install.cmd"):
            data = read(name)
            assert b"\r\n" in data
            assert b"\n" not in data.replace(b"\r\n", b"")
            assert mode(name) == 0o644
        for name in ("install.sh", "README.txt"):
            assert b"\r" not in read(name)
        assert mode("install.sh") == 0o755
        assert mode("README.txt") == 0o644
        assert mode(WHEEL) == 0o644
        assert mode(THALAMUS_WHEEL) == 0o644
        # The scripts are the repo's, only their line endings changed.
        repo = (build_app_zip.INSTALLER / "install.sh").read_bytes()
        assert read("install.sh") == repo.replace(b"\r\n", b"\n")


def test_line_endings_do_not_depend_on_the_checkout(tmp_path, monkeypatch):
    """A checkout with CRLF everywhere (git's autocrlf on Windows) gives the same zip."""
    installer = tmp_path / "installer"
    installer.mkdir()
    for name in ("install.sh", "install.ps1", "install.cmd", "README.txt"):
        text = (build_app_zip.INSTALLER / name).read_bytes().replace(b"\r\n", b"\n")
        (installer / name).write_bytes(text.replace(b"\n", b"\r\n"))
    shutil.copy(build_app_zip.INSTALLER / "spine.icns", installer)
    monkeypatch.setattr(build_app_zip, "INSTALLER", installer)
    with _assemble(tmp_path) as z:
        assert b"\r" not in z.read("spine-app-0.1.0/install.sh")
        assert b"\r" not in z.read("spine-app-0.1.0/README.txt")
        cmd = z.read("spine-app-0.1.0/install.cmd")
        assert b"\r\r" not in cmd and b"\n" not in cmd.replace(b"\r\n", b"")


def test_readme_names_both_versions(tmp_path):
    with _assemble(tmp_path, thalamus="thalamus-0.2.3-py3-none-any.whl") as z:
        names = z.namelist()
        readme = z.read("spine-app-0.1.0/README.txt").decode("utf-8")
    assert "spine-app-0.1.0/thalamus-0.2.3-py3-none-any.whl" in names
    assert "Spine 0.1.0" in readme
    assert "Thalamus 0.2.3" in readme
    assert "{version}" not in readme
    assert "{thalamus_version}" not in readme


@pytest.mark.parametrize("name", ["other-1.0-py3-none-any.whl",
                                  "spine-1.0-cp311-cp311-macosx_14_0_arm64.whl",
                                  "spine-1.0-py3-none-any.whl.part"])
def test_wheel_name_must_match(tmp_path, name):
    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises(ValueError, match="wheel"):
        build_app_zip.assemble(_fake_wheel(tmp_path, name), _fake_wheel(tmp_path, THALAMUS_WHEEL),
                               out)
    assert list(out.iterdir()) == []


@pytest.mark.parametrize("name", [WHEEL, "thalamus-1.0-cp314-cp314-macosx_14_0_arm64.whl",
                                  "knowledge_proxy-1.0-py3-none-any.whl"])
def test_thalamus_wheel_name_must_match(tmp_path, name):
    out = tmp_path / "out"
    out.mkdir()
    (tmp_path / "t").mkdir()
    with pytest.raises(ValueError, match="thalamus wheel"):
        build_app_zip.assemble(_fake_wheel(tmp_path), _fake_wheel(tmp_path / "t", name), out)
    assert list(out.iterdir()) == []


def test_build_reports_a_missing_uv(tmp_path, monkeypatch, capsys):
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    thalamus = _thalamus_checkout(tmp_path / "thalamus")
    assert build_app_zip.main(["--thalamus", str(thalamus),
                               "--out-dir", str(tmp_path / "out")]) == 2
    captured = capsys.readouterr()
    assert "uv" in captured.err
    assert captured.out == ""
    assert not (tmp_path / "out").exists()


def _stub_uv(folder: Path, body: str) -> None:
    folder.mkdir()
    uv = folder / "uv"
    uv.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    uv.chmod(0o755)


@posix_only
def test_build_reports_a_failed_build(tmp_path, monkeypatch, capsys):
    _stub_uv(tmp_path / "stubs", "echo 'build backend failed' >&2\nexit 1\n")
    monkeypatch.setenv("PATH", f"{tmp_path / 'stubs'}:/usr/bin:/bin")
    thalamus = _thalamus_checkout(tmp_path / "thalamus")
    assert build_app_zip.main(["--thalamus", str(thalamus),
                               "--out-dir", str(tmp_path / "out")]) == 2
    captured = capsys.readouterr()
    assert "uv build" in captured.err
    assert captured.out == ""


# The stub logs its working folder and arguments (one line per call) and writes an sdist and the
# given wheels into the folder after --out-dir: $THALAMUS_WHEELS when it runs in $THALAMUS, else
# $WHEELS.
_WRITE_WHEELS = """\
printf '%s|%s\\n' "$PWD" "$*" >> "$LOG"
wheels=$WHEELS
if [ "$PWD" = "$THALAMUS" ]; then wheels=$THALAMUS_WHEELS; fi
while [ "$1" != --out-dir ]; do shift; done
touch "$2/project-0.1.0.tar.gz"
for name in $wheels; do printf "wheel of $name" > "$2/$name"; done
"""


@posix_only
def test_main_builds_both_wheels(tmp_path, monkeypatch, capsys):
    _stub_uv(tmp_path / "stubs", _WRITE_WHEELS)
    thalamus = _thalamus_checkout(tmp_path / "thalamus checkout").resolve()
    monkeypatch.setenv("PATH", f"{tmp_path / 'stubs'}:/usr/bin:/bin")
    monkeypatch.setenv("LOG", str(tmp_path / "uv.log"))
    monkeypatch.setenv("WHEELS", WHEEL)
    monkeypatch.setenv("THALAMUS", str(thalamus))
    monkeypatch.setenv("THALAMUS_WHEELS", THALAMUS_WHEEL)
    monkeypatch.chdir(tmp_path)  # uv builds in the repository, wherever the script is started
    out = tmp_path / "out dir"
    # A relative --thalamus is taken from the folder the script is started in.
    assert build_app_zip.main(["--thalamus", "thalamus checkout", "--out-dir", str(out)]) == 0
    assert capsys.readouterr().out == f"{out / 'spine-app-0.1.0.zip'}\n"
    assert sorted(p.name for p in out.iterdir()) == ["spine-app-0.1.0.zip"]
    calls = [line.split("|", 1)
             for line in (tmp_path / "uv.log").read_text(encoding="utf-8").splitlines()]
    assert sorted(cwd for cwd, _ in calls) == sorted([str(build_app_zip.ROOT), str(thalamus)])
    # Not --wheel: uv builds the wheel from the sdist, never from the tree (a stale build/lib).
    for _, args in calls:
        assert args.split()[:2] == ["build", "--out-dir"]
    with zipfile.ZipFile(out / "spine-app-0.1.0.zip") as z:
        assert z.read(f"spine-app-0.1.0/{WHEEL}") == f"wheel of {WHEEL}".encode()
        assert (z.read(f"spine-app-0.1.0/{THALAMUS_WHEEL}")
                == f"wheel of {THALAMUS_WHEEL}".encode())


def test_thalamus_is_required(tmp_path, capsys):
    with pytest.raises(SystemExit) as exc:
        build_app_zip.main(["--out-dir", str(tmp_path / "out")])
    assert exc.value.code == 2
    assert "--thalamus" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("line", ["name = 'thalamus'", 'name = "thalamus"',
                                  "name='thalamus'  # the agents' access"])
def test_single_quoted_thalamus_name_is_a_checkout(tmp_path, line):
    # TOML's literal string ('…') names the project as well as a basic one ("…").
    (tmp_path / "pyproject.toml").write_text(f"[project]\n{line}\nversion = '0.1.0'\n",
                                             encoding="utf-8")
    assert build_app_zip.is_thalamus_checkout(tmp_path)


@pytest.mark.parametrize("line", ["name = 'thalamus\"", "name = \"thalamus'",
                                  "name = 'thalamus-x'"])
def test_a_mismatched_or_other_name_is_no_checkout(tmp_path, line):
    (tmp_path / "pyproject.toml").write_text(f"[project]\n{line}\n", encoding="utf-8")
    assert not build_app_zip.is_thalamus_checkout(tmp_path)


@pytest.mark.parametrize("kind", ["missing", "a file", "no pyproject", "another project"])
def test_thalamus_path_must_be_a_thalamus_checkout(tmp_path, monkeypatch, capsys, kind):
    # No uv either: the check comes before any build.
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    path = tmp_path / "checkout"
    if kind == "a file":
        path.write_text('[project]\nname = "thalamus"\n', encoding="utf-8")
    elif kind == "no pyproject":
        path.mkdir()
    elif kind == "another project":
        _thalamus_checkout(path, name="knowledge-proxy")
    assert build_app_zip.main(["--thalamus", str(path), "--out-dir", str(tmp_path / "out")]) == 2
    captured = capsys.readouterr()
    assert str(path) in captured.err
    assert "thalamus" in captured.err.lower()
    assert captured.out == ""
    assert not (tmp_path / "out").exists()


@posix_only
@pytest.mark.parametrize("wheels", ["", f"{WHEEL} spine-0.2.0-py3-none-any.whl"])
def test_build_wheel_wants_exactly_one_wheel(tmp_path, monkeypatch, wheels):
    _stub_uv(tmp_path / "stubs", _WRITE_WHEELS)
    monkeypatch.setenv("PATH", f"{tmp_path / 'stubs'}:/usr/bin:/bin")
    monkeypatch.setenv("LOG", str(tmp_path / "uv.log"))
    monkeypatch.setenv("WHEELS", wheels)
    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises(RuntimeError, match="expected exactly one"):
        build_app_zip.build_wheel(out)


@posix_only
def test_build_wheel_builds_in_the_given_project(tmp_path, monkeypatch):
    _stub_uv(tmp_path / "stubs", _WRITE_WHEELS)
    project = tmp_path / "project"
    project.mkdir()
    project = project.resolve()
    monkeypatch.setenv("PATH", f"{tmp_path / 'stubs'}:/usr/bin:/bin")
    monkeypatch.setenv("LOG", str(tmp_path / "uv.log"))
    monkeypatch.setenv("THALAMUS", str(project))
    monkeypatch.setenv("THALAMUS_WHEELS", THALAMUS_WHEEL)
    out = tmp_path / "out"
    out.mkdir()
    assert build_app_zip.build_wheel(out, project) == out / THALAMUS_WHEEL
    cwd, args = (tmp_path / "uv.log").read_text(encoding="utf-8").strip().split("|", 1)
    assert cwd == str(project)
    assert args == f"build --out-dir {out}"


def test_main_rejects_unknown_arguments(capsys):
    with pytest.raises(SystemExit) as exc:
        build_app_zip.main(["--thalamus", "x", "--bogus"])
    assert exc.value.code == 2
    assert "--bogus" in capsys.readouterr().err



@pytest.mark.skipif(not Path("/usr/bin/python3").exists(), reason="needs /usr/bin/python3")
def test_the_script_runs_under_the_system_python():
    # docs/app.md says `python3 tools/build_app_zip.py`; on a Mac that may be /usr/bin/python3,
    # which is 3.9: PEP 604 annotations would fail at import there.
    out = subprocess.run(["/usr/bin/python3", "-I", str(ROOT / "tools" / "build_app_zip.py"),
                          "--help"], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert "--out-dir" in out.stdout
    assert "--thalamus" in out.stdout
