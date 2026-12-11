"""Jarvis looks at the screen only when asked (screen.py, brain.look_at_screen, 2026-11-26).
conftest fakes screen.capture and Claude: no real screenshot, no real Claude call."""
import pytest

from jarvis import brain
from jarvis import screen
from conftest import FakeHub, ask

MON = (0, 0, 2560, 1440)


@pytest.mark.parametrize("said,region", [
    ("explain this thing the top right of the screen", "top_right"),    # the user's own example
    ("what is at the top left of my screen", "top_left"),
    ("read the bottom right corner", "bottom_right"),
    ("what's under my mouse", "mouse"), ("explain what I'm pointing at", "mouse"),
    ("what does the error in this window say", "window"),
    ("what's on my screen right now", "full"), ("what's in the middle of my screen", "center"),
    ("what's at the bottom of my screen", "bottom"),
    ("explain to me this app in the middle down", "bottom"), ("what's this app in the top right", "top_right"),
])
def test_parse_region(said, region):
    assert screen.parse_region(said) == region


def test_region_boxes():
    assert screen.region_box("full", MON) == MON
    l, t, r, b = screen.region_box("top_right", MON)
    assert t == 0 and r == 2560 and l < 1280 < r and b > 720             # a bit past the middle: nothing cut
    assert screen.region_box("mouse", MON, cursor=(2550, 10)) == (2560 - screen.MOUSE_W, 0, 2560, screen.MOUSE_H)
    assert screen.region_box("window", MON, window=(100, 100, 900, 700)) == (100, 100, 900, 700)
    assert screen.region_box("window", MON, window=(0, 0, 10, 10)) == MON     # no real window: whole screen
    assert screen.region_box("top", (2560, 0, 4480, 1080)) == (2560, 0, 4480, 594)     # a second monitor


@pytest.mark.parametrize("said,region", [
    ("Explain this thing at the top right of the screen.", "top_right"),
    ("What's on my screen?", "full"),
    ("What's on my screen right now?", "full"),      # was "right": the quick path cut the trailing "now" first
    ("Can you see my screen?", "full"),
    ("What's under my mouse?", "mouse"),
    ("What am I looking at?", "full"),
    ("Hey Jarvis, read the error at the bottom left of my screen.", "bottom_left"),
    ("Translate the text on my screen.", "full"),
])
async def test_screen_questions_look_at_once(jarvis, said, region):
    reply, tools, _ = await ask(jarvis, said)
    assert jarvis.tools and jarvis.tools[0][0] == "look_at_screen", (said, reply, jarvis.tools)
    assert jarvis.tools[0][1]["region"] == region


@pytest.mark.parametrize("said", ["Turn off the phone screen.", "Take a screenshot.", "Full screen.",
                                  "Open the screensaver settings.", "Lock the screen.", "What's the weather?",
                                  "Turn the screen off."])
async def test_no_look_for_other_screen_things(jarvis, said):
    reply, tools, _ = await ask(jarvis, said)
    assert not any(t == "look_at_screen" for t in tools), (said, jarvis.tools)


async def test_look_reads_and_deletes(monkeypatch, tmp_path):
    shot = tmp_path / "shot.jpg"
    shot.write_bytes(b"jpg")
    monkeypatch.setattr(screen, "capture", lambda region="full": (str(shot), screen.SPOKEN[region], True))
    seen = {}

    async def eyes(self, path, text):
        seen.update(path=path, text=text)
        return "That's the **Wi-Fi** icon: you are connected."
    monkeypatch.setattr(brain.Brain, "_see_claude", eyes)
    hub = FakeHub()
    b = brain.Brain(hub)
    out = await b.call_tool("look_at_screen", {"question": "what is this icon", "region": "top_right"})
    assert out == "That's the Wi-Fi icon: you are connected."        # just the answer, no "On the top right: ..."
    assert seen["path"] == str(shot) and "red ring" in seen["text"] and "top right" in seen["text"]
    assert not shot.exists()                                   # never kept
    assert not any(c[0] == "interim" for c in hub.calls)        # ~1-2 s with Claude: no "Let me look." delay
    assert any(c[0] == "event" for c in hub.calls)              # shows in /admin's activity that he looked


async def test_codex_says_let_me_look_first(monkeypatch, tmp_path):
    shot = tmp_path / "shot.jpg"
    shot.write_bytes(b"jpg")
    monkeypatch.setattr(screen, "capture", lambda region="full": (str(shot), "the whole screen", False))
    hub = FakeHub()
    b = brain.Brain(hub)
    b.vision = "codex"
    assert await b.call_tool("look_at_screen", {"question": "what's this"}) == "(test) codex answer"
    assert ("interim", ("Let me look.",), {}) in hub.calls       # ~8 s: said first


async def test_look_when_claude_is_out(monkeypatch, tmp_path):
    from jarvis import claude_live
    shot = tmp_path / "shot.jpg"
    shot.write_bytes(b"jpg")
    monkeypatch.setattr(screen, "capture", lambda region="full": (str(shot), "the whole screen", False))

    async def limited(self, *a, **k):
        raise claude_live.LimitReached("limit", 1_900_000_000)
    monkeypatch.setattr(brain.Brain, "_see_claude", limited)
    out = await brain.Brain(FakeHub()).call_tool("look_at_screen", {"question": "what's this"})
    assert out == "(test) local eyes answer" and not shot.exists()     # the free local model stepped in


@pytest.mark.parametrize("said,region,deliver", [
    ("What does this error mean?", "full", "say"),                       # "didn't catch that" in the eval
    ("Is there something wrong with the code I have open?", "full", "say"),   # "I can't see your screen"
    ("Translate this text and copy it.", "full", "copy"),
    ("Explain this chart.", "full", "say"),
    ("How do I fix this error in this window?", "window", "say"),
    ("What does the button at the top right of this page do?", "top_right", "say"),
])
async def test_pointing_at_something_looks(jarvis, said, region, deliver):
    reply, tools, _ = await ask(jarvis, said)
    assert jarvis.tools and jarvis.tools[0][0] == "look_at_screen", (said, reply, jarvis.tools)
    assert jarvis.tools[0][1]["region"] == region and jarvis.tools[0][1]["deliver"] == deliver


@pytest.mark.parametrize("said", ["What song is this?", "Close this window.", "Copy this.", "Pause this video.",
                                  "Cancel this timer.", "What is this app called Discord?"])
async def test_this_without_a_screen_question(jarvis, said):
    reply, tools, _ = await ask(jarvis, said)
    assert not any(t == "look_at_screen" for t in tools), (said, jarvis.tools)


async def _look(monkeypatch, tmp_path, vision, claude, codex, local=None):
    shot = tmp_path / "shot.png"
    shot.write_bytes(b"png")
    monkeypatch.setattr(screen, "capture", lambda region="full": (str(shot), "the whole screen", False))
    order = []

    async def fake_local(self, path, text, speak=None):
        order.append("local")
        return local

    async def fake_claude(self, path, text):
        order.append("claude")
        if isinstance(claude, Exception):
            raise claude
        return claude

    async def fake_codex(self, prompt, image, timeout=60):
        order.append("codex")
        assert image == str(shot) and "English" in prompt
        return codex
    monkeypatch.setattr(brain.Brain, "_see_local", fake_local)
    monkeypatch.setattr(brain.Brain, "_see_claude", fake_claude)
    monkeypatch.setattr(brain.Brain, "_codex_once", fake_codex)
    b = brain.Brain(FakeHub())
    b.vision = vision
    out = await b.call_tool("look_at_screen", {"question": "what's on my screen"})
    assert not shot.exists()
    return out, order


async def test_codex_reads_when_picked(monkeypatch, tmp_path):
    out, order = await _look(monkeypatch, tmp_path, "codex", "claude says", "codex says")
    assert order == ["codex"] and out.endswith("codex says")


async def test_local_reads_when_picked(monkeypatch, tmp_path):
    out, order = await _look(monkeypatch, tmp_path, "local", "claude says", "codex says", local="local says")
    assert order == ["local"] and out == "local says"


async def test_the_next_one_answers_when_the_pick_fails(monkeypatch, tmp_path):
    from jarvis import claude_live
    # free first: the local model before Codex when Claude is out (93 % of the Claude week was used)
    out, order = await _look(monkeypatch, tmp_path, "claude", claude_live.LimitReached("x", 1_900_000_000),
                             "codex says", local="local says")
    assert order == ["claude", "local"] and out == "local says"
    out, order = await _look(monkeypatch, tmp_path, "local", "claude says", "codex says", local=None)   # Bionic off
    assert order == ["local", "claude"] and out == "claude says"
    out, order = await _look(monkeypatch, tmp_path, "codex", "claude says", None, local=None)
    assert order == ["codex", "local", "claude"] and out == "claude says"


async def test_all_fail(monkeypatch, tmp_path):
    from jarvis import claude_live
    out, order = await _look(monkeypatch, tmp_path, "claude", claude_live.LimitReached("x", 1_900_000_000), None)
    assert order == ["claude", "local", "codex"]
    assert out.startswith("Screen look failed: Claude's limit is used up") and "Local didn't answer" in out


@pytest.mark.parametrize("said,engine", [
    ("Use Codex for the screen.", "codex"), ("Switch to Claude for screenshots.", "claude"),
    ("Read my screen with Codex.", "codex"), ("See the screen using Claude.", "claude"),
    ("Use the local model for the screen.", "local"), ("Switch to Qwen for screenshots.", "local"),
    ("Read my screen with the local one.", "local"),
    ("Use the free local model to look at my screen.", "local"),   # looked instead (eval, 2026-11-26)
])
async def test_pick_the_screen_reader_by_voice(jarvis, said, engine):
    reply, tools, _ = await ask(jarvis, said)
    assert jarvis.tools == [("set_vision", {"engine": engine})], (said, jarvis.tools)


async def test_switch_to_claude_still_switches_the_brain(jarvis):
    reply, tools, hub = await ask(jarvis, "Switch to Claude.")
    assert "set_engine" in hub and not tools


@pytest.mark.parametrize("fx,fy,words", [(.5, .5, "center"), (.1, .9, "bottom left"), (.9, .1, "top right"),
                                         (.5, .9, "bottom middle")])
def test_pointer_in_words(fx, fy, words):
    assert screen.pointer_words(fx, fy) == f"The user's mouse pointer is near the {words} of this image."


async def test_local_gets_the_copy_without_the_ring(monkeypatch, tmp_path):
    """The local model said "a red circle highlighting..." (2026-11-26): it gets the plain copy + words instead."""
    shot, plain = tmp_path / "shot.jpg", tmp_path / "shot-plain.jpg"
    shot.write_bytes(b"jpg")
    plain.write_bytes(b"jpg")
    monkeypatch.setattr(screen, "capture", lambda region="full": (str(shot), screen.SPOKEN[region], True))
    monkeypatch.setattr(screen, "last_pointer", "The user's mouse pointer is near the center of this image.")
    seen = {}

    async def local(self, path, text, speak=None):
        seen.update(path=path, text=text)
        return "Your pointer is on the Save button."
    monkeypatch.setattr(brain.Brain, "_see_local", local)
    b = brain.Brain(FakeHub())
    b.vision = "local"
    assert await b.call_tool("look_at_screen", {"question": "what's this", "region": "mouse"}) == \
        "Your pointer is on the Save button."
    assert seen["path"] == str(plain) and "near the center" in seen["text"] and "ring" not in seen["text"]
    assert not shot.exists() and not plain.exists()


async def test_local_answer_is_spoken_as_it_comes(monkeypatch, tmp_path):
    """Instant-path looks stream the local reader into the voice (the whole answer used to wait ~2 s + 3.6 s)."""
    shot = tmp_path / "shot.jpg"
    shot.write_bytes(b"jpg")
    monkeypatch.setattr(screen, "capture", lambda region="full": (str(shot), screen.SPOKEN[region], False))

    async def local(self, path, text, speak=None):
        for part in ("Those are desktop shortcuts,", "like Steam and Overwatch."):
            await speak(part)
        return "Those are desktop shortcuts, like Steam and Overwatch."
    monkeypatch.setattr(brain.Brain, "_see_local", local)
    b = brain.Brain(FakeHub())
    b.vision = "local"
    spoken = []

    async def on_sentence(part):
        spoken.append(part)
    reply = await b.handle("Explain this thing at the top right of the screen.", on_sentence)
    assert spoken == ["Those are desktop shortcuts,", "like Steam and Overwatch."]
    assert b.streamed and reply == "Those are desktop shortcuts, like Steam and Overwatch."   # not said twice


@pytest.mark.parametrize("text,pieces", [
    ("Opened Chrome.", ["Opened Chrome."]),
    ("Those are desktop shortcuts to your games and apps, like Steam, Overwatch, Roblox and Palworld. The small "
     "arrows show they only launch the programs. Double-click one to open it.",
     ["Those are desktop shortcuts to your games and apps,", "like Steam, Overwatch, Roblox and Palworld.",
      "The small arrows show they only launch the programs.", "Double-click one to open it."]),
])
def test_split_for_speech(text, pieces):
    from jarvis import tts
    assert tts.split_for_speech(text) == pieces


def test_chat_copy_and_its_limits(tmp_path):
    """A small copy of what Jarvis looked at, for his conversation in /admin: the last 30, for a week."""
    import os
    import time as _t
    from PIL import Image
    big = tmp_path / "shot.jpg"
    Image.new("RGB", (1568, 882), (40, 0, 60)).save(big, "JPEG")
    name = screen.keep_for_chat(str(big))
    assert name and screen.SEEN_NAME.match(name)
    with Image.open(screen.SEEN_DIR / name) as im:
        assert max(im.size) == screen.SEEN_SIDE
    assert screen.keep_for_chat(str(tmp_path / "missing.jpg")) is None
    assert not screen.SEEN_NAME.match("../settings.json") and not screen.SEEN_NAME.match("abc.jpg")
    for k in range(35):
        p = screen.SEEN_DIR / f"{k:012x}.jpg"
        p.write_bytes(b"x")
        os.utime(p, (_t.time() - k, _t.time() - k))
    old = screen.SEEN_DIR / "aaaaaaaaaaaa.jpg"
    old.write_bytes(b"x")
    os.utime(old, (_t.time() - 8 * 86400,) * 2)
    screen.prune_seen()
    left = list(screen.SEEN_DIR.glob("*.jpg"))
    assert len(left) == screen.SEEN_KEEP and not old.exists()


async def test_the_chat_gets_the_copy(monkeypatch, tmp_path):
    from PIL import Image
    shot = tmp_path / "shot.jpg"
    Image.new("RGB", (800, 450)).save(shot, "JPEG")
    monkeypatch.setattr(screen, "capture", lambda region="full": (str(shot), screen.SPOKEN[region], False))
    hub = FakeHub()
    b = brain.Brain(hub)
    await b.call_tool("look_at_screen", {"question": "what's this", "region": "top_right"})
    seen = [c for c in hub.calls if c[0] == "screen_seen"]
    assert seen and screen.SEEN_NAME.match(seen[0][1][0]) and seen[0][1][1] == "the top right of the screen"
    assert (screen.SEEN_DIR / seen[0][1][0]).exists() and not shot.exists()      # copy kept, the original deleted
    assert not any(c[0] == "event" for c in hub.calls)                           # no second line in the feed


# ---------------------------------------------------------------- the local brain picks the look (2026-11-26)
def _call(name, args, i=0):
    import json
    return {"id": f"c{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


def _local_brain(monkeypatch, said, rounds_out):
    """A Brain whose local model answers each round from rounds_out; look_at_screen is recorded, not run."""
    b = brain.Brain(FakeHub())
    b._said = said
    rounds, looks = [], []

    async def model(client, announce=""):
        return "m"

    async def stream_round(client, payload, on_text):
        rounds.append(payload)
        return rounds_out[len(rounds) - 1]

    async def look(question, region="", deliver="say", stream=False):
        looks.append((question, region, deliver, stream))
        return "Your mail is open in Chrome. It says the file was not found."
    monkeypatch.setattr(b, "_lm_model", model)
    monkeypatch.setattr(b, "_stream_round", stream_round)
    monkeypatch.setattr(b, "look_at_screen", look)
    return b, rounds, looks


async def test_local_look_answer_is_the_reply(monkeypatch):
    """One screenshot about what the user said, spoken as it's written, no second round to rewrite it
    (live: three looks with old questions, 13-17 s, silent until the end)."""
    old = [_call("look_at_screen", {"question": "What's at the top right of my screen?", "region": "top_right"}, 0),
           _call("look_at_screen", {"question": "What's in the middle?", "region": "center"}, 1)]
    b, rounds, looks = _local_brain(monkeypatch, "make a whole screenshot", [("", old)])

    async def spoken(part):
        pass
    out = await b._ask_lmstudio("make a whole screenshot", spoken)
    assert out == "Your mail is open in Chrome. It says the file was not found."     # "not found" is what it SAW
    assert len(rounds) == 1
    assert looks == [("make a whole screenshot", "full", "say", True)]


async def test_local_look_region_from_the_users_words(monkeypatch):
    calls = [_call("look_at_screen", {"question": "explain this app", "region": "center"})]
    b, _, looks = _local_brain(monkeypatch, "explain to me this app in the middle down", [("", calls)])
    await b._ask_lmstudio("explain to me this app in the middle down")
    assert looks[0][1] == "bottom" and looks[0][3] is False         # no voice callback: nothing streams
    calls = [_call("look_at_screen", {"question": "what is this", "region": "mouse"})]
    b, _, looks = _local_brain(monkeypatch, "what is this thing", [("", calls)])
    await b._ask_lmstudio("what is this thing")
    assert looks[0][1] == "mouse"                                   # the user named no part: the model's pick


async def test_local_look_with_another_tool_goes_back_to_the_model(monkeypatch):
    calls = [_call("look_at_screen", {"question": "x", "region": "full", "deliver": "copy"}, 0),
             _call("look_at_screen", {"question": "y", "region": "top"}, 1)]
    b, rounds, looks = _local_brain(monkeypatch, "copy the error on my screen", [("", calls), ("Copied it.", [])])
    out = await b._ask_lmstudio("copy the error on my screen")
    assert len(looks) == 1 and looks[0][2] == "copy" and len(rounds) == 2 and out == "Copied it."


async def test_one_moment_once_per_request():
    hub = FakeHub()
    b = brain.Brain(hub)
    b.hold_on()
    b.hold_on("Let me look.")
    import asyncio
    await asyncio.sleep(0)
    assert [c for c in hub.calls if c[0] == "interim"] == [("interim", ("One moment.",), {})]
