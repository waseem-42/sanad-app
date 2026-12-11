"""Buttons (stream deck): folders, multi-step buttons, two states, long press, live values (deck.py + the press path
in routes_phone.py, with server.py replaced by a stub: it can't be imported in tests). Nothing runs on the PC:
conftest.no_real_pc records keys / typing and fakes every open/close/volume/lock action."""
import asyncio
import json
import sys
import types

import pytest

from pc import actions
from pc import deck

ALLOWED = sorted([*actions.ACTIONS, "webcam_mode", "dictation", "phone_audio", "soundboard", "play_sound", "stop_sounds"])

# the user's real buttons.json (2026-11-23), before any of the new fields existed
OLD = [
    {"id": "chrome", "label": "Chrome", "icon": "globe", "action": "open_app", "args": {"name": "Google Chrome"}},
    {"id": "projects", "label": "Projects", "icon": "folder", "action": "open_path", "args": {"path": "C:\\Projects"}},
    {"id": "mute", "label": "Mute", "icon": "mute", "action": "media", "args": {"key": "mute", "times": 1}},
    {"id": "dictation", "label": "Dictation", "icon": "mic", "action": "dictation", "args": {}},
    {"id": "soundboard", "label": "Soundboard", "icon": "pads", "action": "soundboard", "args": {},
     "say": "soundboard, sound board"},
]

TREE = [
    {"id": "games", "label": "Games", "icon": "game", "action": "folder", "args": {}, "color": "purple", "buttons": [
        {"id": "steam", "label": "Steam", "icon": "game", "action": "open_app", "args": {"name": "Steam"}, "say": "open steam now"},
        {"id": "more", "label": "More", "icon": "folder", "action": "folder", "args": {}, "buttons": [
            {"id": "deep", "label": "Deep", "icon": "dot", "action": "lock_pc", "args": {}}]}]},
    {"id": "standup", "label": "Stand-up", "icon": "chat", "action": "steps", "args": {"steps": [
        {"action": "hotkey", "args": {"keys": "ctrl+shift+m"}},
        {"action": "wait", "args": {"seconds": 0}},
        {"action": "type_text", "args": {"text": "hi"}}]}},
    {"id": "mic", "label": "Mic", "icon": "mic", "action": "hotkey", "args": {"keys": "ctrl+shift+m"},
     "state": "toggle", "on": {"label": "Muted", "icon": "mute", "color": "red"},
     "hold": {"action": "media", "args": {"key": "mute", "times": 1}}},
    {"id": "cam", "label": "Webcam", "icon": "camera", "action": "webcam_mode", "args": {"on": True},
     "state": "webcam", "on_action": {"action": "webcam_mode", "args": {"on": False}}},
    {"id": "load", "label": "CPU {cpu}% {time}", "icon": "monitor", "action": "hotkey", "args": {"keys": "ctrl+shift+esc"}},
]


# ---------------------------------------------------------------- saving
def test_old_buttons_load_unchanged():
    """An old buttons.json saves back exactly as it was, and the phone gets the same {id, label, icon} as before."""
    assert deck.clean(json.loads(json.dumps(OLD)), ALLOWED) == OLD
    assert deck.phone_view(OLD, {}) == [{k: b[k] for k in ("id", "label", "icon")} for b in OLD]


def test_clean_keeps_the_new_fields():
    out = deck.clean(json.loads(json.dumps(TREE)), ALLOWED)
    assert out == TREE


def test_ids_unique_across_folders():
    items = [{"label": "Chrome", "action": "lock_pc"},
             {"label": "F", "action": "folder", "buttons": [{"label": "Chrome", "action": "lock_pc"}]}]
    out = deck.clean(items, ALLOWED)
    assert [b["id"] for b in deck.walk(out)] == ["chrome", "f", "chrome_"]


@pytest.mark.parametrize("bad,why", [
    ([{"label": "x", "action": "format_disk"}], "not allowed"),
    ([{"label": "x", "action": "lock_pc", "state": "sometimes"}], "unknown state"),
    ([{"label": "x", "action": "steps", "args": {"steps": []}}], "at least one step"),
    ([{"label": "x", "action": "steps", "args": {"steps": [{"action": "folder"}]}}], "not allowed"),
    ([{"label": "x", "action": "steps", "args": {"steps": [{"action": "steps", "args": {}}]}}], "not allowed"),
    ([{"label": "x", "action": "lock_pc", "hold": {"action": "rm_rf"}}], "long press"),
    ([{"label": "x", "action": "lock_pc", "state": "toggle", "on_action": {"action": ""}}], "no action"),
    ("not a list", "Not a list"),
])
def test_clean_refuses(bad, why):
    with pytest.raises(deck.BadButtons, match=why):
        deck.clean(bad, ALLOWED)


@pytest.mark.parametrize("placement", ["tap", "hold", "on_action"])
def test_steps_limit_preserves_all_steps_or_rejects(placement):
    steps = [{"action": "wait", "args": {"seconds": i}} for i in range(deck.MAX_STEPS)]
    sequence = {"action": "steps", "args": {"steps": steps}}
    button = {"id": "steps", "label": "Steps", "icon": "dot", "action": "lock_pc", "args": {}}
    if placement == "tap":
        button.update(sequence)
    else:
        button[placement] = sequence
        if placement == "on_action":
            button["state"] = "toggle"
    assert deck.clean([button], ALLOWED) == [button]
    steps.append({"action": "lock_pc", "args": {}})
    with pytest.raises(deck.BadButtons, match=f"at most {deck.MAX_STEPS} steps"):
        deck.clean([button], ALLOWED)


def test_folder_depth_limit():
    inner = [{"label": "leaf", "action": "lock_pc"}]
    for i in range(deck.MAX_DEPTH + 1):
        inner = [{"label": f"f{i}", "action": "folder", "buttons": inner}]
    with pytest.raises(deck.BadButtons, match="deep"):
        deck.clean(inner, ALLOWED)


def test_bad_color_and_on_look_dropped():
    out = deck.clean([{"label": "x", "action": "lock_pc", "color": "#ffffff", "state": "toggle",
                       "on": {"label": "", "color": "neon"}}], ALLOWED)
    assert "color" not in out[0] and "on" not in out[0] and out[0]["state"] == "toggle"


# ---------------------------------------------------------------- tree, states, values
def test_find_and_path():
    assert deck.find(TREE, "deep")["action"] == "lock_pc"
    assert deck.path_to(TREE, "deep") == ["games", "more"]
    assert deck.path_to(TREE, "standup") == []
    assert deck.path_to(TREE, "nope") is None


def test_pick():
    mic, cam = deck.find(TREE, "mic"), deck.find(TREE, "cam")
    assert deck.pick(mic)["action"] == "hotkey"
    assert deck.pick(mic, hold=True) == {"action": "media", "args": {"key": "mute", "times": 1}}
    assert deck.pick(mic, on=True)["action"] == "hotkey"               # no on_action: same action again
    assert deck.pick(cam, on=True) == {"action": "webcam_mode", "args": {"on": False}}
    assert deck.pick(deck.find(TREE, "steam"), hold=True)["action"] == "open_app"   # no hold: the tap action


def test_toggles_survive_a_restart(tmp_path):
    f = tmp_path / "button_states.json"
    t = deck.Toggles(f)
    assert t.flip("mic") is True and t.get("mic")
    assert deck.Toggles(f).get("mic") is True
    t.set("mic", False)
    assert deck.Toggles(f).get("mic") is False


def test_states_and_phone_view(tmp_path):
    t = deck.Toggles(tmp_path / "s.json")
    t.set("mic", True)
    st = deck.states(TREE, {"webcam": False}, t)
    assert st == {"mic": True, "cam": False}
    view = deck.phone_view(TREE, st)
    assert view[0]["color"] == "purple" and view[0]["buttons"][1]["buttons"][0]["id"] == "deep"
    assert "args" not in view[1] and "steps" not in json.dumps(view)          # actions stay on the hub
    assert view[2] == {"id": "mic", "label": "Mic", "icon": "mic", "hold": True, "state": True,
                       "on": {"label": "Muted", "icon": "mute", "color": "red"}}


def test_vars():
    assert deck.vars_used(TREE) == {"cpu", "time"}
    assert deck.fill("CPU {cpu}% · {nope}", {"cpu": 7}) == "CPU 7% · {nope}"
    assert deck.fill("{playing}", {"playing": ""}) == "–"
    v = deck.hub_vars({"cpu": 12, "ram": 40, "gpu": 3, "gpu_temp": 51, "vram_used": 2.5}, 30, False,
                      {"title": "Song", "artist": "Band"})
    assert v == {"cpu": 12, "ram": 40, "gpu": 3, "gpu_temp": 51, "vram": 2.5, "volume": 30,
                 "playing": "Song", "artist": "Band"}
    assert deck.hub_vars(None, 30, True, None)["volume"] == "muted"
    assert deck.hub_vars(None, None, None, None)["cpu"] == ""
    assert set(v) == set(deck.HUB_VARS)


# ---------------------------------------------------------------- pressing (routes_phone with a stub server)
class StubUI:
    def __init__(self):
        self.sent, self.events, self.said = [], [], []

    async def send_all(self, msg):
        self.sent.append(msg)

    async def event(self, kind, text):
        self.events.append((kind, text))

    async def say(self, text):
        self.said.append(text)


@pytest.fixture
def phone(tmp_path, monkeypatch):
    stub = sys.modules.get("server")
    if stub is None or not getattr(stub, "IS_TEST_STUB", False):
        stub = types.ModuleType("server")
        stub.IS_TEST_STUB = True
        monkeypatch.setitem(sys.modules, "server", stub)
    from routes import routes_phone
    monkeypatch.setattr(routes_phone, "S", stub)
    monkeypatch.setattr(stub, "settings", {}, raising=False)            # Setup's "Try a button" latch
    monkeypatch.setattr(stub, "save_settings", lambda s: None, raising=False)
    live = {"webcam": False}
    stub.ui = StubUI()
    stub.toggles = deck.Toggles(tmp_path / "button_states.json")
    stub.deck_live = lambda: dict(live)
    stub.special_action = _special(live)

    async def push():
        stub.ui.sent.append({"type": "button_states"})
    stub.push_deck_states = push
    f = tmp_path / "buttons.json"
    f.write_text(json.dumps(TREE), encoding="utf-8")
    monkeypatch.setattr(routes_phone, "BUTTONS_FILE", f)
    routes_phone.live = live
    return routes_phone


def _special(live):
    async def special_action(action, args):
        if action == "webcam_mode":
            live["webcam"] = bool(args.get("on", True))
            return f"Webcam {'on' if live['webcam'] else 'off'}."
        return None
    return special_action


async def press(rp, bid, hold=0):
    r = await rp.press_button(bid, hold)
    await asyncio.sleep(0)                         # let push_deck_states run
    return r


async def test_steps_button_runs_in_order(phone, no_real_pc):
    r = await press(phone, "standup")
    assert r["ok"]
    keys = [vk for vk, _ in no_real_pc if vk != "text"]
    assert keys[:3] == [0x11, 0x10, ord("M")]          # ctrl+shift+m pressed first ...
    assert no_real_pc[-1][0] == "text"                 # ... then the text typed


async def test_steps_stop_at_a_failing_step(phone, no_real_pc):
    b = {"id": "x", "label": "X", "action": "steps", "args": {"steps": [
        {"action": "hotkey", "args": {"keys": "ctrl+nosuchkey"}}, {"action": "type_text", "args": {"text": "no"}}]}}
    text = await phone.run_button(b)
    assert "Unknown key" in text and not any(x[0] == "text" for x in no_real_pc)


async def test_toggle_flips_and_long_press(phone, no_real_pc):
    S = phone.S
    await press(phone, "mic")
    assert S.toggles.get("mic") is True
    assert {"type": "button_states"} in S.ui.sent
    await press(phone, "mic", hold=1)                  # long press: media mute, the toggle stays
    assert S.toggles.get("mic") is True
    assert (0xAD, 0) in no_real_pc
    await press(phone, "mic")
    assert S.toggles.get("mic") is False


async def test_live_state_runs_on_action(phone):
    await press(phone, "cam")
    assert phone.live["webcam"] is True
    r = await press(phone, "cam")                      # lit → the "tap while on" action turns it off
    assert r["text"] == "Webcam off." and phone.live["webcam"] is False


async def test_folder_button_and_nested_press(phone):
    r = await press(phone, "games")
    assert {"type": "open_folder", "id": "games"} in phone.S.ui.sent and r["text"] == "Opened Games."
    r = await press(phone, "deep")                     # a button two folders down is found by id
    assert r["ok"] and r["text"].startswith("(test) lock_pc")


async def test_get_buttons_view(phone):
    S = phone.S
    S.deck_states = lambda buttons=None: deck.states(buttons, S.deck_live(), S.toggles)
    await press(phone, "mic")
    data = json.loads((await phone.get_buttons()).body)
    assert [b["id"] for b in data] == ["games", "standup", "mic", "cam", "load"]
    assert data[2]["state"] is True and data[3]["state"] is False


async def test_unknown_button(phone):
    r = await phone.press_button("nope")
    assert r.status_code == 404


# ---------------------------------------------------------------- buttons.json is read again only when it changed
def test_buttons_file_read_only_when_changed(tmp_path, monkeypatch):
    import os
    from routes import routes_phone
    f = tmp_path / "buttons.json"
    f.write_text('[{"id": "a", "label": "A"}]', encoding="utf-8")
    monkeypatch.setattr(routes_phone, "BUTTONS_FILE", f)
    monkeypatch.setattr(routes_phone, "_buttons_cache", None)
    reads = []
    real = type(f).read_text
    monkeypatch.setattr(type(f), "read_text", lambda self, *a, **k: (reads.append(self.name), real(self, *a, **k))[1])
    first = routes_phone.load_buttons()
    first[0]["label"] = "changed by a caller"            # a copy: the cache isn't touched
    assert routes_phone.load_buttons()[0]["label"] == "A"
    assert reads == ["buttons.json"]
    f.write_text('[{"id": "a", "label": "B"}]', encoding="utf-8")
    os.utime(f, ns=(1, 2_000_000_000))                    # a new mtime even on a coarse clock
    assert routes_phone.load_buttons()[0]["label"] == "B"
    assert len(reads) == 2
