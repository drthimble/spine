"""Builds Spine's tab icons from the day icon, spine_app/web/static/spine-day.svg (icon/spine_day.py makes
it), and the painted night logo, spine_app/web/static/spine-logo.svg:

- spine_app/web/static/spine-favicon.svg, one SVG holding both: its own @media (prefers-color-scheme)
  shows the day icon light and the night logo dark. base.html links it as the SVG favicon; a
  `media` on <link rel="icon"> would not do, Chrome ignores it.
- spine_app/web/static/spine.ico, from the day icon, for browsers without SVG favicons: an .ico does not
  change with the mode, so it is the light one, like Dr.Thimble's app icon.

    python3 icon/build_app_icons.py

Google Chrome renders the day icon for the .ico (headless, each size from the vector, so the
small sizes stay sharp; CHROME names another Chrome binary, the default is macOS's). Run it again
after changing either icon and commit both files.
"""
# Runs under macOS's /usr/bin/python3 (3.9) as well: the PEP 604 annotations stay unevaluated.
from __future__ import annotations

import os
import re
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "spine_app" / "web" / "static"
DAY = STATIC / "spine-day.svg"
NIGHT = STATIC / "spine-logo.svg"
FAVICON = STATIC / "spine-favicon.svg"
ICO = STATIC / "spine.ico"
CHROME = os.environ.get("CHROME", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")

ICO_SIZES = [16, 24, 32, 48, 64, 128, 256]


def inner(svg: str, prefix: str) -> str:
    """What the root <svg> of a 64-unit icon holds, without its <title>, every id prefixed so that
    the day icon's and the night logo's ids cannot meet in one file."""
    body = re.search(r"<svg\b[^>]*>(.*)</svg>", svg, re.DOTALL).group(1)
    body = re.sub(r"<title\b[^>]*>.*?</title>", "", body, flags=re.DOTALL)
    body = re.sub(r'\bid="([^"]+)"', lambda m: f'id="{prefix}{m.group(1)}"', body)
    return re.sub(r"(url\(#|href=\"#)([^)\"]+)", lambda m: f"{m.group(1)}{prefix}{m.group(2)}", body)


def favicon(day: str, night: str) -> str:
    """The day icon and the night logo in one SVG; the system's mode picks one."""
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="256" height="256">\n'
            "<style>.night{display:none}"
            "@media (prefers-color-scheme:dark){.day{display:none}.night{display:inline}}</style>\n"
            f'<g class="day">{inner(day, "day-")}</g>\n'
            f'<g class="night">{inner(night, "night-")}</g>\n'
            "</svg>\n")


def render(size: int, out: Path, work: Path) -> None:
    """The day icon as a size x size PNG with a transparent background."""
    page = work / f"icon-{size}.html"
    page.write_text(f'<html><body style="margin:0"><img src="{DAY.as_uri()}" '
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
    FAVICON.write_text(favicon(DAY.read_text(encoding="utf-8"), NIGHT.read_text(encoding="utf-8")),
                       encoding="utf-8")
    print(f"{FAVICON.relative_to(ROOT)}: {FAVICON.stat().st_size} bytes")
    if not Path(CHROME).is_file():
        print(f"build_app_icons.py: no Chrome at {CHROME}; set CHROME", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix="spine-icons-") as tmp:
        work = Path(tmp)
        rendered: list[tuple[int, bytes]] = []
        for size in ICO_SIZES:
            png = work / f"{size}.png"
            render(size, png, work)
            rendered.append((size, png.read_bytes()))
        ICO.write_bytes(ico(rendered))
    print(f"{ICO.relative_to(ROOT)}: {ICO.stat().st_size} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
