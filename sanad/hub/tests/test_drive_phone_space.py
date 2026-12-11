"""Drive's share of the desk phone's storage: auto, all, or any GB up to the phone's size (2026-12-05, user: "let me
put it all the storage so I can put how much I would")."""
import pytest

from drive import phonestore
from routes import routes_net
import server as S


@pytest.fixture
def drive_settings(monkeypatch):
    saved = []
    monkeypatch.setitem(S.settings, "drive", dict(S.settings.get("drive", {}), phone_gb="auto"))
    monkeypatch.setattr(S, "save_settings", lambda s: saved.append(dict(s["drive"])))
    monkeypatch.setattr(routes_net.device, "current", lambda: {"data_gb": 23.6, "name": "Test phone"})
    monkeypatch.setattr(phonestore, "QUOTA_AUTO", True)
    monkeypatch.setattr(phonestore, "QUOTA_ALL", False)
    monkeypatch.setattr(phonestore, "QUOTA", 5 * 1024 ** 3)
    return saved


def test_all_uses_the_whole_phone(drive_settings):
    assert "all of the phone" in routes_net.set_phone_gb("all")
    assert S.settings["drive"]["phone_gb"] == "all" and drive_settings
    assert phonestore.QUOTA_ALL and phonestore.quota(100) == 100        # room() still keeps INT_RESERVE free


def test_any_amount_up_to_the_phone(drive_settings):
    assert "17.5 GB" in routes_net.set_phone_gb(17.5)
    assert S.settings["drive"]["phone_gb"] == 17.5
    assert phonestore.quota(10 ** 12) == int(17.5 * 1024 ** 3)
    assert "10 GB" in routes_net.set_phone_gb("10 GB")
    with pytest.raises(ValueError):
        routes_net.set_phone_gb(30)                                      # bigger than this phone
    with pytest.raises(ValueError):
        routes_net.set_phone_gb("lots")


def test_auto_is_half_again(drive_settings):
    routes_net.set_phone_gb("all")
    routes_net.set_phone_gb("auto")
    assert S.settings["drive"]["phone_gb"] == "auto"
    assert not phonestore.QUOTA_ALL and phonestore.quota(100) == 50
