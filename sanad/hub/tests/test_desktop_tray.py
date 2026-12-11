"""Sanad Windows app + tray: the tray never raises from a click, and the native app keeps its recovery paths."""
import re
from pathlib import Path

from pc import tray

CS = (Path(__file__).resolve().parents[2] / "desktop" / "SanadDesktop.cs").read_text(encoding="utf-8")


def test_open_app_falls_back_when_the_exe_fails(monkeypatch):
    started = []

    def popen(args, **kw):
        started.append(args)
        if len(started) == 1:
            raise OSError("no exe")
        return object()

    monkeypatch.setattr(tray.os.path, "isfile", lambda p: True)
    monkeypatch.setattr(tray.subprocess, "Popen", popen)
    monkeypatch.setattr(tray, "edge", lambda: "msedge.exe")
    tray.open_app("/admin#voice")                       # must not raise
    assert started[0][-1] == "--page=voice" and started[1][0] == "msedge.exe"


def test_open_app_swallows_total_failure(monkeypatch):
    def boom(*a, **k):
        raise OSError("nothing works")

    monkeypatch.setattr(tray.os.path, "isfile", lambda p: False)
    monkeypatch.setattr(tray, "edge", lambda: None)
    monkeypatch.setattr(tray.os, "startfile", boom, raising=False)
    tray.open_app()


def test_menu_action_errors_are_caught():
    src = (Path(tray.__file__).parent / "traymenu.py").read_text(encoding="utf-8")
    assert re.search(r"try:[^\n]*\n\s+callbacks\[index - 1\]\(self\)\n\s+except Exception", src)


def test_desktop_recovery_paths_exist():
    for needle in ("LoadTimeout", "initRetryIn", "Backoff = {", "OnProcessFailed", "RecreateWebView",
                   "WebView2RuntimeNotFoundException", "GetRuntime", "--page="):
        assert needle in CS, needle
    assert re.search(r"Backoff = \{[^}]*10 \}", CS)       # capped at 10 s
    assert "AccessibleName = choice.Label" in CS          # the screen's buttons are named for screen readers


def test_desktop_async_voids_never_leave_checking_stuck():
    assert CS.count("finally { checking = false; }") == 2
