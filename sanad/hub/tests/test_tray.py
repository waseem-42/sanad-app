"""tray.desktop_args: the tray opens any /admin section in the Sanad window with --page=<section>."""
import tray


def test_sections_become_page_arguments():
    assert tray.desktop_args("/admin") == []
    assert tray.desktop_args("/admin#share") == ["--page=share"]
    assert tray.desktop_args("/admin#voice") == ["--page=voice"]


def test_odd_hashes_are_dropped():
    for path in ("/admin#", "/admin#a b", "/admin#--dev", "/admin#x&y", "/admin#" + "a" * 40, "/admin#1abc"):
        assert tray.desktop_args(path) == []
