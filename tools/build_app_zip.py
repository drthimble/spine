"""Builds dist/spine-app-<version>.zip, the zip that colleagues install Spine from: one folder
spine-app-<version>/ with Spine's wheel, the wheel of Thalamus (built from the checkout given with
--thalamus), install.sh (macOS) with spine.icns (the icon of its app bundle), install.ps1 plus
install.cmd (Windows) and README.txt. The version is the one in pyproject.toml.

    python3 tools/build_app_zip.py --thalamus PATH [--out-dir DIR]

Standard library only; the wheels are built with uv (uv build), which must be on PATH.
"""
# Runs under macOS's /usr/bin/python3 (3.9) as well: the PEP 604 annotations stay unevaluated.
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INSTALLER = ROOT / "tools" / "installer"

_WHEEL_NAME = re.compile(r"^spine-([^-]+)-py3-none-any\.whl$")
_THALAMUS_WHEEL = re.compile(r"^thalamus-([^-]+)-py3-none-any\.whl$")
# The [project] table of a pyproject.toml (up to the next table) and its name = "thalamus" (or
# 'thalamus', TOML's literal string). A pattern, not tomllib: the script runs under Python 3.9 as
# well.
_PROJECT_TABLE = re.compile(r"^\[project\][ \t]*$(.*?)(?=^\[|\Z)", re.MULTILINE | re.DOTALL)
_THALAMUS_NAME = re.compile(r'^name[ \t]*=[ \t]*(["\'])thalamus\1[ \t]*(#.*)?$', re.MULTILINE)

# (name in the zip, line ending, mode). The line endings are set here, whatever git checked out:
# cmd.exe misreads a batch file with bare LF (a label or a line may be cut), and sh fails on a
# script with CRLF (the \r ends up in every command).
_SCRIPTS = [
    ("install.sh", b"\n", 0o755),
    ("install.ps1", b"\r\n", 0o644),
    ("install.cmd", b"\r\n", 0o644),
    ("README.txt", b"\n", 0o644),
]
# Binary files, copied as they are.
_BINARIES = ["spine.icns"]


def build_wheel(out_dir: Path, project: Path = ROOT) -> Path:
    """Builds project (default: this repository) with `uv build --out-dir <out_dir>` in it and
    returns the wheel. uv builds the sdist first and the wheel from the unpacked sdist, so nothing
    outside the sdist (a stale build/lib of an earlier build) gets into the wheel; `uv build
    --wheel` would build from the tree and ship it. Raises FileNotFoundError when there is no uv,
    subprocess.CalledProcessError when the build fails (uv's own output goes to the terminal),
    and RuntimeError when out_dir then holds not exactly one wheel."""
    subprocess.run(["uv", "build", "--out-dir", str(out_dir)], cwd=project, check=True)
    wheels = sorted(out_dir.glob("*.whl"))
    if len(wheels) != 1:
        raise RuntimeError(f"found {len(wheels)} wheels in {out_dir}, expected exactly one")
    return wheels[0]


def _zip_info(name: str, mode: int) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, date_time=time.localtime()[:6])
    # Unix, so that unzip and the Finder apply the mode, also to a zip built on Windows.
    info.create_system = 3
    info.external_attr = mode << 16
    # writestr() takes the compression from the ZipInfo, not from the ZipFile.
    info.compress_type = zipfile.ZIP_DEFLATED
    return info


def _with_line_ending(data: bytes, ending: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n").replace(b"\n", ending)


def is_thalamus_checkout(path: Path) -> bool:
    """Whether path is a folder whose pyproject.toml names the project thalamus."""
    try:
        text = (path / "pyproject.toml").read_text(encoding="utf-8")
    except OSError:
        return False
    table = _PROJECT_TABLE.search(text)
    return table is not None and _THALAMUS_NAME.search(table.group(1)) is not None


def assemble(wheel: Path, thalamus_wheel: Path, dest_dir: Path) -> Path:
    """Writes dest_dir/spine-app-<version>.zip, with <version> from the Spine wheel's name, and
    returns its path. The zip holds the folder spine-app-<version>/ with both wheels, the three
    install scripts, README.txt (its `{version}` replaced by Spine's version, its
    `{thalamus_version}` by Thalamus') and spine.icns, all from INSTALLER. An existing zip of that
    name is replaced; an interrupted run leaves it as it was. Raises ValueError, before anything
    is written, when a name is not that of a pure-Python wheel of its project
    (spine-<version>-py3-none-any.whl, thalamus-<version>-py3-none-any.whl)."""
    match = _WHEEL_NAME.match(wheel.name)
    if match is None:
        raise ValueError(f"not a spine wheel: {wheel.name} "
                         "(expected spine-<version>-py3-none-any.whl)")
    version = match.group(1)
    thalamus_match = _THALAMUS_WHEEL.match(thalamus_wheel.name)
    if thalamus_match is None:
        raise ValueError(f"not a thalamus wheel: {thalamus_wheel.name} "
                         "(expected thalamus-<version>-py3-none-any.whl)")
    thalamus_version = thalamus_match.group(1)
    folder = f"spine-app-{version}/"
    target = dest_dir / f"spine-app-{version}.zip"
    partial = dest_dir / f".{target.name}.partial"
    try:
        with zipfile.ZipFile(partial, "w") as z:
            directory = _zip_info(folder, 0o40755)
            directory.external_attr |= 0x10  # the MS-DOS directory flag
            directory.compress_type = zipfile.ZIP_STORED
            z.writestr(directory, b"")
            for w in (wheel, thalamus_wheel):
                z.writestr(_zip_info(folder + w.name, 0o100644), w.read_bytes())
            for name, ending, mode in _SCRIPTS:
                data = (INSTALLER / name).read_bytes()
                if name == "README.txt":
                    data = data.replace(b"{version}", version.encode("ascii"))
                    data = data.replace(b"{thalamus_version}", thalamus_version.encode("ascii"))
                z.writestr(_zip_info(folder + name, 0o100000 | mode),
                           _with_line_ending(data, ending))
            for name in _BINARIES:
                z.writestr(_zip_info(folder + name, 0o100644), (INSTALLER / name).read_bytes())
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)
    return target


def main(argv: list[str] | None = None) -> int:
    """Builds Spine's wheel and the one of the Thalamus checkout given with --thalamus (required:
    no zip without Thalamus) in a temporary folder and assembles the zip in --out-dir (default
    dist/ of the repository, created when missing); prints the zip's path. When --thalamus is no
    Thalamus checkout, without uv, or when a build fails, it says so on stderr and returns 2; the
    out folder is then not touched."""
    parser = argparse.ArgumentParser(prog="build_app_zip.py", description=__doc__.splitlines()[0])
    parser.add_argument("--thalamus", type=Path, required=True, metavar="PATH",
                        help="a checkout of Thalamus, whose wheel goes into the zip as well")
    parser.add_argument("--out-dir", type=Path, default=ROOT / "dist",
                        help="where the zip goes (default: dist/ of the repository)")
    args = parser.parse_args(argv)
    thalamus = args.thalamus.resolve()
    if not is_thalamus_checkout(thalamus):
        print(f"build_app_zip.py: {args.thalamus} is not a checkout of Thalamus (a folder with "
              'a pyproject.toml whose [project] has name = "thalamus")', file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix="spine-build-") as tmp:
        wheels = []
        for project, sub in ((ROOT, "spine"), (thalamus, "thalamus")):
            out = Path(tmp) / sub
            out.mkdir()
            try:
                wheels.append(build_wheel(out, project))
            except FileNotFoundError:
                print("build_app_zip.py: uv is missing; install it (https://docs.astral.sh/uv/) "
                      "and run this again", file=sys.stderr)
                return 2
            except subprocess.CalledProcessError as exc:
                print(f"build_app_zip.py: uv build failed in {project} (rc {exc.returncode}); "
                      "its output is above", file=sys.stderr)
                return 2
            except RuntimeError as exc:
                print(f"build_app_zip.py: {exc}", file=sys.stderr)
                return 2
        args.out_dir.mkdir(parents=True, exist_ok=True)
        print(assemble(wheels[0], wheels[1], args.out_dir))
    return 0


if __name__ == "__main__":
    sys.exit(main())
