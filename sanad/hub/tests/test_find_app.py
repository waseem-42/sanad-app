"""actions._find_app / find_app: which Start-menu entry "open X" launches (no real launches here)."""
from pc import actions

PF = "{6D809377-6AF0-444B-8957-A3773F02200E}"      # FOLDERID_ProgramFilesX64


def _index(monkeypatch, apps: dict[str, str]):
    monkeypatch.setattr(actions, "start_apps", lambda refresh=False: apps)


def test_newest_version_wins(monkeypatch, tmp_path):
    _index(monkeypatch, {"blender 5.1": "B51", "blender 5.3": "B53", "blender 4.2": "B42"})
    assert actions._find_app("blender") == ("blender 5.3", "B53")
    assert actions._find_app("open the blender app".removeprefix("open ")) == ("blender 5.3", "B53")


def test_uninstalled_version_skipped(monkeypatch, tmp_path):
    """2026-11-28: the index still had Blender 5.1 (uninstalled), so "open Blender" launched nothing."""
    new = tmp_path / "new.exe"
    new.write_text("")
    _index(monkeypatch, {"blender 5.9": str(tmp_path / "gone.exe"), "blender 5.3": str(new)})
    assert actions._find_app("blender") == ("blender 5.3", str(new))


def test_find_app_drops_missing_program(monkeypatch, tmp_path):
    _index(monkeypatch, {"blender 5.1": str(tmp_path / "gone.exe")})
    assert actions.find_app("blender") is None


def test_app_missing():
    assert not actions.app_missing("Microsoft.WindowsCalculator_8wekyb3d8bbwe!App")
    assert not actions.app_missing("Chrome")
    assert not actions.app_missing("{F38BF404-1D43-42F2-9305-67DE0B28FC23}\\explorer.exe")   # FOLDERID_Windows
    assert actions.app_missing(PF + "\\Blender Foundation\\Blender 0.1\\blender-launcher.exe")
    assert not actions.app_missing(PF + "\\Blender Foundation") # not an exe
