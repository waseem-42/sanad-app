"""The Cloud identity (2026-12-03): brand.py draws the icons; pages and manifests point at files that exist."""
import json
import re
from pathlib import Path

import brand
from drive import drive

WEB = Path(__file__).resolve().parents[2] / "web"


def test_icon_shape():
    im = brand.image(64)
    assert im.size == (64, 64) and im.mode == "RGBA"
    assert im.getpixel((32, 4))[:3] == (0x4c, 0x9a, 0xff)        # the blue tile
    assert min(im.getpixel((20, 46))[:3]) >= 240                  # the cloud's body (white, anti-aliased)
    assert im.getpixel((0, 0))[3] < 40                            # rounded corner: see-through


def test_every_mood_draws():
    for m in brand.MOODS:
        assert brand.image(32, m).size == (32, 32)
    assert brand.image(48, tile=None).getpixel((0, 0))[3] == 0


def test_voice_typing_icon_is_green():
    assert brand.keyboard(64).getpixel((32, 6)) == (0x4c, 0xd3, 0x88, 255)


def test_app_icon_is_the_character():
    """Both apps (Sanad.exe, Sanad Pocket) wear the character: the blue cloud with eyes, no tile around it."""
    im = brand.character(64)
    assert im.getpixel((0, 0))[3] == 0 and im.getpixel((63, 4))[3] == 0      # no tile: see-through corners
    assert im.getpixel((32, 46))[:3] == (0x4c, 0x9a, 0xff)                   # Sanad Blue body
    assert any(max(im.getpixel((x, 33))[:3]) < 40 for x in range(24, 30))    # a dark eye


def test_brand_files_are_there():
    for name in ("icon-16.png", "icon-32.png", "icon-180.png", "icon-192.png", "icon-512.png", "maskable-512.png",
                 "sanad.ico", "app-foreground.png", "icon.svg", "cloud.svg", "cloud-body.png", "cloud-body-dim.png"):
        assert (WEB / "brand" / name).is_file(), f"run: python hub/brand.py ({name})"


def test_manifests_point_at_real_icons():
    for name in ("admin.webmanifest", "pocket.webmanifest"):
        m = json.loads((WEB / name).read_text(encoding="utf-8"))
        assert m["icons"] and m["start_url"] in ("/admin", "/pocket")
        for icon in m["icons"]:
            assert (WEB / icon["src"].lstrip("/")).is_file(), icon["src"]


def test_theme_fonts_are_served_by_drive_too():
    """Every font theme.css names is a local file AND on the Drive server's whitelist (its pages use theme.css)."""
    css = (WEB / "theme.css").read_text(encoding="utf-8")
    fonts = set(re.findall(r"url\(/(fonts/[\w.-]+\.woff2)\)", css))
    assert len(fonts) >= 6
    src = (Path(drive.__file__).parent / "drive_routes.py").read_text(encoding="utf-8")
    for f in fonts:
        assert (WEB / f).is_file(), f
        assert f'"{f}"' in src, f"add {f} to drive.py theme_files (drive_routes.py)"
