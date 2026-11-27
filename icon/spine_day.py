"""Spine's day icon: the light-mode counterpart of the painted night logo (icon/spine_logo.py).

The night logo explains what Spine is; the day icon is a sign. A white squircle (macOS
proportions: 52 of 64 units, corner 11.6) with a soft lift, one grey (#9aa1a9), one stroke weight
(2.4 units), round ends, almost no fills. The only colour is the one spot where the night logo
glows: one disc between four vertebral bodies, set as a slanted column. Mint (default) or violet
(405 nm), like the night logo, but more saturated so that it carries on white.

Sister icons, drawn by the same rules: Thalamus (knowledge-proxy/icon/thalamus_day.py),
Dr.Thimble (drthimble/icon/drthimble_day.py) and Colliculus
(drthimble/icon/colliculus/colliculus_day.py).

    python3 icon/spine_day.py                                       # the app's copy (mint)
    python3 icon/spine_day.py spine-day-violet.svg violet           # the violet one

The optional second argument picks the colour: mint (default) or violet. Only the app's copy,
spine_app/web/static/spine-day.svg, is kept as a file; icon/build_app_icons.py makes the tab
icons from it.
"""
import sys
from pathlib import Path

WHITE = "#ffffff"
MID = "#9aa1a9"     # the one grey: every stroke
SW = 2.4            # the one stroke weight, in 64-unit grid units
ACCENT = {"mint": "#12a883", "violet": "#7b2ff0"}
G = f'fill="none" stroke="{MID}" stroke-linecap="round" stroke-linejoin="round"'
APP_COPY = Path(__file__).resolve().parent.parent / "spine_app" / "web" / "static" / "spine-day.svg"


def f(x: float) -> str:
    return f"{x:.2f}"


def frame(inner: str, title: str) -> str:
    """The white squircle (macOS proportions: 52 of 64 units, corner 11.6) with a soft lift."""
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="256" height="256" role="img" aria-labelledby="t">
<title id="t">{title}</title>
<defs>
<filter id="lift" x="-20%" y="-20%" width="140%" height="140%">
<feDropShadow dx="0" dy="0.8" stdDeviation="1" flood-color="#000" flood-opacity="0.18"/>
</filter>
</defs>
<rect x="6" y="6" width="52" height="52" rx="11.6" fill="{WHITE}" filter="url(#lift)"/>
{inner}
<rect x="6.25" y="6.25" width="51.5" height="51.5" rx="11.35" fill="none" stroke="#000" stroke-opacity="0.08" stroke-width="0.5"/>
</svg>
"""


def spine(acc: str) -> str:
    """Four vertebral bodies and one disc in colour: a column, nothing more."""
    out = []
    widths = [11.0, 12.5, 14.0, 15.5]
    h, gap = 4.4, 4.2
    y = 32 - (len(widths) * h + (len(widths) - 1) * gap) / 2
    for i, w in enumerate(widths):
        out.append(f'<rect x="{f(32 - w / 2)}" y="{f(y)}" width="{f(w)}" height="{h}" rx="2.2"/>')
        if i == 1:
            dw = (w + widths[i + 1]) / 2 * 0.62
            out.append(f'<rect x="{f(32 - dw / 2)}" y="{f(y + h + 1.0)}" width="{f(dw)}" height="2.2" rx="1.1" fill="{acc}" stroke="none"/>')
        y += h + gap
    return f'<g transform="rotate(32 32 32)" {G} stroke-width="{SW}">' + "".join(out) + "</g>"


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else APP_COPY
    palette = sys.argv[2] if len(sys.argv) > 2 else "mint"
    out.write_text(frame(spine(ACCENT[palette]), "Spine"), encoding="utf-8")
