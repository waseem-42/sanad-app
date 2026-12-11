"""kiosk.keep_awake: puts the panel's "never" screen timeout back after Samsung lowers it (2026-11-24)."""
import pytest

from phone import kiosk


@pytest.fixture
def phone(monkeypatch):
    state = {"timeout": "600000", "cmds": []}

    def sh(cmd: str) -> str:
        state["cmds"].append(cmd)
        if cmd == "settings get system screen_off_timeout":
            return state["timeout"] + "\n"
        if cmd.startswith("settings put system screen_off_timeout "):
            state["timeout"] = cmd.split()[-1]
        return ""

    monkeypatch.setattr(kiosk, "sh", sh)
    monkeypatch.setattr(kiosk, "paused", False)
    monkeypatch.setattr(kiosk, "asleep", False)
    return state


def test_restores_never(phone):
    kiosk.keep_awake()
    assert phone["timeout"] == kiosk.NEVER


def test_leaves_never_alone(phone):
    phone["timeout"] = kiosk.NEVER
    kiosk.keep_awake()
    assert phone["cmds"] == ["settings get system screen_off_timeout"]


@pytest.mark.parametrize("flag", ["paused", "asleep"])
def test_not_while_screen_meant_off(phone, monkeypatch, flag):
    monkeypatch.setattr(kiosk, flag, True)
    kiosk.keep_awake()
    assert phone["cmds"] == [] and phone["timeout"] == "600000"


def test_adb_failure_does_nothing(phone):
    phone["timeout"] = ""            # adb failed: empty output
    kiosk.keep_awake()
    assert len(phone["cmds"]) == 1


def test_an_android_emulator_is_never_the_desk_phone(monkeypatch):
    """Testing Sanad Pocket on an emulator must not move the panel onto it (2026-12-04): emulator-5554 has no ":" in its
    name, so it looked like a USB phone when adb listed it first."""
    import subprocess
    from phone import adb_link
    listing = "List of devices attached\nemulator-5554\tdevice\na1b2c3d4e5f60718\tdevice\n"
    monkeypatch.setattr(adb_link, "adb", lambda *a, **k: subprocess.CompletedProcess(a, 0, listing, ""))
    assert adb_link._devices() == [("a1b2c3d4e5f60718", "device")]
    monkeypatch.setattr(adb_link, "_arm_wifi", lambda usb: None)
    assert adb_link.pick_transport() == "a1b2c3d4e5f60718"
