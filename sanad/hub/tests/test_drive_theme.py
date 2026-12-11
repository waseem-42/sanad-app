"""The public Drive server serves the shared look (theme.css + 3 local fonts) and nothing else of web/ (2026-11-27).
theme.css and the fonts are read from sanad/web; the upload link lives in tmp_path (box), never the user's drive."""
from starlette.testclient import TestClient

from drive import drive
from test_drive_media import box  # noqa: F401  (fixture: drive.* in a temp folder)


def client():
    return TestClient(drive.build_app())


def test_theme_and_fonts_are_served():
    c = client()
    r = c.get("/theme.css")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/css")
    assert "--t-font" in r.text
    for name in ("reddit-sans-latin.woff2", "reddit-sans-latin-ext.woff2", "jetbrains-mono-latin.woff2",
                 "baloo-bhaijaan-2-latin-700.woff2", "ibm-plex-sans-arabic-400.woff2", "ibm-plex-sans-arabic-600.woff2"):
        r = c.get("/fonts/" + name)
        assert r.status_code == 200 and r.headers["content-type"] == "font/woff2"
        assert r.content[:4] == b"wOF2"
    for name in ("icon-32.png", "icon-64.png", "icon-180.png"):      # the cloud mark (2026-12-03)
        r = c.get("/brand/" + name)
        assert r.status_code == 200 and r.headers["content-type"] == "image/png"
        assert r.content[1:4] == b"PNG"


def test_nothing_else_of_web_is_reachable():
    c = client()
    for path in ("/admin.html", "/style.css", "/app.js", "/fonts/../admin.html", "/fonts/x.woff2",
                 "/fonts/..%2Fadmin.html", "/theme.css/x", "/drive_upload.html",
                 "/brand/sanad.ico", "/brand/icon.svg", "/brand/../admin.html", "/brand/..%2Fapp.js"):
        r = c.get(path)
        assert r.status_code == 404, path
        assert "Link not found" in r.text, path


def test_pages_allow_only_same_origin_fonts_and_styles(box):  # noqa: F811
    c = client()
    rid, r = drive.req_create("Theme test", 1, 0, "pc", True, "")
    assert str(drive.REQ_FILE).startswith(str(box))
    page = c.get(f"/u/{r['token']}")
    csp = page.headers["content-security-policy"]
    assert "font-src 'self'" in csp and "style-src 'self' 'unsafe-inline'" in csp
    assert "default-src 'none'" in csp
    assert 'href="/theme.css"' in page.text
