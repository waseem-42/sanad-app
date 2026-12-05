import asyncio
import json
import time
from unittest.mock import AsyncMock

import pytest

import server
import routes_admin
from brain import Brain
from starlette.websockets import WebSocketDisconnect


def panel_hub(monkeypatch):
    hub = server.UIHub()
    phone = AsyncMock()
    hub.clients.add(phone)
    monkeypatch.setattr(hub, "_save_history_soon", lambda: None)
    monkeypatch.setattr(hub, "speak", AsyncMock())
    return hub, phone


@pytest.mark.parametrize(("streamed", "route", "reader"), [(False, "gemma", ""), (True, "gemma", ""),
                                                           (False, "quick", "codex"), (True, "groq", "local")])
async def test_final_phone_reply_carries_its_own_route(monkeypatch, streamed, route, reader):
    hub, phone = panel_hub(monkeypatch)
    monkeypatch.setattr(server.commands_mod, "match", lambda text: None)
    monkeypatch.setattr(server.approvals, "snapshot", lambda: [])
    monkeypatch.setattr(server, "button_for_phrase", lambda text: None)
    fake = Brain(hub)

    async def answer(text, on_sentence):
        fake.route = route
        fake.screen_reader = reader
        fake.streamed = streamed
        if streamed:
            await on_sentence("An early sentence.")
        return "A complete answer."

    monkeypatch.setattr(fake, "handle", answer)
    monkeypatch.setattr(server, "brain", fake)
    await hub._heard("What is a pixel?", False)
    await hub.say("An unrelated announcement.")

    replies = [json.loads(call.args[0]) for call in phone.send_text.await_args_list]
    final = next(msg for msg in replies if msg.get("text") == "A complete answer.")
    assert final["type"] == "reply" and final["route"] == route and final["secs"] >= 0
    assert final.get("looked_at_screen", False) == bool(reader)
    assert final.get("source") == (reader if route == "quick" else None)
    assert all("route" not in msg for msg in replies if msg.get("partial"))
    assert "route" not in replies[-1]
    assert hub.history[-2]["route"] == route
    assert hub.history[-2].get("looked_at_screen", False) == bool(reader)
    assert hub.history[-2].get("source") == final.get("source")


async def test_admin_socket_gets_live_look_snapshot_and_changes(monkeypatch):
    hub, _ = panel_hub(monkeypatch)
    socket = AsyncMock()
    monkeypatch.setattr(server, "ui", hub)
    hub._speech_until = time.time() + 60
    await hub.screen_look(True)

    async def read_ping():
        await hub.screen_look(False)
        await hub.screen_look(True)
        await hub.screen_look(False)
        raise WebSocketDisconnect()

    socket.receive_text.side_effect = read_ping
    await routes_admin.ws_admin(socket)

    initial, speech = [call.args[0] for call in socket.send_json.await_args_list]
    assert initial == {"type": "screen_look", "active": True}
    assert speech["type"] == "talking" and 0 < speech["ms"] <= 60_000
    assert [json.loads(call.args[0])["active"] for call in socket.send_text.await_args_list] == [False, True, False]
    assert socket not in hub.admins


async def test_screen_indicator_surrounds_requested_look_even_on_cancellation(monkeypatch):
    hub, phone = panel_hub(monkeypatch)
    brain = Brain(hub)

    async def cancelled(*args):
        assert hub.screen_look_msg()["active"]
        raise asyncio.CancelledError

    monkeypatch.setattr(brain, "_read_screen", cancelled)
    with pytest.raises(asyncio.CancelledError):
        await brain.look_at_screen("What is on my screen?")
    assert [json.loads(call.args[0]) for call in phone.send_text.await_args_list] == [
        {"type": "screen_look", "active": True},
        {"type": "screen_look", "active": False},
    ]
