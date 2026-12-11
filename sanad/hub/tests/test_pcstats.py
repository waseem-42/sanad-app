"""PC -> System -> Drives: the phone's storage over USB (pcstats.phone_disks), against a fake phone."""
import importlib

from drive import phonestore


def test_phone_storage_and_card_with_free_space(monkeypatch):
    from pc import pcstats
    pcstats = importlib.reload(pcstats)                  # the real function (conftest replaces it with [])
    answers = {"'/sdcard'": "4900000 4096 6200000", "'/storage/1234-ABCD'": "7600000 4096 7620000"}
    asked = []

    def sh(cmd, timeout=20):
        asked.append(cmd)
        return next(v for k, v in answers.items() if k in cmd)
    monkeypatch.setattr(phonestore, "available", lambda force=False: True)
    monkeypatch.setattr(phonestore, "card", lambda force=False: "/storage/1234-ABCD")
    monkeypatch.setattr(phonestore, "sh", sh)
    monkeypatch.setattr(phonestore, "q", lambda s: f"'{s}'")
    from phone import device
    monkeypatch.setattr(device, "current", lambda: {"name": "Galaxy J6"})
    disks = pcstats.phone_disks(max_age=0)
    assert [(d["path"], d["free"], d["total"], d["format"], d["phone"]) for d in disks] == [
        ("Phone storage", 4900000 * 4096, 6200000 * 4096, "Galaxy J6", True),
        ("Phone SD card", 7600000 * 4096, 7620000 * 4096, "Galaxy J6", True)]
    assert all(c.startswith("stat -f") for c in asked)  # only reads: no mkdir, nothing written on the phone
    n = len(asked)
    pcstats.phone_disks()                                # cached for a minute: the card polls every 2.5 s
    assert len(asked) == n


def test_no_phone_no_rows(monkeypatch):
    from pc import pcstats
    pcstats = importlib.reload(pcstats)
    monkeypatch.setattr(phonestore, "available", lambda force=False: False)
    assert pcstats.phone_disks(max_age=0) == []
