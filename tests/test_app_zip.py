# tests/test_app_zip.py
"""tools/build_app_zip.py: assemble() against a small fake wheel, main() against a missing uv and
a stub uv (a sh script that writes a fake wheel), so no test runs the real build."""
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
FILES = {WHEEL, "install.sh", "install.ps1", "install.cmd", "README.txt", "spine.icns"}
posix_only = pytest.mark.skipif(os.name == "nt", reason="the stub uv is a sh script")


def _fake_wheel(folder: Path, name: str = WHEEL) -> Path:
    wheel = folder / name
    wheel.write_bytes(b"PK\x03\x04 not a real wheel \r\n\x00\xff")
    return wheel


def _assemble(tmp_path: Path) -> zipfile.ZipFile:
    out = tmp_path / "out"
    out.mkdir()
    path = build_app_zip.assemble(_fake_wheel(tmp_path), out)
    assert path == out / "spine-app-0.1.0.zip"
    return zipfile.ZipFile(path)


def test_zip_holds_the_wheel_and_the_scripts(tmp_path):
    with _assemble(tmp_path) as z:
        names = z.namelist()
        assert names[0] == "spine-app-0.1.0/"
        assert sorted(names[1:]) == sorted(f"spine-app-0.1.0/{f}" for f in FILES)
        assert z.read(f"spine-app-0.1.0/{WHEEL}") == (tmp_path / WHEEL).read_bytes()
        assert z.getinfo("spine-app-0.1.0/install.ps1").compress_type == zipfile.ZIP_DEFLATED
        # The bundle's icon, byte for byte.
        icns = z.read("spine-app-0.1.0/spine.icns")
        assert icns == (build_app_zip.INSTALLER / "spine.icns").read_bytes()
        assert icns.startswith(b"icns")


def test_an_existing_zip_is_replaced(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "spine-app-0.1.0.zip").write_bytes(b"stale")
    path = build_app_zip.assemble(_fake_wheel(tmp_path), out)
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


def test_readme_names_the_version(tmp_path):
    with _assemble(tmp_path) as z:
        readme = z.read("spine-app-0.1.0/README.txt").decode("utf-8")
    assert "0.1.0" in readme
    assert "{version}" not in readme


@pytest.mark.parametrize("name", ["other-1.0-py3-none-any.whl",
                                  "spine-1.0-cp311-cp311-macosx_14_0_arm64.whl",
                                  "spine-1.0-py3-none-any.whl.part"])
def test_wheel_name_must_match(tmp_path, name):
    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises(ValueError, match="wheel"):
        build_app_zip.assemble(_fake_wheel(tmp_path, name), out)
    assert list(out.iterdir()) == []


def test_build_reports_a_missing_uv(tmp_path, monkeypatch, capsys):
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    assert build_app_zip.main(["--out-dir", str(tmp_path / "out")]) == 2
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
    assert build_app_zip.main(["--out-dir", str(tmp_path / "out")]) == 2
    captured = capsys.readouterr()
    assert "uv build" in captured.err
    assert captured.out == ""


# The stub writes an sdist and the given wheels into the folder after --out-dir and logs its
# arguments and working folder.
_WRITE_WHEELS = """\
while [ "$1" != --out-dir ]; do shift; done
printf '%s\\n' "$PWD" > "$LOG"
touch "$2/spine-0.1.0.tar.gz"
for name in $WHEELS; do printf 'wheel' > "$2/$name"; done
"""


@posix_only
def test_main_builds_the_zip_with_uv_build(tmp_path, monkeypatch, capsys):
    _stub_uv(tmp_path / "stubs", _WRITE_WHEELS)
    monkeypatch.setenv("PATH", f"{tmp_path / 'stubs'}:/usr/bin:/bin")
    monkeypatch.setenv("LOG", str(tmp_path / "uv.log"))
    monkeypatch.setenv("WHEELS", WHEEL)
    monkeypatch.chdir(tmp_path)  # uv builds in the repository, wherever the script is started
    out = tmp_path / "out dir"
    assert build_app_zip.main(["--out-dir", str(out)]) == 0
    assert capsys.readouterr().out == f"{out / 'spine-app-0.1.0.zip'}\n"
    assert sorted(p.name for p in out.iterdir()) == ["spine-app-0.1.0.zip"]
    assert (tmp_path / "uv.log").read_text(encoding="utf-8").strip() == str(build_app_zip.ROOT)
    with zipfile.ZipFile(out / "spine-app-0.1.0.zip") as z:
        assert z.read(f"spine-app-0.1.0/{WHEEL}") == b"wheel"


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


def test_main_rejects_unknown_arguments(capsys):
    with pytest.raises(SystemExit) as exc:
        build_app_zip.main(["--bogus"])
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
