"""Only Sanad's own phone is used (2026-12-05, user: "when I plug any phone it puts me in Sanad web; sometimes I plug
my S22 to do stuff with it, not for Sanad"). adb is faked: nothing here talks to a real phone."""
import json
import subprocess

import pytest

from phone import adb_link
from phone import device


class FakeAdb:
    def __init__(self, devices):
        self.devices, self.calls = devices, []

    def __call__(self, *args, timeout=10):
        self.calls.append(args)
        out = ""
        if args[:1] == ("devices",):
            out = "List of devices attached\n" + "".join(f"{s}\t{st}\n" for s, st in self.devices)
        return subprocess.CompletedProcess(args, 0, out, "")


@pytest.fixture
def phones(tmp_path, monkeypatch):
    prof = tmp_path / "phone_profile.json"
    monkeypatch.setattr(adb_link, "PHONE_PROFILE_FILE", prof)
    monkeypatch.setattr(device, "PROFILE_FILE", prof)
    monkeypatch.setattr(adb_link, "WIFI_FILE", tmp_path / "phone_wifi.json")
    monkeypatch.setattr(adb_link, "_desk_cache", (None, 0.0))
    monkeypatch.setattr(adb_link, "_others", {})
    monkeypatch.setattr(adb_link, "_armed", {"J6"})               # skip the Wi-Fi arming step
    monkeypatch.setattr(adb_link, "_wifi_ip", None)
    monkeypatch.setenv("ANDROID_SERIAL", "x")

    def use(devs, desk=""):
        prof.write_text(json.dumps({"desk": desk} if desk else {}), encoding="utf-8")
        fake = FakeAdb(devs)
        monkeypatch.setattr(adb_link, "adb", fake)
        return fake
    return use


def test_another_phone_is_left_alone(phones):
    fake = phones([("S22", "device")], desk="J6")
    assert adb_link.pick_transport() is None                   # the S22 is never Sanad's transport
    assert adb_link.others() == ["S22"]
    assert not any("S22" in a for c in fake.calls for a in c)  # nothing was run on it (no tcpip, no shell)
    adb_link._use(None)
    import os
    assert os.environ["ANDROID_SERIAL"] == "J6"                # a stray `adb shell` can't land on the S22


def test_the_desk_phone_is_picked_next_to_another(phones):
    phones([("S22", "device"), ("J6", "device")], desk="J6")
    assert adb_link.pick_transport() == "J6"
    assert adb_link.others() == ["S22"]


def test_first_setup_takes_the_first_phone_and_remembers_it(phones):
    phones([("J6", "device")])
    assert adb_link.pick_transport() == "J6"
    device.remember({"serial": "J6", "name": "Galaxy J6"})
    assert device.desk() == "J6"
    device.remember({"serial": "S22", "name": "S22"})          # a later probe never changes the desk phone
    assert device.desk() == "J6"


def test_wifi_fallback_only_for_the_desk_phone(phones):
    phones([], desk="J6")
    adb_link.WIFI_FILE.write_text(json.dumps({"ip": "192.168.1.9", "serial": "S22"}), encoding="utf-8")
    assert not adb_link._wifi_is_desk()
    adb_link.WIFI_FILE.write_text(json.dumps({"ip": "192.168.1.8", "serial": "J6"}), encoding="utf-8")
    assert adb_link._wifi_is_desk()


def test_choosing_another_phone(phones):
    phones([("S22", "device")], desk="J6")
    device.set_desk("S22")
    assert adb_link.desk() == "S22" and adb_link.pick_transport() == "S22"
