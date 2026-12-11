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
    assert ids[:8] == ["phone", "panel", "try_button", "brain", "mic", "voices", "ffmpeg", "autostart"]
    assert {"prayer", "pocket", "remote", "tailscale", "hooks", "webcam"} <= set(ids)
    assert all(not s["done"] for s in items if s["required"])
    assert not setup_guide.summary(items)["complete"]
    assert setup_guide.describe(items).startswith("Next: Plug in the desk phone")
    assert [s["id"] for s in items if s["required"]] == ["phone", "panel", "try_button"]
    assert {s["id"] for s in items if s["group"] == setup_guide.VOICE_GROUP} == {"brain", "mic", "voices", "ffmpeg"}


def test_all_required_done_is_complete():
    items = setup_guide.steps(ALL_DONE, {"setup": {"skipped": ["webcam"], "button_tried": True}})
    s = setup_guide.summary(items)
    assert s["complete"] and s["required_done"] == s["required"]
    assert "Webcam" not in " ".join(s["optional_left"]) and by_id(items)["webcam"]["skipped"]
    assert setup_guide.describe(items).startswith("Your phone panel is ready")
    assert s["next"] is None


def test_next_is_required_first_then_optional_voice_and_never_extras():
    items = setup_guide.steps(ALL_DONE, {"setup": {"skipped": ["try_button"]}})
    assert setup_guide.summary(items)["next"]["id"] == "try_button"
    facts = {**ALL_DONE, "groq_ready": False, "missing_voices": ["voice"]}
    settings = {"setup": {"button_tried": True}}
    state = setup_guide.summary(setup_guide.steps(facts, settings))
    assert state["complete"] and state["next"]["id"] == "brain"
    assert state["group"] == setup_guide.VOICE_GROUP
    settings["setup"]["skipped"] = ["brain"]
    assert setup_guide.summary(setup_guide.steps(facts, settings))["next"]["id"] == "voices"


def test_panel_press_is_saved_once_and_voice_does_not_count():
    settings, saved = {}, []
    setup_guide.record_button_press(settings, saved.append, via="voice")
    assert settings == {} and saved == []
    setup_guide.record_button_press(settings, saved.append)
    setup_guide.record_button_press(settings, saved.append)
    assert settings == {"setup": {"button_tried": True}} and len(saved) == 1
    assert by_id(setup_guide.steps({}, settings))["try_button"]["done"]


def test_phone_help_and_provider_privacy():
    items = by_id(setup_guide.steps({}, {}))
    for sid in ("phone", "panel"):
        for hint in ("allow", "other phones" if sid == "phone" else "several", "unknown", "replug", "reconnects", "no restart"):
            assert hint in items[sid]["text"].lower()
    how = " ".join(items["brain"]["how"])
    assert "Local model" in how and "cloud" in how and "depending on the URL" in how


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
    import secret_file                                  # saved encrypted for this Windows user (review step 2.7)
    assert secret_file.read(key_file) == key and key.encode() not in key_file.read_bytes() and key not in text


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


def test_a_panel_press_ticks_try_a_button():
    saved = []
    settings = {}
    setup_guide.record_button_press(settings, saved.append, "voice")     # voice doesn't count
    assert not saved
    setup_guide.record_button_press(settings, saved.append, "phone")
    setup_guide.record_button_press(settings, saved.append, "phone")     # latched: saved once
    assert settings["setup"]["button_tried"] is True and len(saved) == 1
