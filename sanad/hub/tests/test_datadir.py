"""The data folder (review step 3.4b, 2026-12-10): runtime state moved from sanad/ into sanad/data/ by datadir.migrate()
at hub start. Everything here runs in temp folders: `old` plays sanad/, `old / "data"` plays sanad/data/."""
import json
import logging
import os
import sys
from pathlib import Path

import pytest

import config
import datadir


@pytest.fixture
def place(tmp_path, monkeypatch):
    """(old, new): a fake sanad/ and its data folder; datadir.path() follows them."""
    old, new = tmp_path / "sanad", tmp_path / "sanad" / "data"
    old.mkdir()
    monkeypatch.setattr(datadir, "OLD_DIR", old)
    monkeypatch.setattr(datadir, "DATA_DIR", new)
    monkeypatch.setattr(datadir, "REPORT", [])
    monkeypatch.setattr(datadir, "ran", False)
    return old, new


def fill_old(old: Path) -> dict:
    """A used install: settings, buttons, a key, a Drive file, Jarvis's history. Returns name -> content."""
    files = {"settings.json": '{"talk_mode": "type"}', "buttons.json": "[]", "groq.key": "test-not-a-key",
             "drive/report.pdf": "pdf", "drive/sub/a.txt": "a", ".jarvis/history.json": "[]", "me/Folder structure.md": "x"}
    for rel, text in files.items():
        (old / rel).parent.mkdir(parents=True, exist_ok=True)
        (old / rel).write_text(text, encoding="utf-8")
    return files


def test_tests_never_see_the_real_data_folder():
    real = Path(__file__).resolve().parents[2]                # sanad/
    assert os.environ.get("SANAD_DATA_DIR")
    assert config.DATA_DIR != real / "data" and datadir.OLD_DIR != real          # nor the old sanad/* files
    for name in ("SETTINGS_FILE", "BUTTONS_FILE", "DRIVE_DIR", "REMOTE_KEY_FILE", "JARVIS_CWD", "PROVIDER_DIR"):
        assert config.DATA_DIR in getattr(config, name).parents, name


def test_every_runtime_path_in_config_is_a_migrated_item():
    """A new runtime file in config.py must be in datadir.ITEMS, or an existing install would never move it."""
    under = {name: v for name, v in vars(config).items()
             if isinstance(v, Path) and name.isupper() and config.DATA_DIR in v.parents}
    assert len(under) >= 35
    for name, p in under.items():
        assert p.relative_to(config.DATA_DIR).parts[0] in datadir.ITEMS, name
    assert len(set(datadir.ITEMS)) == len(datadir.ITEMS)
    assert not any(n in datadir.ITEMS for n in ("logs", "hub", "web", "adhan", "models", "phone", "desktop"))


def test_fresh_install_moves_nothing_and_makes_nothing(place):
    old, new = place
    assert datadir.migrate() == [] and datadir.ran
    assert not new.exists()
    assert datadir.path("settings.json") == new / "settings.json"


def test_full_migration_moves_everything_once(place):
    old, new = place
    files = fill_old(old)
    assert datadir.path("settings.json") == old / "settings.json"     # before: used from the old place
    out = datadir.migrate()
    for rel, text in files.items():
        assert (new / rel).read_text(encoding="utf-8") == text
        assert not (old / rel).exists()
    for top in ("settings.json", "buttons.json", "groq.key", "drive", ".jarvis", "me"):
        assert not (old / top).exists()
    moved = [t for lvl, t in out if "moved" in t]
    assert len(moved) == 6 and all(lvl == "warning" for lvl, t in out if "moved" in t)
    assert out[-1] == ("info", f"data folder: done, everything is in {new}")
    assert datadir.REPORT == out
    assert "test-not-a-key" not in " ".join(t for _, t in out)          # never a key's value in the log
    assert datadir.path("settings.json") == new / "settings.json"
    assert datadir.leftovers() == []
    assert datadir.migrate() == []                                      # idempotent: a second start does nothing


def test_destination_that_exists_is_never_overwritten(place):
    old, new = place
    (old / "settings.json").write_text('{"real": 1}', encoding="utf-8")
    new.mkdir()
    (new / "settings.json").write_text('{"other": 2}', encoding="utf-8")
    (old / "reminders.json").write_text("[]", encoding="utf-8")
    out = datadir.migrate()
    assert json.loads((old / "settings.json").read_text()) == {"real": 1}
    assert json.loads((new / "settings.json").read_text()) == {"other": 2}
    assert any(lvl == "warning" and "settings.json is in both places" in t for lvl, t in out)
    assert (new / "reminders.json").exists() and not (old / "reminders.json").exists()   # the rest still moves
    assert datadir.path("settings.json") == new / "settings.json"
    assert datadir.leftovers() == ["settings.json"]
    assert datadir.migrate()[0][1].startswith("data folder: settings.json is in both places")   # said every start


def test_an_empty_folder_made_too_early_gives_way(place):
    old, new = place
    (old / "drive").mkdir()
    (old / "drive" / "a.txt").write_text("a", encoding="utf-8")
    (new / "drive").mkdir(parents=True)
    assert datadir.path("drive") == old / "drive"                      # the empty new one doesn't count
    datadir.migrate()
    assert (new / "drive" / "a.txt").read_text() == "a" and not (old / "drive").exists()


def test_a_half_done_migration_finishes_next_start(place):
    """Interrupted (power cut, or a failure) after some items: they are in data/, the rest still in sanad/."""
    old, new = place
    fill_old(old)
    new.mkdir()
    os.rename(old / "settings.json", new / "settings.json")
    os.rename(old / "drive", new / "drive")
    assert datadir.path("settings.json") == new / "settings.json"
    assert datadir.path(".jarvis") == old / ".jarvis"                  # not moved yet: used from the old place
    out = datadir.migrate()
    assert len([t for _, t in out if "moved" in t]) == 4
    assert (new / "drive" / "sub" / "a.txt").exists() and (new / ".jarvis" / "history.json").exists()
    assert datadir.leftovers() == []


def test_a_failed_move_stops_and_the_rest_keeps_working_from_the_old_place(place, monkeypatch):
    old, new = place
    fill_old(old)
    real_rename = os.rename

    def rename(src, dst):
        if Path(src).name == "groq.key":
            raise PermissionError(13, "in use")
        real_rename(src, dst)
    monkeypatch.setattr(datadir.os, "rename", rename)
    out = datadir.migrate()
    assert out[-1][0] == "error" and "moving groq.key failed" in out[-1][1] and "stopped here" in out[-1][1]
    assert not any("done" in t for _, t in out)
    assert (new / "settings.json").exists() and (new / "buttons.json").exists()   # before it: moved
    for name in ("groq.key", "drive", ".jarvis", "me"):                            # it and after it: untouched
        assert (old / name).exists() and not (new / name).exists()
        assert datadir.path(name) == old / name                                    # ...and used from there
    assert datadir.path("settings.json") == new / "settings.json"
    monkeypatch.setattr(datadir.os, "rename", real_rename)                         # next start
    datadir.migrate()
    assert datadir.leftovers() == [] and (new / "groq.key").read_text() == "test-not-a-key"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows refuses to rename a folder with an open file in it")
def test_a_folder_in_use_stops_the_migration_for_real(place):
    old, new = place
    fill_old(old)
    with open(old / "drive" / "report.pdf", "rb"):                    # an open file in Drive (a viewer has it)
        out = datadir.migrate()
    assert out[-1][0] == "error" and "moving drive failed" in out[-1][1]
    assert (old / "drive" / "report.pdf").exists() and (old / ".jarvis").exists()
    assert (new / "settings.json").exists() and (new / "me").exists()
    datadir.migrate()                                                  # closed: the next start finishes
    assert datadir.leftovers() == []


def test_settings_are_read_from_where_they_really_are(place, monkeypatch):
    """The hub never starts on defaults while the real settings sit in the other place."""
    import server
    old, new = place
    (old / "settings.json").write_text('{"talk_mode": "type"}', encoding="utf-8")
    monkeypatch.setattr(server, "SETTINGS_FILE", datadir.path("settings.json"))      # config before the migration
    assert server.load_settings()["talk_mode"] == "type"
    datadir.migrate()
    monkeypatch.setattr(server, "SETTINGS_FILE", datadir.path("settings.json"))      # config after it
    assert server.SETTINGS_FILE == new / "settings.json" and server.load_settings()["talk_mode"] == "type"


def test_hub_start_logs_the_report_and_gives_a_fresh_install_starter_buttons(place, monkeypatch, caplog):
    import server
    old, new = place
    fill_old(old)
    (old / "buttons.json").unlink()
    datadir.migrate()
    monkeypatch.setattr(server, "DATA_DIR", new)
    monkeypatch.setattr(server, "BUTTONS_FILE", new / "buttons.json")
    monkeypatch.setattr(server.drive_mod, "DRIVE_DIR", new / "drive")
    with caplog.at_level(logging.INFO, logger="hub"):
        server.data_folder()
    text = caplog.text
    assert "moved" in text and "settings.json" in text and "starter buttons" in text
    assert datadir.REPORT == []
    assert json.loads((new / "buttons.json").read_text(encoding="utf-8")) == \
        json.loads(config.STARTER_BUTTONS_FILE.read_text(encoding="utf-8"))
    (new / "buttons.json").write_text("[1]", encoding="utf-8")
    server.data_folder()                                               # never replaces the user's buttons
    assert (new / "buttons.json").read_text() == "[1]"


def test_the_data_folder_never_goes_to_github():
    import re

    import github_sync
    import public_repo
    gi = (Path(__file__).resolve().parents[3] / ".gitignore").read_text(encoding="utf-8")
    for line in ("sanad/data/", "sanad/settings.json", "sanad/buttons.json", "sanad/ports.json"):
        assert re.search(rf"(?m)^{re.escape(line)}$", gi), line
    for p in ("sanad/data/settings.json", "sanad/data/drive/a.txt", "sanad/data/me/Folder structure.md"):
        assert github_sync.FORBIDDEN.search(p) and public_repo.excluded(p, public_repo.EXCLUDE), p
