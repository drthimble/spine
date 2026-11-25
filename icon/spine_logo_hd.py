"""Generate the Spine logo: a stylised human spine in a WoW-style ability button."""
import math
import sys

N = 8
Y0 = 86.0
CX = 256.0
SPAN = 250.0


def fx(y: float) -> float:
    """Gentle S-curve of the spinal column (front view, slightly stylised)."""
    t = (y - Y0) / SPAN
    return CX


def dfx(y: float) -> float:
    h = 0.01
    return (fx(y + h) - fx(y - h)) / (2 * h)


def placements():
    out, y = [], Y0
    for i in range(N):
        s = 0.85 + (1.35 - 0.85) * i / (N - 1)
        out.append((fx(y), y, s, -math.degrees(math.atan(dfx(y)))))
        nxt = 0.85 + (1.35 - 0.85) * (i + 1) / (N - 1)
        y += 11 * s + 10 + 11 * nxt
        last = s
    return out, out[-1][1] + 11 * last


VERTEBRA = """
      <path class="bone" d="M-18,-7 L-41,-12 Q-49,-11 -47,-4 L-41,1 L-18,5 Z"/>
      <path class="bone" d="M18,-7 L41,-12 Q49,-11 47,-4 L41,1 L18,5 Z"/>
      <path class="bone" d="M-24,-11 Q-18,0 -24,11 Q0,15 24,11 Q18,0 24,-11 Q0,-15 -24,-11 Z"/>
      <path class="shine" d="M-17,-8 Q0,-11 17,-8"/>
      <path class="crease" d="M-16,7 Q0,10 16,7"/>"""


def build() -> str:
    verts, y_end = placements()
    parts = []
    discs = []
    for (x, y, s, a), (x2, y2, s2, a2) in zip(verts, verts[1:]):
        mx, my = (x + x2) / 2, (y + 11 * s + y2 - 11 * s2) / 2
        discs.append(
            f'<ellipse cx="{mx:.1f}" cy="{my:.1f}" rx="{20 * (s + s2) / 2:.1f}" '
            f'ry="{4.2 * (s + s2) / 2:.1f}" transform="rotate({(a + a2) / 2:.1f} {mx:.1f} {my:.1f})"/>'
        )
    for x, y, s, a in verts:
        parts.append(
            f'    <g transform="translate({x:.1f} {y:.1f}) rotate({a:.1f}) scale({s:.3f})">{VERTEBRA}\n    </g>'
        )
    sx = fx(y_end)
    sy = y_end + 7 + 16 * 1.05
    sa = -math.degrees(math.atan(dfx(y_end)))
    sacrum = f"""    <g transform="translate({sx:.1f} {sy:.1f}) rotate({sa:.1f}) scale(1.05)">
      <path class="bone" d="M-28,-13 Q0,-19 28,-13 L44,-15 Q50,-8 40,2 Q26,24 7,44 L0,50 L-7,44 Q-26,24 -40,2 Q-50,-8 -44,-15 Z"/>
      <path class="shine" d="M-26,-10 Q0,-15 26,-10"/>
      <g class="hole">
        <ellipse cx="-12" cy="0" rx="4" ry="3"/><ellipse cx="12" cy="0" rx="4" ry="3"/>
        <ellipse cx="-10" cy="14" rx="3.4" ry="2.6"/><ellipse cx="10" cy="14" rx="3.4" ry="2.6"/>
        <ellipse cx="-7" cy="27" rx="2.6" ry="2"/><ellipse cx="7" cy="27" rx="2.6" ry="2"/>
      </g>
      <path class="crease" d="M-18,7 Q0,10 18,7 M-14,21 Q0,24 14,21 M-8,34 Q0,36 8,34"/>
      <ellipse class="bone" cx="0" cy="56" rx="5" ry="4"/>
      <ellipse class="bone" cx="0" cy="64.5" rx="3.6" ry="3"/>
      <ellipse class="bone" cx="0" cy="71" rx="2.4" ry="2.2"/>
    </g>"""

    disc_svg = "\n      ".join(discs)
    spine_svg = "\n".join(parts) + "\n" + sacrum
    return TEMPLATE.replace("{{DISCS}}", disc_svg).replace("{{SPINE}}", spine_svg)


TEMPLATE = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" width="512" height="512" role="img" aria-labelledby="t">
  <title id="t">Spine</title>
  <defs>
    <linearGradient id="gold" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#fff3c4"/>
      <stop offset="0.18" stop-color="#e9b955"/>
      <stop offset="0.42" stop-color="#8a5a1c"/>
      <stop offset="0.58" stop-color="#f0c868"/>
      <stop offset="0.8" stop-color="#7a4a12"/>
      <stop offset="1" stop-color="#3d2306"/>
    </linearGradient>
    <linearGradient id="goldInner" x1="1" y1="1" x2="0" y2="0">
      <stop offset="0" stop-color="#ffe7a0"/>
      <stop offset="0.5" stop-color="#b07a2a"/>
      <stop offset="1" stop-color="#4a2c0a"/>
    </linearGradient>
    <radialGradient id="field" cx="0.5" cy="0.45" r="0.7">
      <stop offset="0" stop-color="#2f7a8f"/>
      <stop offset="0.45" stop-color="#143a55"/>
      <stop offset="1" stop-color="#050913"/>
    </radialGradient>
    <radialGradient id="vignette" cx="0.5" cy="0.5" r="0.72">
      <stop offset="0.6" stop-color="#000" stop-opacity="0"/>
      <stop offset="1" stop-color="#000" stop-opacity="0.75"/>
    </radialGradient>
    <radialGradient id="aura" cx="0.5" cy="0.5" r="0.5">
      <stop offset="0" stop-color="#8ff6ff" stop-opacity="0.7"/>
      <stop offset="0.55" stop-color="#3fb8d8" stop-opacity="0.18"/>
      <stop offset="1" stop-color="#3fb8d8" stop-opacity="0"/>
    </radialGradient>
    <linearGradient id="gloss" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#fff" stop-opacity="0.28"/>
      <stop offset="1" stop-color="#fff" stop-opacity="0"/>
    </linearGradient>
    <linearGradient id="bone" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#fffaf0"/>
      <stop offset="0.45" stop-color="#ecdcb4"/>
      <stop offset="1" stop-color="#a6844f"/>
    </linearGradient>
    <radialGradient id="rivet" cx="0.35" cy="0.3" r="0.75">
      <stop offset="0" stop-color="#fff6d0"/>
      <stop offset="0.4" stop-color="#d9a441"/>
      <stop offset="1" stop-color="#3d2306"/>
    </radialGradient>
    <filter id="glow" x="-50%" y="-50%" width="200%" height="200%">
      <feGaussianBlur stdDeviation="3.5" result="b"/>
      <feMerge><feMergeNode in="b"/><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge>
    </filter>
    <filter id="soft" x="-50%" y="-50%" width="200%" height="200%">
      <feGaussianBlur stdDeviation="9"/>
    </filter>
    <filter id="drop" x="-30%" y="-30%" width="160%" height="160%">
      <feDropShadow dx="0" dy="5" stdDeviation="5" flood-color="#000" flood-opacity="0.7"/>
    </filter>
    <clipPath id="inner"><rect x="46" y="46" width="420" height="420" rx="10"/></clipPath>
    <style>
      .bone { fill: url(#bone); stroke: #2e1f0c; stroke-width: 2.6; stroke-linejoin: round; }
      .shine { fill: none; stroke: #fff; stroke-width: 2.2; stroke-linecap: round; opacity: 0.85; }
      .crease { fill: none; stroke: #6e5530; stroke-width: 1.6; stroke-linecap: round; opacity: 0.7; }
      .hole ellipse { fill: #3a2a14; stroke: #2e1f0c; stroke-width: 1; }
    </style>
  </defs>

  <!-- frame -->
  <rect x="6" y="6" width="500" height="500" rx="38" fill="#100a04"/>
  <rect x="14" y="14" width="484" height="484" rx="32" fill="url(#gold)"/>
  <rect x="14" y="14" width="484" height="484" rx="32" fill="none" stroke="#fff2c0" stroke-opacity="0.5" stroke-width="2"/>
  <rect x="32" y="32" width="448" height="448" rx="18" fill="#22150a"/>
  <rect x="38" y="38" width="436" height="436" rx="14" fill="url(#goldInner)"/>

  <!-- field -->
  <g clip-path="url(#inner)">
    <rect x="46" y="46" width="420" height="420" fill="url(#field)"/>
    <ellipse cx="256" cy="256" rx="135" ry="225" fill="url(#aura)"/>
    <g fill="none" stroke="#9ff3ff" stroke-opacity="0.22">
      <circle cx="256" cy="262" r="168" stroke-width="2"/>
      <circle cx="256" cy="262" r="156" stroke-width="6" stroke-dasharray="2 14"/>
      <circle cx="256" cy="262" r="120" stroke-width="1.2"/>
    </g>
    <g fill="#8ff6ff" opacity="0.95" filter="url(#soft)">
      {{DISCS}}
    </g>
    <g filter="url(#drop)">
{{SPINE}}
    </g>
    <g fill="#d8fdff" filter="url(#glow)">
      {{DISCS}}
    </g>
    <rect x="46" y="46" width="420" height="420" fill="url(#vignette)"/>
    <path d="M46,46 H466 V200 Q256,250 46,200 Z" fill="url(#gloss)"/>
  </g>
  <rect x="46" y="46" width="420" height="420" rx="10" fill="none" stroke="#000" stroke-opacity="0.8" stroke-width="3"/>

  <!-- rivets -->
  <g stroke="#1a0f04" stroke-width="1.5" fill="url(#rivet)">
    <circle cx="23" cy="23" r="7"/><circle cx="489" cy="23" r="7"/>
    <circle cx="23" cy="489" r="7"/><circle cx="489" cy="489" r="7"/>
  </g>
</svg>
"""

if __name__ == "__main__":
    with open(sys.argv[1], "w") as f:
        f.write(build())
