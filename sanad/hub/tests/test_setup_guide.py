"""Home -> Setup (setup_guide.py) and updates of installed copies (updates.py). Nothing real: conftest fakes the
downloads, installers and GitHub."""
import asyncio

import pytest

import setup_guide
import updates

ALL_DONE = {"adb": True, "devices": [("abc", "device")], "phone_linked": True, "panels": 1, "local_brain": False,
            "groq_ready": True, "claude_cli": False, "mic_source": "phone", "missing_voices": [], "ffmpeg": True,
            "autostart": True, "pocket_seen": False, "remote_password": False, "tailscale": False, "hooks": False,
            "obs": False, "pocket_url": "http://192.168.1.5:8765/pocket.apk"}


def by_id(items):
    return {s["id"]: s for s in items}


def test_new_pc_has_every_step_and_nothing_done():
    items = setup_guide.steps({"adb": True}, {"prayer": {"enabled": True, "city": "Riyadh"}})
    ids = [s["id"] for s in items]
    assert ids[:7] == ["phone", "panel", "brain", "mic", "voices", "ffmpeg", "autostart"]
    assert {"prayer", "pocket", "remote", "tailscale", "hooks", "webcam"} <= set(ids)
    assert all(not s["done"] for s in items if s["required"])
    assert not setup_guide.summary(items)["complete"]
    assert "left" in setup_guide.describe(items)


def test_all_required_done_is_complete():
    items = setup_guide.steps(ALL_DONE, {"setup": {"skipped": ["webcam"]}})
    s = setup_guide.summary(items)
    assert s["complete"] and s["required_done"] == s["required"]
    assert "Webcam" not in " ".join(s["optional_left"]) and by_id(items)["webcam"]["skipped"]
    assert setup_guide.describe(items).startswith("Sanad is fully set up")


def test_phone_warnings():
    assert "adb" in by_id(setup_guide.steps({"adb": False}, {}))["phone"]["warn"]
    assert "Allow" in by_id(setup_guide.steps({"adb": True, "devices": [("x", "unauthorized")]}, {}))["phone"]["warn"]


def test_groq_key_is_checked_and_never_echoed(tmp_path, monkeypatch):
    key_file = tmp_path / "groq.key"
    monkeypatch.setattr(setup_guide, "GROQ_KEY_FILE", key_file)
    with pytest.raises(ValueError):
        setup_guide.save_groq_key("not a key")
    key = "gsk_" + "A1b2" * 10
    text = setup_guide.save_groq_key(key)
    assert key_file.read_text(encoding="utf-8").strip() == key and key not in text


def test_actions_save_settings_and_never_touch_the_pc():
    settings, saved = {}, []
    asyncio.run(setup_guide.act("prayer_ok", {}, settings, saved.append))
    asyncio.run(setup_guide.act("skip", {"id": "webcam"}, settings, saved.append))
    asyncio.run(setup_guide.act("finish", {}, settings, saved.append))
    assert settings["setup"] == {"confirmed": ["prayer"], "skipped": ["webcam"], "done": True} and len(saved) == 3
    assert "Windows" in asyncio.run(setup_guide.act("autostart", {}, settings, saved.append))   # _run is faked
    with pytest.raises(ValueError):
        asyncio.run(setup_guide.act("format_disk", {}, settings, saved.append))


def test_updates_only_for_installed_copies(tmp_path, monkeypatch):
    monkeypatch.setattr(updates, "VERSION_FILE", tmp_path / "VERSION")
    assert not updates.info()["installed"] and "source" in updates.install()
    (tmp_path / "VERSION").write_text("1.0.1\n", encoding="utf-8")
    monkeypatch.setattr(updates, "_fetch", lambda: {"tag_name": "v1.2.0", "body": "news", "html_url": "https://x",
                        "assets": [{"name": "Sanad-Setup.exe", "browser_download_url": "https://x/Sanad-Setup.exe"}]})
    i = updates.check()
    assert i["available"] and i["latest"] == "1.2.0" and "1.2.0 is out" in updates.describe(i)
    launched = []
    monkeypatch.setattr(updates, "_launch", launched.append)
    monkeypatch.setattr(updates, "_download", lambda url, target: target.write_bytes(b"exe"))
    assert "Updating to Sanad 1.2.0" in updates.install() and launched
    updates.state["installing"] = False


def test_update_refuses_a_bad_checksum(tmp_path, monkeypatch):
    monkeypatch.setattr(updates, "VERSION_FILE", tmp_path / "VERSION")
    (tmp_path / "VERSION").write_text("1.0.0", encoding="utf-8")
    monkeypatch.setattr(updates, "_fetch", lambda: {"tag_name": "v2.0.0", "assets": [
        {"name": "Sanad-Setup.exe", "browser_download_url": "https://x/s.exe", "digest": "sha256:" + "0" * 64}]})
    updates.check()
    launched = []
    monkeypatch.setattr(updates, "_launch", launched.append)
    monkeypatch.setattr(updates, "_download", lambda url, target: target.write_bytes(b"tampered"))
    assert "checksum" in updates.install() and not launched


@pytest.mark.parametrize("a,b,newer", [("1.1.0", "1.0.9", True), ("1.0.0", "1.0.0", False), ("1.10.0", "1.9.9", True),
                                       ("", "1.0.0", False)])
def test_version_compare(a, b, newer):
    assert updates.newer(a, b) is newer
