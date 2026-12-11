from datetime import datetime
from unittest.mock import AsyncMock

import pytest

import server
from routes import routes_admin
from routes import routes_share


@pytest.mark.parametrize(("serial", "linked", "expected", "tailscale_ip"), [
    ("usbserial", True, "usb", "100.64.0.9"),
    ("192.168.1.2:5555", True, "wifi", None),
    ("usbserial", False, None, None),
])
async def test_admin_connection_snapshot(monkeypatch, serial, linked, expected, tailscale_ip):
    monkeypatch.setenv("ANDROID_SERIAL", serial)
    monkeypatch.setattr(server.ui, "phone_linked", linked)
    monkeypatch.setattr(server.brain, "loaded_state", AsyncMock(return_value={"loaded": False}))
    monkeypatch.setattr(routes_share, "pocket_last_seen", 1234.0)
    monkeypatch.setattr(routes_share, "tailscale_ip", lambda: tailscale_ip)
    at = datetime(2026, 12, 4, 15, 12)
    monkeypatch.setattr(routes_admin.prayer, "upcoming", lambda n: [("Asr", at)])

    status = await routes_admin.admin_status()

    assert status["phone_transport"] == expected
    assert status["pocket_last_seen"] == 1234.0
    assert status["tailscale_up"] is bool(tailscale_ip)
    assert status["brain"]["local_model"] == server.brain.local_model
    assert status["next_prayer"] == {"name": "Asr", "at": int(at.timestamp() * 1000)}
