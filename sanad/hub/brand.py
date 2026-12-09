"""Sanad's look, "the Cloud" (2026-12-03): one place that draws the cloud for every icon.

The design lives in the claude.ai canvas "Sanad identity" (boards 01 Logo .. 04 In use): a soft cloud made of six
circles melted together (an SVG goo filter: blur 2.2, then alpha x22 - 9), two big eyes, Sanad Blue. This file
draws the same shape with Pillow so the Windows icon (.ico), the tray, the PWA icons and the favicons all match the
SVG the pages use (SVG_MARK / svg_icon below).

  python brand.py           writes web/brand/* (PNGs, sanad.ico, SVGs); make_exe / install_autostart call it too
  brand.image(64, "think")  a PIL image for the tray (moods: idle, listen, think, happy, sleep, alert)
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

BLUE = "#4c9aff"      # Sanad Blue: the cloud, buttons, active states
GREEN = "#4cd388"     # Sanad status green (--s-ok)
WHITE = "#ffffff"     # Cloud White
SKY = "#a9cdff"       # soft tint: hovers, cheeks, the pattern
NIGHT = "#16243a"     # splash, night mode
INK = "#0a0c0f"       # Ground: app background, the eyes

# the cloud, in the canvas's 64-unit box
CIRCLES = ((32, 35, 15), (21, 29, 10.5), (34, 22, 12), (46, 32, 10.5), (41, 45, 10), (23, 44, 10))
EYES = ((27, 33), (38, 33))                     # ellipse centres, rx 4, ry 5
SHINE = ((27.6, 34.2), (38.6, 34.2))            # the white glint in each eye, r 2.1
MOODS = ("idle", "listen", "think", "happy", "sleep", "alert")

WEB = Path(__file__).resolve().parent.parent / "web"
OUT = WEB / "brand"


def _goo(size: int, k: float, ox: float, oy: float) -> Image.Image:
    """The cloud's alpha mask: circles, blurred, then the filter's steep alpha ramp (x22 - 9)."""
    m = Image.new("L", (size, size), 0)
    d = ImageDraw.Draw(m)
    for cx, cy, r in CIRCLES:
        x, y, rr = ox + cx * k, oy + cy * k, r * k
        d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=255)
    m = m.filter(ImageFilter.GaussianBlur(2.2 * k))
    return m.point(lambda v: max(0, min(255, int((22 * v / 255 - 9) * 255))))


def _eyes(d: ImageDraw.ImageDraw, k: float, ox: float, oy: float, mood: str, eye: str, shine: str) -> None:
    def P(x, y):
        return ox + x * k, oy + y * k

    if mood in ("sleep", "happy"):                     # closed: a soft line / a happy arch
        w = max(1, round(2.2 * k))
        for cx, cy in EYES:
            x0, y0 = P(cx - 4, cy - 2.5)
            x1, y1 = P(cx + 4, cy + 3.5)
            if mood == "sleep":
                d.arc((x0, y0, x1, y1), 20, 160, fill=eye, width=w)
            else:
                d.arc((x0, y0 + 1.5 * k, x1, y1 + 1.5 * k), 200, 340, fill=eye, width=w)
        return
    rx, ry = (4.6, 5.8) if mood in ("listen", "alert") else (4, 5)
    for cx, cy in EYES:
        x, y = P(cx, cy)
        d.ellipse((x - rx * k, y - ry * k, x + rx * k, y + ry * k), fill=eye)
    dx, dy = {"think": (1.3, -2.4), "listen": (0, -0.4), "alert": (0, 0)}.get(mood, (0, 0))
    r = (2.4 if mood == "alert" else 2.1) * k
    for cx, cy in SHINE:
        x, y = P(cx + dx, cy + dy)
        d.ellipse((x - r, y - r, x + r, y + r), fill=shine)


def image(size: int, mood: str = "idle", tile: str | None = BLUE, dark: bool = False, body: str | None = None,
          face: bool = True) -> Image.Image:
    """The app icon (cloud on a rounded tile) or, tile=None, the bare cloud. dark: the alternate (blue cloud on
    black, white eyes) for the phone panel and the tray on a light taskbar. body / face=False: just the cloud's body
    in that colour (pages put live SVG eyes on it: a browser's goo filter is blotchy at small sizes).
    Drawn 4x larger, then shrunk."""
    S = max(size * 4, 256)
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    u = S / 64
    if tile:
        bg = "#000000" if dark else tile
        ImageDraw.Draw(img).rounded_rectangle((0, 0, S - 1, S - 1), radius=15 * u, fill=bg)
        k, ox, oy = 0.84 * u, 5 * u, 4 * u               # the canvas's translate(5 4) scale(.84)
    else:
        k, ox, oy = u, 0.0, 0.0
    body = body or (BLUE if dark else WHITE)
    eye, shine = (WHITE, INK) if dark else (INK, WHITE)
    cloud = Image.new("RGBA", (S, S), body)
    cloud.putalpha(_goo(S, k, ox, oy))
    img = Image.alpha_composite(img, cloud)
    if not face:
        return img.resize((size, size), Image.LANCZOS)
    face = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    _eyes(ImageDraw.Draw(face), k, ox, oy, mood, eye, shine)
    # eyes only where the cloud is (a happy arch never pokes out of the body)
    a = ImageChops.multiply(face.getchannel("A"), cloud.getchannel("A"))
    face.putalpha(a)
    img = Image.alpha_composite(img, face)
    return img.resize((size, size), Image.LANCZOS)


def character(size: int, mood: str = "idle") -> Image.Image:
    """The character on its own: the Sanad Blue cloud with dark eyes and white glints, transparent around it
    (the same cloud the pages and the Jarvis chip show). The apps' icon."""
    return image(size, mood, tile=None, body=BLUE)


def keyboard(size: int) -> Image.Image:
    """The tray's voice typing icon. The keyboard fills the tile so it reads at 16 px."""
    canvas = max(size * 4, 256)
    img = Image.new("RGBA", (canvas, canvas))
    draw = ImageDraw.Draw(img)
    unit = canvas / 64

    def box(x0, y0, x1, y1):
        return tuple(round(v * unit) for v in (x0, y0, x1, y1))

    draw.rounded_rectangle(box(0, 0, 64, 64), radius=15 * unit, fill=GREEN)
    draw.rounded_rectangle(box(6, 14, 58, 50), radius=6 * unit, fill=INK)
    for y in (20, 29):
        for x in (12, 23, 34, 45):
            draw.rectangle(box(x, y, x + 6, y + 5), fill=GREEN)
    draw.rounded_rectangle(box(19, 39, 45, 44), radius=2 * unit, fill=GREEN)
    return img.resize((size, size), Image.LANCZOS)


# ---------------------------------------------------------------- SVG (pages draw it live, moods by CSS class)
_GOO = ('<filter id="{id}" x="-20%" y="-20%" width="140%" height="140%"><feGaussianBlur in="SourceGraphic" '
        'stdDeviation="2.2" result="b"/><feColorMatrix in="b" values="1 0 0 0 0  0 1 0 0 0  0 0 1 0 0  0 0 0 22 -9"/>'
        '</filter>')


def svg_cloud(body: str = WHITE, eye: str = INK, shine: str = WHITE, fid: str = "goo") -> str:
    circles = "".join(f'<circle cx="{x}" cy="{y}" r="{r}"/>' for x, y, r in CIRCLES)
    eyes = "".join(f'<ellipse cx="{x}" cy="{y}" rx="4" ry="5" fill="{eye}"/>' for x, y in EYES)
    glints = "".join(f'<circle cx="{x}" cy="{y}" r="2.1"/>' for x, y in SHINE)
    return (_GOO.format(id=fid) + f'<g filter="url(#{fid})" fill="{body}">{circles}</g>'
            f'<g class="eyes">{eyes}<g class="look" fill="{shine}">{glints}</g></g>')


def svg_icon(dark: bool = False) -> str:
    bg, body, eye, shine = ("#000000", BLUE, WHITE, INK) if dark else (BLUE, WHITE, INK, WHITE)
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
            f'<rect width="64" height="64" rx="15" fill="{bg}"/><g transform="translate(5 4) scale(0.84)">'
            + svg_cloud(body, eye, shine, "g") + "</g></svg>")


def svg_mark() -> str:
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">' + svg_cloud(BLUE, INK, WHITE, "g")
            + "</svg>")


def write_all(out: Path = OUT) -> list[Path]:
    """Everything the pages, the PWA manifests and Windows need. Cheap (~1 s): safe to run on every install."""
    out.mkdir(parents=True, exist_ok=True)
    done = []
    for s in (16, 32, 48, 64, 180, 192, 512):
        p = out / f"icon-{s}.png"
        image(s).save(p)
        done.append(p)
    # maskable: Android crops to a circle/squircle, so the cloud sits in the middle 80 % on a full blue square
    m = Image.new("RGBA", (512, 512), BLUE)
    m.alpha_composite(image(410, tile=None), (51, 51))
    m.save(out / "maskable-512.png")
    done.append(out / "maskable-512.png")
    # the bare body for pages (live SVG eyes go on top): Sanad Blue, and the dim one for empty pages
    for name, colour in (("cloud-body.png", BLUE), ("cloud-body-dim.png", "#2e3a4d")):
        image(256, tile=None, body=colour, face=False).save(out / name)
        done.append(out / name)
    # the two apps (Sanad.exe + its shortcuts, Sanad Pocket) wear the character itself (2026-12-04, user: "make the
    # icon the character for both the apps"): the Sanad Blue cloud with its eyes, no tile, as on the pages
    ico = out / "sanad.ico"
    character(256).save(ico, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    done.append(ico)
    # Android adaptive icon foreground (108 dp canvas, launchers keep the middle 66 dp): the character in the middle,
    # on a black background layer (android/res). Without it One UI puts a legacy icon on a white blob.
    # Centred by what is drawn (the alpha box), not by the 300 px square: the cloud isn't centred in its own square,
    # and the old (66, 70) put it 7 px right and 6 px low (user, 2026-12-04: "make it in the middle").
    fg = Image.new("RGBA", (432, 432), (0, 0, 0, 0))
    ch = character(300)
    x0, y0, x1, y1 = ch.getchannel("A").getbbox()
    fg.alpha_composite(ch, (round(216 - (x0 + x1) / 2), round(216 - (y0 + y1) / 2)))
    fg.save(out / "app-foreground.png")
    done.append(out / "app-foreground.png")
    for name, text in (("icon.svg", svg_icon()), ("icon-dark.svg", svg_icon(dark=True)), ("cloud.svg", svg_mark())):
        (out / name).write_text(text, encoding="utf-8")
        done.append(out / name)
    return done


if __name__ == "__main__":
    for p in write_all():
        print(p.relative_to(WEB.parent))
