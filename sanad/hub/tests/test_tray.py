"""tray.desktop_args: the tray opens any /admin section in the Sanad window with --page=<section>."""
from pc import tray


def test_sections_become_page_arguments():
    assert tray.desktop_args("/admin") == []
    assert tray.desktop_args("/admin#share") == ["--page=share"]
    assert tray.desktop_args("/admin#voice") == ["--page=voice"]


def test_odd_hashes_are_dropped():
    for path in ("/admin#", "/admin#a b", "/admin#--dev", "/admin#x&y", "/admin#" + "a" * 40, "/admin#1abc"):
        assert tray.desktop_args(path) == []


def test_status_lines():
    lines = tray.status_lines("idle", False, {"phone": True, "wifi": False, "waiting": 0})
    assert lines == {"jarvis": "Jarvis · Ready · Talk mode", "phone": "Phone · connected by USB", "waiting": ""}
    lines = tray.status_lines("listen", True, {"phone": True, "wifi": True, "waiting": 2})
    assert lines["jarvis"] == "Jarvis · Listening · Type mode"
    assert lines["phone"] == "Phone · connected by Wi-Fi"
    assert lines["waiting"] == "Claude / Codex: 2 waiting for you"
    assert tray.status_lines("sleep", False, {"phone": False, "waiting": 1})["waiting"] == "Claude / Codex is waiting for you"
    assert tray.status_lines("idle", False, {})["phone"] == ""          # no status: the phone line is hidden


def test_voice_typing_mood_takes_priority_until_dictation_ends():
    assert tray.mood_for("recording", False, False) == "listen"
    mood = tray.mood_for("dictating", True, True)
    assert mood == "dictate"
    assert tray.status_lines(mood, False, {})["jarvis"] == "Jarvis · Voice typing · Talk mode"
    assert tray.mood_for("idle", False, False) == "idle"
    assert tray.mood_for("off", False, True) == "happy"


def test_sections_are_safe_pages():
    for _name, tab in tray.SECTIONS:
        assert tray.desktop_args(f"/admin#{tab}") == [f"--page={tab}"]


def test_look_colours_status_lines():
    assert tray.look("Jarvis · Listening · Talk mode") == ("", "listen", "status")
    assert tray.look("Phone · connected by Wi-Fi")[1] == "warn"
    assert tray.look("Phone · not connected")[1] == "bad"
    assert tray.look("Claude / Codex is waiting for you")[1] == "orange"
    assert tray.look("Quit Sanad")[0] and tray.look("Quit Sanad")[2] == ""


def test_dark_menu_uses_the_app_colours():
    from pc import traymenu
    assert traymenu.PALETTE["bg"] == "#0e0f12" and traymenu.PALETTE["accent"] == "#4c9aff"
    assert traymenu._hex("#4c9aff") == 0xff9a4c
