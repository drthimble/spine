"""Builds the app icons from the logo, spine_app/web/static/spine-logo.svg:

- tools/installer/spine.icns, the icon of ~/Applications/Spine.app (install.sh puts it into the
  bundle; build_app_zip.py puts it into the zip), and
- spine_app/web/static/spine.ico, the icon of the Start menu entry on Windows (install.ps1 points
  the shortcut at the installed copy) and the favicon for browsers without SVG favicons.

    python3 icon/build_app_icons.py

macOS only: Google Chrome renders the SVG (headless, each size from the vector, so the small
sizes stay sharp; CHROME names another Chrome binary) and iconutil makes the .icns. Run it again
after changing the logo and commit the two files. The .icns leaves out 1024 px (512@2x): the
logo's grain does not compress, and that one size alone would double the file.
"""
# Runs under macOS's /usr/bin/python3 (3.9) as well: the PEP 604 annotations stay unevaluated.
from __future__ import annotations

import os
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOGO = ROOT / "spine_app" / "web" / "static" / "spine-logo.svg"
ICNS = ROOT / "tools" / "installer" / "spine.icns"
ICO = ROOT / "spine_app" / "web" / "static" / "spine.ico"
CHROME = os.environ.get("CHROME", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")

# iconutil's names in an .iconset and their pixel sizes.
ICNS_SIZES = {
    "icon_16x16.png": 16, "icon_16x16@2x.png": 32,
    "icon_32x32.png": 32, "icon_32x32@2x.png": 64,
    "icon_128x128.png": 128, "icon_128x128@2x.png": 256,
    "icon_256x256.png": 256, "icon_256x256@2x.png": 512,
    "icon_512x512.png": 512,
}
ICO_SIZES = [16, 24, 32, 48, 64, 128, 256]


def render(size: int, out: Path, work: Path) -> None:
    """The logo as a size x size PNG with a transparent background."""
    page = work / f"logo-{size}.html"
    page.write_text(f'<html><body style="margin:0"><img src="{LOGO.as_uri()}" '
                    f'style="width:{size}px;height:{size}px;display:block"></body></html>',
                    encoding="utf-8")
    subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars",
                    "--force-device-scale-factor=1", "--default-background-color=00000000",
                    f"--window-size={size},{size}", f"--screenshot={out}",
                    "--allow-file-access-from-files", page.as_uri()],
                   check=True, capture_output=True)
    if not out.is_file():
        raise RuntimeError(f"Chrome wrote no {out.name}")


def ico(pngs: list[tuple[int, bytes]]) -> bytes:
    """An .ico whose images are PNGs (Windows Vista and later read them); 256 is written as 0."""
    offset = 6 + 16 * len(pngs)
    entries = []
    for size, data in pngs:
        side = 0 if size >= 256 else size
        entries.append(struct.pack("<BBBBHHII", side, side, 0, 0, 1, 32, len(data), offset))
        offset += len(data)
    return (struct.pack("<HHH", 0, 1, len(pngs)) + b"".join(entries)
            + b"".join(data for _, data in pngs))


def main() -> int:
    if sys.platform != "darwin" or shutil.which("iconutil") is None:
        print("build_app_icons.py: needs macOS (iconutil)", file=sys.stderr)
        return 2
    if not Path(CHROME).is_file():
        print(f"build_app_icons.py: no Chrome at {CHROME}; set CHROME", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix="spine-icons-") as tmp:
        work = Path(tmp)
        rendered: dict[int, bytes] = {}
        for size in sorted(set(ICNS_SIZES.values()) | set(ICO_SIZES)):
            png = work / f"{size}.png"
            render(size, png, work)
            rendered[size] = png.read_bytes()
        iconset = work / "spine.iconset"
        iconset.mkdir()
        for name, size in ICNS_SIZES.items():
            (iconset / name).write_bytes(rendered[size])
        subprocess.run(["iconutil", "-c", "icns", "-o", str(ICNS), str(iconset)], check=True)
        ICO.write_bytes(ico([(size, rendered[size]) for size in ICO_SIZES]))
    for path in (ICNS, ICO):
        print(f"{path.relative_to(ROOT)}: {path.stat().st_size} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
