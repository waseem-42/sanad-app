"""A live call with Gemini (gemini_live.LiveCall, 2026-12-08): "Hey Jarvis, live" -> the mic goes straight to Gemini,
no wake word, until bye. Nothing here talks to Google: the session is fake (conftest also hides the real key)."""
import asyncio
import time
from types import SimpleNamespace as NS

import numpy as np
import pytest

from jarvis import brain
from jarvis import gemini_live
from jarvis import skills
from jarvis import voice as voice_mod
from conftest import ask


# ------------------------------------------------------------------ the words that start / end it
@pytest.mark.parametrize("said", ["Live.", "Hey Jarvis, live.", "Go live.", "Start a live call.", "Live call please.",
                                  "Go live with Gemini.", "Call Gemini.", "Let's talk live.",
                                  "Call.", "Life.", "Alive."])   # Whisper's "Hey Jarvis, live" (hub.log 2026-12-08)
async def test_live_starts_a_call(jarvis, said):
    _, tools, _ = await ask(jarvis, said)
    assert tools == ["live_call"] and jarvis.tools[-1][1] == {"on": True}


@pytest.mark.parametrize("said", ["Hang up.", "End the call.", "Stop the call."])
async def test_hang_up_ends_it(jarvis, said):
    _, tools, _ = await ask(jarvis, said)
    assert tools == ["live_call"] and jarvis.tools[-1][1] == {"on": False}


@pytest.mark.parametrize("said", ["Talk with Gemini Live.", "Deliver it.", "I'm alive.", "Live music on YouTube.",
                                  "Call mom.", "Life is good."])
async def test_other_phrases_are_not_a_call(jarvis, said):
    _, tools, _ = await ask(jarvis, said)
    assert "live_call" not in tools


def test_live_call_is_a_skill_with_a_manual_entry():
    assert "live_call" in {s.name for s in skills.SKILLS}
    assert any(k["topic"] == "live call" for k in skills.KNOWLEDGE)


@pytest.mark.parametrize("said, bye", [("Okay, bye.", True), ("Thanks, goodbye!", True), ("Hang up.", True),
                                       ("End the call now.", True), ("مع السلامة", True), ("End.", True),
                                       ("Hey Jarvis, end.", True), ("End it now.", True), ("Hey, Javis. Stop calling.", True),
                                       ("اقفل المكالمة", True), ("سكر", True), ("خلاص انهي", True),
                                       ("Say bye to my sister for me", False), ("What's the weather?", False),
                                       ("End of the day I want", False), ("The end of the movie", False),
                                       ("Stop.", False), ("I will end it later", False), ("Hey Jarvis.", False)])
def test_hangup_words(said, bye):
    assert gemini_live.hangup(said) == bye


# ------------------------------------------------------------------ the call on a fake session
def _msg(heard=None, audio=None, said=None, done=False, tool=None, interrupted=False, go_away=False):
    sc = NS(input_transcription=NS(text=heard) if heard else None,
            model_turn=NS(parts=[NS(inline_data=NS(data=audio))]) if audio else None,
            output_transcription=NS(text=said) if said else None, turn_complete=done, interrupted=interrupted)
    return NS(tool_call=NS(function_calls=tool) if tool else None, server_content=sc,
              go_away=NS() if go_away else None,
              session_resumption_update=NS(resumable=True, new_handle="h1") if done else None)


class Session:
    def __init__(self, rounds, wait_tools=True):
        """wait_tools: like Google, nothing more comes after a tool call until its answer was sent."""
        self.rounds = list(rounds)
        self.wait_tools = wait_tools
        self.audio: list[bytes] = []
        self.tool_responses: list = []
        self.frames: list = []
        self.more = asyncio.Event()

    async def send_realtime_input(self, audio=None, video=None, **kw):
        if video is not None:
            self.frames.append(video)
        else:
            self.audio.append(audio.data)

    async def send_tool_response(self, **kw):
        self.tool_responses.append(kw)

    async def receive(self):
        if not self.rounds:                  # an open line: wait (like Google, until the user talks)
            await self.more.wait()
            return
        for m in self.rounds.pop(0):
            yield m
            if m.tool_call and self.wait_tools:
                n = len(self.tool_responses)
                while len(self.tool_responses) == n:
                    await asyncio.sleep(0)


class CM:
    async def __aexit__(self, *a):
        return None


class Hub:
    def __init__(self):
        self._speech_gen = 0
        self.played, self.turns, self.ended, self.interrupted = [], [], [], 0

    async def play_pcm(self, pcm, rate, gen=None):
        self.played.append((pcm, gen))
        return 0.0

    async def call_turn(self, user, reply, secs):
        self.turns.append((user, reply))

    async def call_ended(self, why=""):
        self.ended.append(why)

    async def call_interrupted(self):
        self.interrupted += 1


class Brain:
    def __init__(self):
        self.calls = []

    def system(self, cloud=False, think=None):
        return "You are Jarvis, think with Gemma running locally."

    def state_line(self):
        return "Chrome is open"

    async def call_tool(self, name, args):
        self.calls.append((name, args))
        return "Opened Chrome."


def _call(monkeypatch, *sessions):
    monkeypatch.setattr(gemini_live, "ready", lambda: True)
    hub, b = Hub(), Brain()
    talk = gemini_live.LiveTalk(hub, b, lambda: {"voice": "Puck"})
    call = gemini_live.LiveCall(talk, hub)
    left = list(sessions)
    opened = []

    async def connect(voice, system, call=False, resume=None):
        assert call                          # its own session: Gemini's voice detection, resumable
        opened.append((voice, system, resume))
        talk.model_used = gemini_live.MODEL_IDS[0]
        if not left:
            raise ConnectionError("no more sessions")
        return CM(), left.pop(0)
    monkeypatch.setattr(talk, "_connect", connect)
    return call, hub, b, opened


async def _until(cond, s=2.0):
    for _ in range(int(s / 0.01)):
        if cond():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("timed out")


async def test_a_call_streams_the_mic_answers_runs_tools_and_ends_on_bye(monkeypatch):
    fc = NS(id="1", name="open_app", args={"name": "chrome"})
    s = Session([
        [_msg(heard="Open "), _msg(heard="Chrome."), _msg(tool=[fc]), _msg(audio=b"\x01\x00" * 24000, said="Done, "),
         _msg(said="Chrome is open."), _msg(done=True)],
        [_msg(heard="Okay, bye."), _msg(audio=b"\x02\x00" * 100, said="Bye!"), _msg(done=True)],
    ])
    call, hub, b, opened = _call(monkeypatch, s)
    await call.start()
    assert call.active and opened[0][0] == "Puck" and "LIVE VOICE CALL" in opened[0][1]
    assert "Chrome is open" in opened[0][1]                        # the PC's state when the call started
    for _ in range(3):
        call.send(b"\x00\x00" * 1280)                              # 3 mic packets of 80 ms
    await _until(lambda: hub.ended)
    assert b.calls == [("open_app", {"name": "chrome"})] and s.tool_responses
    assert hub.turns == [("Open Chrome.", "Done, Chrome is open."), ("Okay, bye.", "Bye!")]
    assert hub.played[0][0] == b"\x01\x00" * 24000
    assert hub.ended == ["you said bye"] and not call.active


async def test_a_tool_turn_without_words_is_saved_with_the_next_turn(monkeypatch):
    fc = NS(id="1", name="open_app", args={"name": "chrome"})
    s = Session([
        [_msg(heard="Open Chrome."), _msg(tool=[fc]), _msg(done=True)],               # tool call: no reply yet
        [_msg(audio=b"\x01\x00" * 100, said="Chrome is open."), _msg(done=True)],
        [_msg(heard="Okay, bye."), _msg(done=True)],                                  # no reply, then the call ends
    ])
    call, hub, b, _ = _call(monkeypatch, s)
    await call.start()
    await _until(lambda: hub.ended)
    assert hub.turns == [("Open Chrome.", "Chrome is open."), ("Okay, bye.", "")]


async def test_gemini_hangs_up_with_the_live_call_tool(monkeypatch):
    fc = NS(id="1", name="live_call", args={"on": False})
    s = Session([[_msg(heard="That's all."), _msg(tool=[fc]), _msg(said="Talk soon."), _msg(done=True)]])
    call, hub, b, _ = _call(monkeypatch, s)
    await call.start()
    await _until(lambda: hub.ended)
    assert b.calls == [] and hub.ended == ["you said bye"]       # never reaches the hub's live_call


async def test_a_dropped_session_is_resumed_and_three_drops_end_the_call(monkeypatch):
    s1 = Session([[_msg(heard="Hi."), _msg(said="Hello."), _msg(done=True)], [_msg(go_away=True)]])
    s2 = Session([[_msg(heard="Bye."), _msg(said="Bye."), _msg(done=True)]])
    call, hub, _, opened = _call(monkeypatch, s1, s2)
    await call.start()
    await _until(lambda: hub.ended)
    assert [o[2] for o in opened] == [None, "h1"]                  # resumed with Google's handle: it remembers
    assert hub.ended == ["you said bye"]
    call2, hub2, _, opened2 = _call(monkeypatch, Session([[]]))      # Google hangs up, and no new session opens
    monkeypatch.setattr(asyncio, "sleep", _fast_sleep)
    await call2.start()
    await _until(lambda: hub2.ended)
    assert hub2.ended == ["Gemini dropped the call"]


_real_sleep = asyncio.sleep


async def _fast_sleep(s, *a):
    await _real_sleep(0)


async def test_quiet_ends_the_call_and_hang_up_cancels_it(monkeypatch):
    call, hub, _, _ = _call(monkeypatch, Session([]))
    monkeypatch.setattr(gemini_live, "CALL_IDLE_S", -1)
    monkeypatch.setattr(asyncio, "sleep", _fast_sleep)
    await call.start()
    await _until(lambda: hub.ended)
    assert hub.ended[0].startswith("quiet")
    line = Session([])
    call2, hub2, _, _ = _call(monkeypatch, line)
    monkeypatch.setattr(gemini_live, "CALL_IDLE_S", 60)
    await call2.start()
    for _ in range(3):
        call2.send(bytes(2560))                                    # 3 mic packets of 80 ms
    await _until(lambda: sum(len(a) for a in line.audio) >= 3200)   # sent to Gemini in 0.1 s pieces
    await call2.stop("hung up")
    assert hub2.ended == ["hung up"] and not call2.active and call2._tasks == []


async def test_talking_over_him_stops_his_voice(monkeypatch):
    s = Session([[_msg(heard="Tell me"), _msg(audio=b"\x01\x00" * 24000), _msg(interrupted=True),
                  _msg(said="Sure."), _msg(done=True)]])
    call, hub, _, _ = _call(monkeypatch, s)
    await call.start()
    await _until(lambda: hub.turns)
    assert hub.interrupted == 1 and hub.turns == [("Tell me", "Sure.")]
    await call.stop()


async def test_no_key_no_call(monkeypatch):
    call = gemini_live.LiveCall(gemini_live.LiveTalk(Hub(), Brain(), dict), Hub())
    with pytest.raises(gemini_live.Failed):
        await call.start()
    assert not call.active


# ------------------------------------------------------------------ the mic in a call
async def test_voice_sends_every_packet_in_a_call_but_not_while_he_talks():
    got, barged = [], []
    v = voice_mod.Voice(on_state=_nothing, on_text=_nothing)
    v.oww = NS(reset=lambda: None, predict=lambda c: {"hey_jarvis": 0.0})
    v.on_call_audio = got.append

    async def barge():
        barged.append(1)
    v.on_barge = barge
    await v.start_call()
    assert v.state == "call"
    await v.feed(np.zeros(1280 * 2, np.int16).tobytes())
    assert len(got) == 2
    import time
    v.talking_until = time.time() + 5                          # his voice is playing: the mic isn't sent
    await v.feed(np.zeros(1280, np.int16).tobytes())
    assert len(got) == 2
    v.oww = NS(reset=lambda: None, predict=lambda c: {"hey_jarvis": 0.9})
    await v.feed(np.zeros(1280, np.int16).tobytes())           # "Jarvis" over him stops him
    assert barged == [1] and v.talking_until == 0.0 and v.state == "call"
    await v.stop_call()
    assert v.state == "idle"


async def _nothing(*a, **k):
    return None


# ------------------------------------------------------------------ the hub
async def test_the_hub_refuses_without_a_key_or_listening(monkeypatch):
    import server
    monkeypatch.setattr(server, "settings", {"talk_mode": "talk", "gemini": dict(gemini_live.DEFAULTS)})
    monkeypatch.setattr(server.voice, "enabled", True)
    monkeypatch.setattr(server.voice, "state", "idle")
    assert "key" in await server.ui.start_call()                 # conftest hides the real key
    monkeypatch.setattr(server.voice, "enabled", False)
    assert "listening" in await server.ui.start_call()
    assert "no live call" in await server.ui.end_call()
    assert not server.call.active


async def test_the_call_tool_reaches_the_hub():
    hub = NS(calls=[])

    async def start_call():
        hub.calls.append("start")
        return "Live call with Gemini (Puck voice). Just talk; say bye to hang up."

    async def end_call():
        hub.calls.append("end")
        return "Call ended."
    b = brain.Brain(NS(start_call=start_call, end_call=end_call))
    b.silent = False
    assert (await b.call_tool("live_call", {"on": True})).startswith("Live call") and b.silent
    assert await b.call_tool("live_call", {"on": False}) == "Call ended."


# ------------------------------------------------------------------ Gemini (Talks with) hears "live call" itself
async def test_a_gemini_turn_that_asks_for_a_call_starts_it_after_the_turn(monkeypatch):
    monkeypatch.setattr(gemini_live, "ready", lambda: True)
    fc = NS(id="1", name="live_call", args={"on": True})
    rounds = [[NS(tool_call=NS(function_calls=[fc]), server_content=None, go_away=None),
               NS(tool_call=None, go_away=None, server_content=NS(
                   model_turn=None, output_transcription=NS(text="Go ahead."), turn_complete=True))]]

    class S1:
        async def send_client_content(self, **kw): pass
        async def send_realtime_input(self, **kw): pass
        async def send_tool_response(self, **kw): self.answer = kw

        async def receive(self):
            for m in rounds.pop(0):
                yield m
    s1, b = S1(), Brain()
    talk = gemini_live.LiveTalk(Hub(), b, lambda: {"talk": True})

    async def connect(voice, system):
        return CM(), s1
    monkeypatch.setattr(talk, "_connect", connect)
    assert await talk.turn("call", bytes(3200)) == "Go ahead."
    assert talk.call_wanted and b.calls == []          # not opened inside its own session
    assert "live call starts" in str(s1.answer)

    started = []

    async def start_call():
        started.append(1)
        return "Live call with Gemini (Charon voice). Just talk; say bye to hang up."
    jb = brain.Brain(NS(start_call=start_call))
    jb.live = talk
    monkeypatch.setattr(talk, "turn", _said("Go ahead."))
    assert await jb._live_answer("call", bytes(3200)) == "Go ahead."
    assert started == [1] and not talk.call_wanted


def _said(text):
    async def turn(*a, **k):
        return text
    return turn


# ------------------------------------------------------------------ "end" (user, 2026-12-08: it took 46 s)
async def test_end_hangs_up_at_once_even_while_a_slow_tool_runs(monkeypatch):
    monkeypatch.setattr(gemini_live, "HANGUP_WAIT_S", 0.01)
    monkeypatch.setattr(gemini_live, "PAUSE_S", -1)          # the fake says it all at once: every piece is a new sentence
    fc = NS(id="1", name="ask_agent", args={"prompt": "what game", "agent": "claude"})
    s = Session([[_msg(heard="What game am I playing?"), _msg(tool=[fc]), _msg(heard="end.")]], wait_tools=False)
    call, hub, b, _ = _call(monkeypatch, s)
    slow = asyncio.Event()

    async def look(name, args):
        b.calls.append((name, args))
        await slow.wait()                                   # a screen look that takes forever
        return "Minecraft."
    b.call_tool = look
    stops = []

    async def interrupted():
        stops.append(1)
    hub.call_interrupted = interrupted
    await call.start()
    await _until(lambda: hub.ended)
    assert hub.ended == ["you said end"] and stops == [1] and b.calls      # not after the tool
    assert not call._tools and not s.tool_responses                       # the tool was dropped with the call


async def test_end_inside_a_longer_sentence_does_not_hang_up(monkeypatch):
    monkeypatch.setattr(gemini_live, "HANGUP_WAIT_S", 0.01)
    s = Session([[_msg(heard="End"), _msg(heard=" of the movie was sad."), _msg(said="It was."), _msg(done=True)]])
    call, hub, _, _ = _call(monkeypatch, s)
    await call.start()
    await _until(lambda: hub.turns)
    await asyncio.sleep(0.05)
    assert call.active and hub.turns == [("End of the movie was sad.", "It was.")]
    await call.stop()


# ------------------------------------------------------------------ 2026-12-10: she sees the screen, helps me study
async def _wait(cond, s=5.0):
    """Like _until, by the clock: a real JPEG is made in a thread (asyncio.sleep(0.01) returns at once on Windows)."""
    end = time.monotonic() + s
    while not cond():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        await asyncio.sleep(0.02)


@pytest.mark.parametrize("said, on", [("Share my screen.", True), ("Hey Jarvis, share my screen with Gemini.", True),
                                      ("Watch my screen.", True), ("Can you watch my screen and help me study?", True),
                                      ("Stop sharing.", False),
                                      ("Stop sharing my screen.", False)])
async def test_share_screen_words(jarvis, said, on):
    _, tools, _ = await ask(jarvis, said)
    assert tools == ["share_screen"] and jarvis.tools[-1][1] == {"on": on}


def test_share_screen_is_a_skill_with_a_manual_entry():
    assert "share_screen" in {s.name for s in skills.SKILLS}
    assert any(k["topic"] == "screen sharing" for k in skills.KNOWLEDGE)


async def test_a_look_in_a_call_is_one_frame_gemini_sees_itself(monkeypatch):
    """In a call, look_at_screen gives Gemini ONE screenshot to read itself (no Claude round trip of ~40 s)."""
    fc = NS(id="1", name="look_at_screen", args={"question": "what is this", "region": "top"})
    s = Session([[_msg(heard="What's on my screen?"), _msg(tool=[fc]), _msg(said="A math page."), _msg(done=True)],
                 [_msg(heard="Bye."), _msg(said="Bye."), _msg(done=True)]])
    call, hub, b, _ = _call(monkeypatch, s)
    looks = []

    async def screen_look(active):
        looks.append(active)
    hub.screen_look = screen_look
    await call.start()
    await _wait(lambda: hub.ended)
    answer = s.tool_responses[0]["function_responses"][0]
    pic = answer.parts[0].inline_data                         # the picture rides in the tool answer (read right live)
    assert pic.mime_type == "image/jpeg" and pic.data[:2] == bytes([0xFF, 0xD8]) and "attached" in answer.response["result"]
    assert b.calls == [] and not s.frames and looks == [True, False]


async def test_sharing_sends_frames_until_stopped_and_ends_with_the_call(monkeypatch):
    monkeypatch.setattr(gemini_live, "SHARE_EVERY_S", 0.01)
    monkeypatch.setattr(gemini_live, "SHARE_KEEP_S", 0.0)       # a still screen is re-sent every time here
    s = Session([])                                             # an open line: the user is quiet, reading
    call, hub, _, _ = _call(monkeypatch, s)
    looks = []

    async def screen_look(active):
        looks.append(active)
    hub.screen_look = screen_look
    assert "live call" in await call.share(True)                 # not in a call: nothing is shared
    await call.start()
    assert (await call.share(True)).startswith("Sharing") and call.sharing
    await _wait(lambda: len(s.frames) >= 3)
    assert "already" in await call.share(True)
    await call.stop("hung up")
    n = len(s.frames)
    await asyncio.sleep(0.05)
    assert not call.sharing and len(s.frames) == n and looks == [True, False]


async def test_a_still_screen_is_not_sent_again_every_second(monkeypatch):
    monkeypatch.setattr(gemini_live, "SHARE_EVERY_S", 0.01)
    s = Session([])
    call, hub, _, _ = _call(monkeypatch, s)
    await call.start()
    await call.share(True)
    await asyncio.sleep(0.1)
    assert len(s.frames) == 1                                    # the same picture: sent once (SHARE_KEEP_S later again)
    await call.stop("hung up")


async def test_sharing_keeps_a_quiet_call_open_longer(monkeypatch):
    assert gemini_live.SHARE_IDLE_S > gemini_live.CALL_IDLE_S
    assert "STUDYING" in gemini_live.CALL_STYLE and "share_screen" in gemini_live.CALL_STYLE
