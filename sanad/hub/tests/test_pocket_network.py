"""Sanad Pocket → Network (2026-12-07, user: "in the phone add the same thing from the PC app"): Admin → PC → Network on
the S22. Static checks: the page has the three sections and their states, pocket-net.js is plain ES2017 with no
alert/confirm, draws only shared icons, talks only to the endpoints /admin already uses, asks before Block / Remove,
and the hub serves it with a cache-busting ?v= like pocket.js."""
import re
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent.parent / "web"
JS = (WEB / "pocket-net.js").read_text(encoding="utf-8")
HTML = (WEB / "pocket.html").read_text(encoding="utf-8")
CSS = (WEB / "pocket.css").read_text(encoding="utf-8")
ICONS = set(re.findall(r"^\s*(\w+): '", (WEB / "icons.js").read_text(encoding="utf-8"), re.M))


def _code_only(code: str) -> str:
    return re.sub(r"/\*.*?\*/|//[^\n]*|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'", "", code, flags=re.S)


def test_tab_and_sections_are_in_the_page():
    assert 'data-tab="network"' in HTML and 'id="tab-network"' in HTML
    for sec in ("devices", "sites", "ports"):
        assert f'data-v="{sec}"' in HTML and f'class="ntpane" data-sec="{sec}"' in HTML
    for el in ("nt-login", "nt-quick", "nt-form", "nt-remember", "nt-address", "nt-state", "nt-retry", "nt-who",
               "nt-list", "nt-empty", "nt-query", "nt-offline", "nt-st-form", "nt-st-list", "nt-pf-form", "nt-pf-list",
               "nt-pf-proto", "nt-pf-fw", "nt-pf-others"):
        assert f'id="{el}"' in HTML, el
    assert HTML.index('src="/pocket.js"') < HTML.index('src="/pocket-net.js"')


def test_plain_es2017_and_no_browser_dialogs():
    code = _code_only(JS)
    assert not re.search(r"\?\.(?!\d)", code) and "??" not in code
    assert not re.search(r"^\s*(import|export)\s", code, re.M)
    assert not re.search(r"\b(alert|confirm|prompt)\s*\(", code)
    assert not re.search(r"<(path|rect|circle|polyline|line)\b", JS)
    for name in set(re.findall(r'svg\("(\w+)"\)', JS)):
        assert name in ICONS, name


def test_only_the_admin_network_endpoints():
    urls = set(re.findall(r'"(/api/[^"]*)"', JS)) - {"/api/admin/"}   # "/api/admin/" + (router | sites)
    assert urls <= {"/api/admin/router", "/api/admin/sites", "/api/admin/ports", "/api/admin/router/",
                    "/api/admin/sites/", "/api/admin/ports/", "/api/admin/router/login", "/api/admin/router/forget",
                    "/api/admin/router/logout", "/api/admin/router/address", "/api/admin/router/rename",
                    "/api/admin/sites/block", "/api/admin/ports/add", "/api/admin/ports/enable"}, urls


def test_block_and_remove_ask_first():
    assert re.search(r'P\.ask\("Block "', JS) and re.search(r'P\.ask\("Remove "', JS)


def test_icon_buttons_have_labels_and_targets_are_48px():
    for m in re.finditer(r'<button class="b icon[^"]*"[^>]*>', JS):
        assert "aria-label" in m.group(0)
    start = CSS.index("/* Network tab")
    for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", CSS[start:]):
        last = [re.split(r"[\s>+~]+", s.strip())[-1] for s in sel.split(",") if s.strip()]
        if not any(re.search(r"(\.b\b|button|input|select)", x) for x in last):
            continue
        for prop, px in re.findall(r"(?:^|;)\s*(min-height|height|width|min-width):\s*(\d+)px", body):
            assert int(px) >= 48, f"{sel.strip()} {prop}: {px}px"


def test_hub_serves_it_with_a_version():
    from fastapi.testclient import TestClient
    import server
    r = TestClient(server.app, client=("127.0.0.1", 50000)).get("/pocket", headers={"host": "localhost"})
    assert r.status_code == 200
    assert re.search(r'src="/pocket-net\.js\?v=\d+"', r.text)
