"""Checks on the source files themselves (things that bit us before)."""
import re
from pathlib import Path

import pytest

from conftest import HUB_CODE, hub_file

HUB = Path(__file__).resolve().parent.parent
WEB = HUB.parent / "web"
PY = HUB_CODE + sorted((HUB / "tests").glob("*.py"))


@pytest.mark.parametrize("path", PY, ids=lambda p: p.name)
def test_no_backspace_bytes(path):
    """The Bash tool once turned `\\b` in a heredoc into a real backspace (0x08): a regex silently never matched."""
    assert b"\x08" not in path.read_bytes()


@pytest.mark.parametrize("path", HUB_CODE, ids=lambda p: p.name)
def test_httpx_clients_share_one_tls_context(path):
    """A new httpx client builds its TLS context (certifi's whole bundle, ~150-200 ms) on the event loop unless given
    httpssl.SSL. /admin's model status did that every few seconds: the hub froze ~200 ms every 10 s and the PC sound
    on the phone stuttered (2026-12-09)."""
    if path.name == "eval_jarvis.py":
        return
    code = path.read_text(encoding="utf-8")
    bare = [m.group(0) for m in re.finditer(r"httpx\.(?:Async)?Client\([^)]*\)?", code) if "verify=" not in m.group(0)]
    assert not bare, f"pass verify=httpssl.SSL: {bare}"


@pytest.mark.parametrize("name", ["app.js", "icons.js"])
def test_phone_js_is_es2017(name):
    """The phone page must run on the A7's Chrome 64: no optional chaining, no ?? (and no modules)."""
    code = (WEB / name).read_text(encoding="utf-8")
    code = re.sub(r"/\*.*?\*/|//[^\n]*|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'", "", code, flags=re.S)
    assert not re.search(r"\?\.(?!\d)", code), "optional chaining (?.)"
    assert "??" not in code, "nullish coalescing (??)"
    assert not re.search(r"^\s*(import|export)\s", code, re.M), "ES modules"


def test_tests_press_no_real_keys(no_real_pc):
    """The guard in conftest.py: a hotkey from a test is recorded, never sent to Windows."""
    from pc import actions
    assert actions.hotkey("alt+f4") == "Pressed Alt+F4."
    assert no_real_pc and all(vk == 0x12 or vk == 0x73 for vk, _ in no_real_pc)
    assert actions.type_text("hi") == "Typed." and no_real_pc[-1][0] == "text"
    assert actions.run("open_url", {"url": "https://example.com"}).startswith("(test)")


def test_actions_press_keys_in_one_place():
    """Real key presses / typing only in actions._keybd / _send_input, so the test guard covers them all."""
    code = hub_file("actions.py").read_text(encoding="utf-8")
    assert code.count("keybd_event(") == 1 and code.count("SendInput(") == 1


def test_fat32_card_skips_4gb_files(monkeypatch):
    """J6 card is FAT32 (2026-11-22): a 4 GB+ file must go to the phone's own storage or fail cleanly, never the card."""
    from drive import phonestore
    monkeypatch.setattr(phonestore, "vols", lambda: [("int", "/i"), ("card", "/c")])
    monkeypatch.setitem(phonestore._card, "fat32", True)
    monkeypatch.setattr(phonestore, "room", lambda v: {"int": 1 * 1024 ** 3, "card": 30 * 1024 ** 3}[v])
    assert phonestore.pick_vol(2 * 1024 ** 3) == "card"
    with pytest.raises(phonestore.PhoneError, match="FAT32"):
        phonestore.pick_vol(5 * 1024 ** 3)
    monkeypatch.setitem(phonestore._card, "fat32", False)
    assert phonestore.pick_vol(5 * 1024 ** 3) == "card"
