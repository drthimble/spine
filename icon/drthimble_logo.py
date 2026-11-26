"""Dr.Thimble logo, Vanilla-WoW style: a brass thimble gentleman.

Dr. Thaddeus C. Thimble, the travelling wonder-doctor whose box of thinking
parts holds Spine and Thalamus. Sister icon of Spine
(knowledge-pipeline/icon/spine_logo.py) and Thalamus
(knowledge-proxy/icon/thalamus_logo.py): same 64-unit grid, bevelled edge,
grain, vignette and mint or 405 nm violet glow.

Painterly instead of exact: lumpy displaced silhouettes with heavy dark
outlines, seeded hammer-dent brush strokes (dark dent plus offset highlight)
clipped to the brass, and the whole art softened like an upscaled 64 px
texture. The glow sits in the monocle, a quiet gleam without rays.

    python3 drthimble_logo.py drthimble-logo.svg
    python3 drthimble_logo.py drthimble-logo-violet.svg violet

The optional second argument picks the glow: mint (default) or violet (405 nm).
"""
import math
import random
import sys

BODY = "M18.5,57 C19.5,48 20,39 21.2,31.5 C22.4,21.5 41.6,21.5 42.8,31.5 C44,39 44.5,48 45.5,57 Z"
RIM = "M16.5,52.5 C24,51.2 40,51.2 47.5,52.5 C48.2,54.6 48,56.8 47.4,58.8 C40,60 24,60 16.6,58.8 C16,56.8 15.8,54.6 16.5,52.5 Z"
CROWN = "M22.6,25.5 C22.8,19 23.2,13 23.8,7.6 C28,6.4 36,6.4 40.2,7.6 C40.8,13 41.2,19 41.4,25.5 Z"
BAND = "M22.7,23.4 C22.8,22 22.8,20.6 22.9,19.4 C29,18.6 35,18.6 41.1,19.4 C41.2,20.6 41.2,22 41.3,23.4 C35,24.2 29,24.2 22.7,23.4 Z"
MONO = (37.6, 37.6)

PALETTES = {
    "violet": dict(bg0="#4b2f73", bg1="#1f1436", sm1="#6b2a7a", sm2="#3a2a8a", sm3="#9a4cff",
                   c0="#fbf4ff", c1="#d2a6ff", c2="#8200c8", ray="#e8d2ff"),
    "mint": dict(bg0="#2c6a62", bg1="#0f2a2c", sm1="#1f5a55", sm2="#2a4a6a", sm3="#3fd8a8",
                 c0="#f2fff8", c1="#a8f5d6", c2="#2f9e83", ray="#c8ffe4"),
}


def inside(x: float, y: float) -> bool:
    """Rough body test for seeding dents, keeping the face clear."""
    if not (21 < x < 44 and 26 < y < 52):
        return False
    face = math.hypot(x - MONO[0], y - MONO[1]) < 6 or (22 < x < 43 and 41 < y < 48) or math.hypot(x - 27, y - 37.5) < 3.5
    return not face


def dents(rnd: random.Random, n: int) -> list[str]:
    paths = []
    while len(paths) < n:
        x, y = rnd.uniform(20, 45), rnd.uniform(25, 52)
        if not inside(x, y):
            continue
        a = rnd.uniform(0, 2 * math.pi)
        d = f"M{x:.1f},{y:.1f}"
        for _ in range(rnd.randint(1, 2)):
            a += rnd.uniform(-1.4, 1.4)
            step = rnd.uniform(1.2, 2.2)
            cx, cy = x + math.cos(a) * step * 0.6, y + math.sin(a) * step * 0.6
            a += rnd.uniform(-1, 1)
            x, y = cx + math.cos(a) * step * 0.6, cy + math.sin(a) * step * 0.6
            d += f" Q{cx:.1f},{cy:.1f} {x:.1f},{y:.1f}"
        paths.append(d)
    return paths


def build(palette: str = "mint") -> str:
    rnd = random.Random(21)
    ds = dents(rnd, 26)
    dark = "".join(f'<path d="{d}" stroke-width="{rnd.uniform(0.8, 1.3):.2f}" opacity="{rnd.uniform(0.55, 0.9):.2f}"/>' for d in ds)
    light = "".join(f'<path d="{d}" stroke-width="{rnd.uniform(0.5, 0.9):.2f}" opacity="{rnd.uniform(0.35, 0.65):.2f}"/>' for d in ds)
    cx, cy = MONO
    return TEMPLATE.format(body=BODY, rim=RIM, crown=CROWN, band=BAND, dark=dark, light=light,
                           mx=cx, my=cy, **PALETTES[palette])


TEMPLATE = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="256" height="256" role="img" aria-labelledby="t">
<title id="t">Dr.Thimble</title>
<defs>
<radialGradient id="bg" cx="0.5" cy="0.45" r="0.75">
<stop offset="0" stop-color="{bg0}"/><stop offset="0.45" stop-color="{bg1}"/><stop offset="1" stop-color="#050308"/>
</radialGradient>
<linearGradient id="brass" x1="0.1" y1="0" x2="0.9" y2="1">
<stop offset="0" stop-color="#fff0b8"/><stop offset="0.3" stop-color="#dba94e"/>
<stop offset="0.65" stop-color="#8a5c1c"/><stop offset="1" stop-color="#2e1c06"/>
</linearGradient>
<linearGradient id="felt" x1="0.1" y1="0" x2="0.9" y2="1">
<stop offset="0" stop-color="#6e6878"/><stop offset="0.3" stop-color="#34303c"/>
<stop offset="0.65" stop-color="#18161c"/><stop offset="1" stop-color="#060508"/>
</linearGradient>
<linearGradient id="silk" x1="0.1" y1="0" x2="0.9" y2="1">
<stop offset="0" stop-color="#f08a8a"/><stop offset="0.3" stop-color="#b0303a"/>
<stop offset="0.65" stop-color="#5a0e16"/><stop offset="1" stop-color="#1a0306"/>
</linearGradient>
<radialGradient id="shade" cx="0.3" cy="0.2" r="0.95">
<stop offset="0" stop-color="#fff" stop-opacity="0.25"/><stop offset="0.45" stop-color="#000" stop-opacity="0"/>
<stop offset="1" stop-color="#000" stop-opacity="0.7"/>
</radialGradient>
<radialGradient id="core" cx="0.5" cy="0.5" r="0.5">
<stop offset="0" stop-color="{c0}"/><stop offset="0.25" stop-color="{c1}"/>
<stop offset="0.6" stop-color="{c2}" stop-opacity="0.75"/><stop offset="1" stop-color="{c2}" stop-opacity="0"/>
</radialGradient>
<radialGradient id="vig" cx="0.5" cy="0.5" r="0.72">
<stop offset="0.5" stop-color="#000" stop-opacity="0"/><stop offset="1" stop-color="#000" stop-opacity="0.85"/>
</radialGradient>
<filter id="lumpy" x="-10%" y="-10%" width="120%" height="120%">
<feTurbulence type="fractalNoise" baseFrequency="0.22" numOctaves="3" seed="3" result="n"/>
<feDisplacementMap in="SourceGraphic" in2="n" scale="1.8" xChannelSelector="R" yChannelSelector="G"/>
</filter>
<filter id="brush" x="-10%" y="-10%" width="120%" height="120%">
<feTurbulence type="fractalNoise" baseFrequency="0.6" numOctaves="2" seed="8" result="n"/>
<feDisplacementMap in="SourceGraphic" in2="n" scale="1.2" xChannelSelector="R" yChannelSelector="G" result="d"/>
<feGaussianBlur in="d" stdDeviation="0.25"/>
</filter>
<filter id="energy" x="-30%" y="-30%" width="160%" height="160%">
<feTurbulence type="fractalNoise" baseFrequency="0.5" numOctaves="2" seed="5" result="n"/>
<feDisplacementMap in="SourceGraphic" in2="n" scale="2" xChannelSelector="R" yChannelSelector="G" result="d"/>
<feGaussianBlur in="d" stdDeviation="0.9" result="b"/>
<feMerge><feMergeNode in="b"/><feMergeNode in="b"/><feMergeNode in="d"/></feMerge>
</filter>
<filter id="haze" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="3"/></filter>
<filter id="drop" x="-20%" y="-20%" width="140%" height="140%">
<feDropShadow dx="1" dy="1.5" stdDeviation="1.2" flood-color="#000" flood-opacity="0.85"/>
</filter>
<filter id="soft"><feGaussianBlur stdDeviation="0.3"/></filter>
<filter id="grain" x="0" y="0" width="100%" height="100%">
<feTurbulence type="fractalNoise" baseFrequency="0.9" numOctaves="2" seed="11"/>
<feColorMatrix type="saturate" values="0"/>
</filter>
<clipPath id="ic"><rect x="2" y="2" width="60" height="60"/></clipPath>
<clipPath id="cb"><path d="{body}"/></clipPath>
</defs>
<rect width="64" height="64" fill="#000"/>
<g clip-path="url(#ic)">
<g filter="url(#soft)">
<rect x="2" y="2" width="60" height="60" fill="url(#bg)"/>
<g filter="url(#haze)" opacity="0.6">
  <ellipse cx="14" cy="54" rx="12" ry="6" fill="{sm1}"/>
  <ellipse cx="52" cy="10" rx="10" ry="5" fill="{sm2}"/>
  <ellipse cx="34" cy="34" rx="20" ry="22" fill="{sm3}" opacity="0.5"/>
</g>

<g transform="translate(0 -1) rotate(-7 32 40)">
<g filter="url(#drop)"><g filter="url(#lumpy)">
  <path d="{body}" fill="url(#brass)" stroke="#1c1206" stroke-width="1.5"/>
</g></g>
<g filter="url(#lumpy)"><g clip-path="url(#cb)">
  <g filter="url(#brush)" fill="none" stroke-linecap="round">
    <g stroke="#fff2c4" transform="translate(-0.6 -0.6)">{light}</g>
    <g stroke="#3a2206">{dark}</g>
    <path d="M24.8,30 C24,38 23.6,46 23.4,52" stroke="#fff6d0" stroke-width="1.1" opacity="0.55"/>
  </g>
  <rect x="2" y="2" width="60" height="60" fill="url(#shade)"/>
</g></g>

<g filter="url(#brush)" fill="none" stroke-linecap="round" stroke-linejoin="round">
  <path d="M24.6,38.4 Q27,36.4 29.4,38.2" stroke="#1c1206" stroke-width="1.1"/>
  <path d="M41.6,41.6 Q46,47.5 43.6,55" stroke="#e8c060" stroke-width="0.9" stroke-dasharray="0.1 1.4"/>
</g>
<g filter="url(#lumpy)">
  <path d="M32,44.2 C29.5,42.2 26,42.4 24,44.2 C22.6,45.4 21,45.3 20.6,43.6 C19.6,46.6 23,48.6 26.6,47.2 C29,46.4 31,45.6 32,45.8 C33,45.6 35,46.4 37.4,47.2 C41,48.6 44.4,46.6 43.4,43.6 C43,45.3 41.4,45.4 40,44.2 C38,42.4 34.5,42.2 32,44.2 Z" fill="#20140a" stroke="#070403" stroke-width="0.9"/>
</g>
<g filter="url(#brush)" fill="none" stroke="#7a5a40" stroke-linecap="round" opacity="0.8">
  <path d="M30.6,44 Q27.4,43 24.6,44.4 M33.4,44 Q36.6,43 39.4,44.4" stroke-width="0.6"/>
</g>
<g filter="url(#drop)"><g filter="url(#lumpy)">
  <circle cx="{mx}" cy="{my}" r="4.2" fill="#0e1a18" stroke="#1c1206" stroke-width="2.2"/>
</g></g>
<ellipse cx="{mx}" cy="{my}" rx="1.9" ry="1.4" fill="#efe4c4"/>
<circle cx="{mx}" cy="{my}" r="0.85" fill="#1a1208"/>
<circle cx="{mx}" cy="{my}" r="7" fill="url(#core)" style="mix-blend-mode:screen" opacity="0.9"/>
<g filter="url(#lumpy)"><circle cx="{mx}" cy="{my}" r="4.2" fill="none" stroke="#e8b850" stroke-width="1.1"/></g>

<g filter="url(#drop)"><g filter="url(#lumpy)">
  <path d="{rim}" fill="url(#brass)" stroke="#1c1206" stroke-width="1.4"/>
</g></g>
<g filter="url(#brush)" fill="none" stroke-linecap="round">
  <path d="M18.6,53.8 Q28,52.6 38,53.2" stroke="#fff2c4" stroke-width="0.9" opacity="0.7"/>
  <path d="M20,58.2 Q32,59 46,57.8" stroke="#2e1c06" stroke-width="1.1" opacity="0.8"/>
</g>

<g transform="rotate(-12 32 26)">
<g filter="url(#drop)"><g filter="url(#lumpy)">
  <path d="{crown}" fill="url(#felt)" stroke="#050404" stroke-width="1.4"/>
  <path d="{band}" fill="url(#silk)" stroke="#120204" stroke-width="0.9"/>
  <ellipse cx="32" cy="7.6" rx="8.2" ry="1.8" fill="#3a3642" stroke="#050404" stroke-width="1"/>
  <ellipse cx="32" cy="26" rx="16.8" ry="3.6" fill="url(#felt)" stroke="#050404" stroke-width="1.4"/>
</g></g>
<g filter="url(#brush)" fill="none" stroke-linecap="round">
  <path d="M25.6,9.6 C25.2,13 25,16 24.8,18.4" stroke="#a8a2b4" stroke-width="0.9" opacity="0.5"/>
  <path d="M17.4,25.4 Q24,28.4 32,28.6" stroke="#8a8494" stroke-width="0.8" opacity="0.45"/>
  <path d="M24.6,20.2 Q30,19.6 34,19.9" stroke="#ffb0a8" stroke-width="0.6" opacity="0.55"/>
  <path d="M39.6,9 C40,14 40.4,19 40.6,24" stroke="{ray}" stroke-width="0.6" opacity="0.35"/>
</g>
</g>
</g>

<g filter="url(#energy)" fill="{c0}" opacity="0.85">
  <path d="M50,13 l0.6,1.8 l1.8,0.6 l-1.8,0.6 l-0.6,1.8 l-0.6,-1.8 l-1.8,-0.6 l1.8,-0.6Z"/>
  <path d="M12,24 l0.45,1.3 l1.3,0.45 l-1.3,0.45 l-0.45,1.3 l-0.45,-1.3 l-1.3,-0.45 l1.3,-0.45Z"/>
</g>
</g>

<rect x="2" y="2" width="60" height="60" fill="url(#vig)"/>
<rect x="2" y="2" width="60" height="60" filter="url(#grain)" opacity="0.3" style="mix-blend-mode:overlay"/>
<path d="M2,2 H62 L60,4 H4 V60 L2,62Z" fill="#fff" opacity="0.22"/>
<path d="M62,62 H2 L4,60 H60 V4 L62,2Z" fill="#000" opacity="0.55"/>
</g>
<rect x="1.5" y="1.5" width="61" height="61" fill="none" stroke="#3a3a3a" stroke-width="1"/>
</svg>
"""

if __name__ == "__main__":
    with open(sys.argv[1], "w") as f:
        f.write(build(sys.argv[2] if len(sys.argv) > 2 else "mint"))
