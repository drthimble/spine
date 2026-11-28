"""Spine logo, Vanilla-WoW style: a 64x64 painted action-bar icon.

    python3 icon/spine_logo.py spine_app/web/static/spine-logo.svg   # the app's logo (mint)
    python3 icon/spine_logo.py spine-logo-violet.svg violet          # the violet one

The optional second argument picks the glow: mint (default) or violet (405 nm). Only the app's
copy is kept as a file; make the violet logo with the second line when it is needed.
icon/build_app_icons.py makes the app's .ico and .png from the app's copy.
"""
import sys

SCALES = [0.8, 0.88, 0.96, 1.04, 1.12]
GAP = 2.2

VERT = (
    '<path class="b" d="M-5,-2.6 Q-10,-3.4 -13.2,-4.6 Q-14.6,-3.2 -12.6,-1.6 Q-9,0 -5,1.2Z"/>'
    '<path class="b" d="M5,-2.6 Q10,-3.4 13.2,-4.6 Q14.6,-3.2 12.6,-1.6 Q9,0 5,1.2Z"/>'
    '<path class="b" d="M-7,-3.5 Q-5.5,0 -7,3.5 Q0,5 7,3.5 Q5.5,0 7,-3.5 Q0,-5 -7,-3.5Z"/>'
    '<path class="sh" d="M-6.2,2.4 Q0,4.2 6.2,2.4"/>'
    '<path class="hl" d="M-5,-2.6 Q0,-3.6 4,-2.8"/>'
)


# Haze behind the spine, discs between the vertebrae, two background stops.
PALETTES = {
    "mint": ("#9dffd9", "#c8ffe4", "#5fa88f", "#2c5a52"),
    "violet": ("#a45cf0", "#e4ccff", "#6a5a9e", "#2c2552"),  # 405 nm
}


def build(palette: str = "mint") -> str:
    haze, disc, bg0, bg1 = PALETTES[palette]
    y, verts, discs = 9.5, [], []
    for i, s in enumerate(SCALES):
        verts.append(f'<g transform="translate(32 {y:.2f}) scale({s})">{VERT}</g>')
        if i + 1 < len(SCALES):
            n = SCALES[i + 1]
            dy = 3.5 * s + GAP / 2
            discs.append(f'<ellipse cx="32" cy="{y + dy:.2f}" rx="{6.2 * (s + n) / 2:.2f}" ry="1.05"/>')
            y += 3.5 * s + GAP + 3.5 * n
    sac_y = y + 3.5 * SCALES[-1] + 2.4
    disc_sac = f'<ellipse cx="32" cy="{sac_y - 1.2:.2f}" rx="6" ry="1"/>'
    sacrum = (
        f'<g transform="translate(32 {sac_y + 1:.2f}) scale(0.72)">'
        '<path class="b" d="M-8,-1 Q0,-3 8,-1 L12,-2 Q13.5,0.5 10,3.5 Q6,9 1,13 L0,14 L-1,13 Q-6,9 -10,3.5 Q-13.5,0.5 -12,-2Z"/>'
        '<g fill="#2a1a0a"><circle cx="-3.5" cy="2" r="0.8"/><circle cx="3.5" cy="2" r="0.8"/>'
        '<circle cx="-2.6" cy="6.5" r="0.65"/><circle cx="2.6" cy="6.5" r="0.65"/></g>'
        '<path class="hl" d="M-7,-0.6 Q0,-2.2 6,-0.8"/></g>'
    )
    discs.append(disc_sac)
    d = "".join(discs)
    return TEMPLATE.format(discs=d, spine="".join(verts) + sacrum, haze=haze, disc=disc, bg0=bg0, bg1=bg1)


TEMPLATE = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="256" height="256" role="img" aria-labelledby="t">
<title id="t">Spine</title>
<defs>
<radialGradient id="bg" cx="0.42" cy="0.38" r="0.75">
<stop offset="0" stop-color="{bg0}"/><stop offset="0.35" stop-color="{bg1}"/>
<stop offset="0.75" stop-color="#132227"/><stop offset="1" stop-color="#07090b"/>
</radialGradient>
<radialGradient id="smoke" cx="0.7" cy="0.75" r="0.5">
<stop offset="0" stop-color="#6b3a5e" stop-opacity="0.55"/><stop offset="1" stop-color="#6b3a5e" stop-opacity="0"/>
</radialGradient>
<linearGradient id="bone" x1="0.2" y1="0" x2="0.8" y2="1">
<stop offset="0" stop-color="#fff1c2"/><stop offset="0.4" stop-color="#d9bd84"/>
<stop offset="0.7" stop-color="#9a7944"/><stop offset="1" stop-color="#4a3418"/>
</linearGradient>
<radialGradient id="vig" cx="0.5" cy="0.5" r="0.72">
<stop offset="0.55" stop-color="#000" stop-opacity="0"/><stop offset="1" stop-color="#000" stop-opacity="0.8"/>
</radialGradient>
<filter id="wobble" x="-10%" y="-10%" width="120%" height="120%">
<feTurbulence type="fractalNoise" baseFrequency="0.35" numOctaves="2" seed="4" result="n"/>
<feDisplacementMap in="SourceGraphic" in2="n" scale="0.6" xChannelSelector="R" yChannelSelector="G" result="d"/>
<feDropShadow dx="0.8" dy="1.2" stdDeviation="0.8" flood-color="#000" flood-opacity="0.75"/>
</filter>
<filter id="glow" x="-50%" y="-200%" width="200%" height="500%">
<feGaussianBlur stdDeviation="0.7" result="g"/>
<feMerge><feMergeNode in="g"/><feMergeNode in="SourceGraphic"/></feMerge>
</filter>
<filter id="haze" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="4"/></filter>
<filter id="grain" x="0" y="0" width="100%" height="100%">
<feTurbulence type="fractalNoise" baseFrequency="0.9" numOctaves="2" seed="11"/>
<feColorMatrix type="saturate" values="0"/>
</filter>
<clipPath id="ic"><rect x="2" y="2" width="60" height="60"/></clipPath>
<style>
.b {{ fill: url(#bone); stroke: #1c1206; stroke-width: 0.7; stroke-linejoin: round; }}
.sh {{ fill: none; stroke: #3a2810; stroke-width: 0.8; stroke-linecap: round; opacity: 0.7; }}
.hl {{ fill: none; stroke: #fffbe8; stroke-width: 0.7; stroke-linecap: round; opacity: 0.8; }}
</style>
</defs>
<rect width="64" height="64" fill="#000"/>
<g clip-path="url(#ic)">
<rect x="2" y="2" width="60" height="60" fill="url(#bg)"/>
<rect x="2" y="2" width="60" height="60" fill="url(#smoke)"/>
<g transform="rotate(28 32 32) translate(0 -1.5) scale(1) ">
<g fill="{haze}" opacity="0.4" filter="url(#haze)"><rect x="24" y="4" width="16" height="56" rx="8"/></g>
<g filter="url(#wobble)">{spine}</g>
<g fill="{disc}" opacity="0.85" filter="url(#glow)">{discs}</g>
</g>
<rect x="2" y="2" width="60" height="60" fill="url(#vig)"/>
<rect x="2" y="2" width="60" height="60" filter="url(#grain)" opacity="0.22" style="mix-blend-mode:overlay"/>
<path d="M2,2 H62 L60,4 H4 V60 L2,62Z" fill="#fff" opacity="0.22"/>
<path d="M62,62 H2 L4,60 H60 V4 L62,2Z" fill="#000" opacity="0.55"/>
</g>
<rect x="1.5" y="1.5" width="61" height="61" fill="none" stroke="#3a3a3a" stroke-width="1"/>
</svg>
"""

if __name__ == "__main__":
    with open(sys.argv[1], "w") as f:
        f.write(build(sys.argv[2] if len(sys.argv) > 2 else "mint"))
