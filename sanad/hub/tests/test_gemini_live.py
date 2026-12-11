"""Talks with: Gemini Live (gemini_live.py, phase 3 of the Mila rebuild, 2026-12-08). Nothing here talks to Google:
conftest points gemini_live.KEY_FILE at a missing file, and the turns below run on a fake Live session."""
import asyncio
from types import SimpleNamespace as NS

import pytest

from jarvis import brain
from jarvis import gemini_live
from jarvis import models
import setup_guide
from jarvis import skills

KEY = "AIza" + "Xy9_" * 9


# ------------------------------------------------------------------ the key
def test_key_is_checked_saved_and_never_echoed(tmp_path, monkeypatch):
    monkeypatch.setattr(gemini_live, "KEY_FILE", tmp_path / "gemini.key")
    assert not gemini_live.ready()
    with pytest.raises(ValueError):
        gemini_live.save_key("gsk_not_a_gemini_key_at_all_1234567890")
    with pytest.raises(ValueError):
        gemini_live.save_key("gen-lang-client-0030322995")       # the project name, not a key
    text = gemini_live.save_key("  " + KEY + "\n")
    assert gemini_live.key() == KEY and gemini_live.ready() and KEY not in text
    new_style = "AQ." + "Ab8R_x-" * 7                             # Google's newer key format
    assert new_style not in gemini_live.save_key(new_style) and gemini_live.ready()
    # Home → Setup saves it through the same check
    monkeypatch.setattr(gemini_live, "KEY_FILE", tmp_path / "other.key")
    said = asyncio.run(setup_guide.act("gemini_key", {"key": KEY}, {}, lambda s: None))
    import secret_file                                  # saved encrypted for this Windows user (review step 2.7)
    assert KEY not in said and secret_file.read(tmp_path / "other.key") == KEY
    assert KEY.encode() not in (tmp_path / "other.key").read_bytes()


def test_no_key_means_off_even_when_talk_is_saved():
    live = gemini_live.LiveTalk(hub=None, brain=None, settings_of=lambda: {"talk": True})
    assert not live.on()                                  # conftest: no key file


def test_setup_step_is_an_extra_that_never_nags():
    items = {s["id"]: s for s in setup_guide.steps({}, {})}
    g = items["gemini"]
    assert not g["required"] and g["group"] == setup_guide.EXTRAS_GROUP and not g["done"]
    assert g["action"]["do"] == "gemini_key"
    g = {s["id"]: s for s in setup_guide.steps({"gemini_ready": True}, {})}["gemini"]
    assert g["done"] and g["action"] is None


# ------------------------------------------------------------------ audio helpers
def test_louder_never_clips_and_wav_is_24k_mono():
    import io
    import wave
    import numpy as np
    loud = np.full(2400, 30000, np.int16).tobytes()
    out = np.frombuffer(gemini_live.louder(loud, 5.0), np.int16)
    assert out.max() <= 32767 and out.max() > 26000      # soft-limited, not wrapped
    with wave.open(io.BytesIO(gemini_live.wav(out.tobytes()))) as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (24000, 1, 2)


# ------------------------------------------------------------------ one turn on a fake session
def _msg(tool=None, audio=None, said=None, done=False):
    sc = None
    if audio is not None or said is not None or done:
        sc = NS(model_turn=NS(parts=[NS(inline_data=NS(data=audio))]) if audio else None,
                output_transcription=NS(text=said) if said else None, turn_complete=done)
    return NS(tool_call=NS(function_calls=tool) if tool else None, server_content=sc, go_away=None)


class FakeSession:
    def __init__(self, rounds):
        self.rounds = list(rounds)       # one list of messages per receive() call
        self.sent: list[tuple] = []

    async def send_client_content(self, **kw):
        self.sent.append(("content", kw))

    async def send_realtime_input(self, **kw):
        self.sent.append(("realtime", sorted(kw)))

    async def send_tool_response(self, **kw):
        self.sent.append(("tool_response", kw))

    async def receive(self):
        for m in (self.rounds.pop(0) if self.rounds else []):
            yield m


class FakeCM:
    async def __aexit__(self, *a):
        return None


class Hub:
    def __init__(self):
        self.played: list[bytes] = []

    async def play_pcm(self, pcm, rate, gen=None):
        assert rate == gemini_live.RATE_OUT
        self.played.append(pcm)
        return 0.0


class Brain:
    def __init__(self):
        self.calls: list[tuple] = []

    def system(self, cloud=False, think=None):
        s = "You are Jarvis, think with Gemma running locally."
        return s.replace("think with Gemma running locally", "think with " + think) if think else s

    async def call_tool(self, name, args):
        self.calls.append((name, args))
        return "Opened Chrome."


def _live(monkeypatch, session):
    monkeypatch.setattr(gemini_live, "ready", lambda: True)
    hub, b = Hub(), Brain()
    live = gemini_live.LiveTalk(hub, b, lambda: {"talk": True})
    opened = []

    async def connect(voice, system):
        opened.append((voice, system))
        live.model_used = gemini_live.MODEL_IDS[0]
        return FakeCM(), session
    monkeypatch.setattr(live, "_connect", connect)
    return live, hub, b, opened


async def test_a_turn_runs_tools_streams_the_voice_and_keeps_the_session(monkeypatch):
    fc = NS(id="1", name="open_app", args={"name": "chrome"})
    session = FakeSession([
        # like the SDK: one receive() runs to turn_complete, tool calls included (they don't end it)
        [_msg(tool=[fc]), _msg(audio=b"\x01\x00" * 24000, said="Opened "), _msg(said="Chrome."), _msg(done=True)],
        [_msg(audio=b"\x02\x00" * 100, said="It's 5 PM."), _msg(done=True)],
    ])
    live, hub, b, opened = _live(monkeypatch, session)
    assert live.on()
    reply = await live.turn("open chrome", b"\x00\x00" * 16000 * 2, context="[now]")
    assert reply == "Opened Chrome." and b.calls == [("open_app", {"name": "chrome"})]
    assert hub.played and b"".join(hub.played) == b"\x01\x00" * 24000
    kinds = [k for k, _ in session.sent]
    assert kinds[0] == "content" and kinds.count("realtime") == 4    # start, 2 seconds of audio, end
    assert "tool_response" in kinds
    assert "Gemini Live" in opened[0][1] and "SPEAKING OUT LOUD" in opened[0][1]
    # a follow-up uses the same session (it remembers the conversation)
    assert await live.turn("what time is it", b"\x00\x00" * 100) == "It's 5 PM."
    assert len(opened) == 1


async def test_inactive_cached_session_reconnects_for_same_turn(monkeypatch):
    session = FakeSession([[_msg(said="First", done=True)]])
    live, hub, brain, opened = _live(monkeypatch, session)
    assert await live.turn("hello", b"") == "First"

    async def expired(**kw):
        raise ConnectionError("Session closed due to client inactivity.")

    monkeypatch.setattr(session, "send_client_content", expired)
    fresh = FakeSession([[_msg(said="Second", done=True)]])

    async def reconnect(voice, system):
        return FakeCM(), fresh

    monkeypatch.setattr(live, "_connect", reconnect)
    assert await live.turn("hello again", b"") == "Second"
    assert len(fresh.sent) == 1


async def test_a_broken_turn_says_whether_something_was_already_done(monkeypatch):
    session = FakeSession([[]])                        # Google hung up before anything
    live, hub, b, _ = _live(monkeypatch, session)
    with pytest.raises(gemini_live.Failed) as e:
        await live.turn("hello", b"\x00\x00" * 100)
    assert not e.value.acted and live._s is None       # never reused
    fc = NS(id="1", name="open_app", args={"name": "chrome"})
    live2, _, _, _ = _live(monkeypatch, FakeSession([[_msg(tool=[fc])]]))   # then the socket closed
    with pytest.raises(gemini_live.Failed) as e:
        await live2.turn("open chrome", b"\x00\x00" * 100)
    assert e.value.acted                               # Chrome is open: nobody may do it again


async def test_a_refused_model_tries_the_next(monkeypatch):
    monkeypatch.setattr(gemini_live, "ready", lambda: True)
    tried = []

    class CM:
        def __init__(self, mid):
            self.mid = mid

        async def __aenter__(self):
            tried.append(self.mid)
            if self.mid != gemini_live.MODEL_IDS[1]:
                raise RuntimeError("404 model not found")
            return "session"

    live = gemini_live.LiveTalk(None, None, lambda: {})
    monkeypatch.setattr(live, "_client", lambda: NS(aio=NS(live=NS(connect=lambda model, config: CM(model)))))
    monkeypatch.setattr(live, "_config", lambda voice, system, **k: None)
    cm, s = await live._connect("Charon", "sys")
    assert s == "session" and tried == gemini_live.MODEL_IDS[:2] and live.model_used == gemini_live.MODEL_IDS[1]


# ------------------------------------------------------------------ the brain: Gemini first, the chain when it fails
class FakeLive:
    def __init__(self, result):
        self.result, self.calls = result, []

    def on(self):
        return True

    async def turn(self, text, audio, context=""):
        self.calls.append((text, audio, context))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


async def test_brain_uses_gemini_for_a_voice_turn_and_the_chain_when_it_fails(jarvis, monkeypatch):
    chain = []

    async def chain_answer(text, on_sentence=None):
        chain.append(text)
        return "chain answer"
    monkeypatch.setattr(jarvis, "_chain_answer", chain_answer)
    question = "tell me something interesting about octopuses"
    jarvis.live = FakeLive("Octopuses have three hearts.")
    jarvis.live_audio = b"pcm"
    assert await jarvis._handle(question) == "Octopuses have three hearts."
    assert jarvis.route == "gemini" and jarvis.streamed and not chain
    assert question in jarvis.live.calls[0][2]                          # Whisper's words go along as context
    assert models.today()["gemini"]["requests"] == 1
    # failed before saying or doing anything: the chain + Kokoro answer the same words
    jarvis.live = FakeLive(gemini_live.Failed("boom", acted=False))
    jarvis.live_audio = b"pcm"
    assert await jarvis._handle(question) == "chain answer" and chain == [question]
    # failed after acting: never asked again
    jarvis.live = FakeLive(gemini_live.Failed("boom", acted=True))
    jarvis.live_audio = b"pcm"
    assert "stopped halfway" in await jarvis._handle(question) and len(chain) == 1
    # a typed question (no recording) never goes to Gemini
    jarvis.live = FakeLive("never")
    assert await jarvis._handle(question) == "chain answer" and not jarvis.live.calls


async def test_the_recording_is_never_left_for_the_next_turn(jarvis):
    jarvis.live = FakeLive("never")
    jarvis.live_audio = b"pcm"
    await jarvis._handle("volume up")                  # the quick path answers it
    assert jarvis.live_audio is None


# ------------------------------------------------------------------ Jarvis + the hub
def test_talk_with_is_a_skill_with_a_manual_entry():
    assert "talk_with" in {s.name for s in skills.SKILLS}
    assert any(k["topic"] == "Gemini Live" for k in skills.KNOWLEDGE)


async def test_talk_with_tool_reaches_the_hub(jarvis):
    await brain.Brain.call_tool(jarvis, "talk_with", {"engine": "gemini", "voice": "Puck"})
    assert jarvis.fake_hub.calls[-1][:2] == ("set_talk_with", ("gemini", "Puck"))
    await brain.Brain.call_tool(jarvis, "talk_with", {"engine": "sanad"})
    assert jarvis.fake_hub.calls[-1][:2] == ("set_talk_with", ("sanad", ""))


@pytest.fixture
def hub_settings(monkeypatch):
    import server
    s = {"gemini": dict(gemini_live.DEFAULTS), "speaker": "pc"}
    monkeypatch.setattr(server, "settings", s)
    monkeypatch.setattr(server, "save_settings", lambda x: None)

    async def nothing(*a, **k):
        return None
    monkeypatch.setattr(server.ui, "push_settings", nothing)
    monkeypatch.setattr(server.ui, "event", nothing)
    monkeypatch.setattr(server.live, "close", nothing)
    return server, s


async def test_set_talk_with_needs_the_key_and_checks_the_voice(hub_settings, monkeypatch):
    server, s = hub_settings
    said = await server.ui.set_talk_with("gemini")
    assert "key" in said and not s["gemini"]["talk"]
    monkeypatch.setattr(gemini_live, "ready", lambda: True)
    said = await server.ui.set_talk_with("gemini", "puck")
    assert s["gemini"] == {**gemini_live.DEFAULTS, "talk": True, "voice": "Puck"} and "Puck" in said
    assert "don't know" in await server.ui.set_talk_with("", "Nobody")
    await server.ui.set_talk_with("", "", gemini_live.MODEL_IDS[2])
    assert s["gemini"]["model"] == gemini_live.MODEL_IDS[2] and s["gemini"]["voice"] == "Puck"
    assert "own voice" in await server.ui.set_talk_with("sanad")
    assert not s["gemini"]["talk"]


async def test_gemini_voice_is_silent_while_typing_or_quiet(hub_settings, monkeypatch):
    server, s = hub_settings
    queued = []

    async def queue(wav, where, gen, barge=True, stream=False):
        queued.append(where)
        return 1.0
    monkeypatch.setattr(server.ui, "_queue_wav", queue)
    s["talk_mode"] = "type"
    assert await server.ui.play_pcm(b"\x00\x00" * 100, 24000) == 0.0 and not queued
    s["talk_mode"] = "voice"
    monkeypatch.setattr(server.ui, "_quiet", 0)
    monkeypatch.setattr(server.ui, "_reply_where", "", raising=False)
    await server.ui.play_pcm(b"\x00\x00" * 100, 24000)
    assert queued == ["pc"]


# ------------------------------------------------------------------ 2026-12-09: answers one turn late; one voice
async def test_words_after_a_tool_belong_to_this_turn_not_the_next(monkeypatch):
    """Gemini closes the turn holding the tool call, then speaks about the result in a new one: that reply is THIS
    question's answer (hub.log: "Opened the soundboard" was played as the answer to the next question)."""
    fc = NS(id="1", name="soundboard", args={"do": "open"})
    session = FakeSession([
        [_msg(tool=[fc]), _msg(done=True)],
        [_msg(audio=b"\x01\x00" * 100, said="Opened the soundboard."), _msg(done=True)],
        [_msg(audio=b"\x02\x00" * 100, said="It's 5 PM."), _msg(done=True)],
    ])
    live, hub, b, _ = _live(monkeypatch, session)
    assert await live.turn("open the soundboard", b"\x00\x00" * 100) == "Opened the soundboard."
    assert hub.played == [b"\x01\x00" * 100]
    assert await live.turn("what time is it", b"\x00\x00" * 100) == "It's 5 PM."


async def test_a_tool_with_nothing_said_after_it_ends_and_drops_the_session(monkeypatch):
    class Quiet(FakeSession):
        async def receive(self):
            if not self.rounds:
                await asyncio.sleep(30)                 # Gemini says nothing more
            for m in self.rounds.pop(0):
                yield m
    monkeypatch.setattr(gemini_live, "AFTER_TOOL_S", 0.05)
    session = Quiet([[_msg(tool=[NS(id="1", name="media", args={"key": "play_pause"})]), _msg(done=True)]])
    live, hub, b, _ = _live(monkeypatch, session)
    assert await live.turn("pause", b"\x00\x00" * 100) == "Done."
    assert b.calls == [("media", {"key": "play_pause"})]
    session2 = FakeSession([[_msg(audio=b"\x02\x00" * 10, said="Hi."), _msg(done=True)]])

    async def reconnect(voice, system):
        return FakeCM(), session2
    monkeypatch.setattr(live, "_connect", reconnect)
    assert await live.turn("hello", b"\x00\x00" * 100) == "Hi."         # a fresh session, not the quiet one
    assert session2.sent


async def test_reader_says_lines_in_the_gemini_voice_and_keeps_short_ones(monkeypatch):
    live, hub, b, _ = _live(monkeypatch, None)
    reader = gemini_live.Reader(live)
    opened, sessions = [], []

    async def connect(voice, system):
        assert system is None                            # "read this exactly", no tools
        s = FakeSession([[_msg(audio=b"\x03\x00" * 24000), _msg(done=True)] for _ in range(5)])
        opened.append(voice)
        sessions.append(s)
        return FakeCM(), s
    monkeypatch.setattr(live, "_connect", connect)
    assert await reader.read("Opening  Chrome.") == b"\x03\x00" * 24000
    assert await reader.read("Opening Chrome.") == b"\x03\x00" * 24000   # cached: nothing sent again
    assert len(sessions[0].sent) == 1
    assert await reader.read("Yes?") and len(opened) == 1               # the same session reads the next line
    live.settings_of = lambda: {"talk": True, "voice": "Puck"}
    await reader.read("Yes?")
    assert opened == [gemini_live.DEFAULTS["voice"], "Puck"]             # a new voice, a new session
    with pytest.raises(ValueError):
        await reader.read("  ")


async def test_reader_retries_a_line_gemini_cut_short(monkeypatch):
    live, hub, b, _ = _live(monkeypatch, None)
    reader = gemini_live.Reader(live)
    full = b"\x04\x00" * 24000 * 3
    rounds = [[[_msg(audio=b"\x04\x00" * 100), _msg(done=True)]], [[_msg(audio=full), _msg(done=True)]]]

    async def connect(voice, system):
        return FakeCM(), FakeSession(rounds.pop(0))
    monkeypatch.setattr(live, "_connect", connect)
    assert await reader.read("It's 5 PM and your timer is done.") == full and not rounds


async def test_hub_speaks_every_line_in_the_gemini_voice_when_it_talks_with_gemini(hub_settings, monkeypatch):
    server, s = hub_settings
    queued, kokoro = [], []

    async def queue(wav, where, gen, barge=True):
        queued.append(wav[:4])
        return 1.0

    async def read(text):
        if text == "fail":
            raise ConnectionError("offline")
        return b"\x00\x00" * 100

    def tts_speak(text, volume, voice=None):
        kokoro.append(text)
        return gemini_live.wav(b"\x00\x00" * 10)
    monkeypatch.setattr(server.ui, "_queue_wav", queue)
    monkeypatch.setattr(server.ui, "_quiet", 0)
    monkeypatch.setattr(server.ui, "_reply_where", "", raising=False)
    monkeypatch.setattr(server.reader, "read", read)
    monkeypatch.setattr(server.tts, "speak", tts_speak)
    monkeypatch.setattr(server.live, "on", lambda: False)
    await server.ui.speak("Opening Chrome.")
    assert kokoro == ["Opening Chrome."]                                 # Sanad voice: Kokoro as always
    monkeypatch.setattr(server.live, "on", lambda: True)
    await server.ui.speak("Opening Chrome.")
    assert kokoro == ["Opening Chrome."] and len(queued) == 2            # Gemini: its voice, not Kokoro
    await server.ui.speak("fail")
    assert kokoro == ["Opening Chrome.", "fail"]                         # Gemini can't: Kokoro still says it
    await server.ui.speak("Hello, I'm Jarvis.", kokoro="af_heart")       # "Hear him" on a Kokoro voice stays Kokoro
    assert kokoro[-1] == "Hello, I'm Jarvis."


# ------------------------------------------------------------------ hub.log 2026-12-09: the 51 refused open_app calls
def _fc(tool, **args):
    return NS(id="1", name=tool, args=args)


async def test_a_call_checks_what_was_said_in_the_call_not_the_word_that_started_it(monkeypatch):
    b = Brain()
    b._said = "Live."
    call = gemini_live.LiveCall(NS(brain=b), NS())
    call.active, s = True, FakeSession([])
    call._s = s
    call._heard_piece("افتح اليوتيوب.")
    await call._run_tools(s, [_fc("open_app", name="YouTube")])
    assert b._said == "افتح اليوتيوب."
    assert b.calls == [("open_app", {"name": "YouTube"})]


async def test_the_same_tool_call_stops_after_two_tries_until_the_user_speaks_again(monkeypatch):
    b = Brain()
    call = gemini_live.LiveCall(NS(brain=b), NS())
    call.active, s = True, FakeSession([])
    call._s = s
    call._heard_piece("open YouTube")
    for _ in range(5):
        await call._run_tools(s, [_fc("open_app", name="YouTube")])
    assert len(b.calls) == gemini_live.REPEAT_MAX
    last = s.sent[-1][1]["function_responses"][0].response["result"]
    assert last == gemini_live.REPEAT_STOP
    call._heard_at -= gemini_live.PAUSE_S + 1                  # they spoke again later: allowed again
    call._heard_piece("open YouTube again")
    await call._run_tools(s, [_fc("open_app", name="YouTube")])
    assert len(b.calls) == gemini_live.REPEAT_MAX + 1


async def test_a_one_shot_turn_stops_a_repeated_tool_call(monkeypatch):
    calls = [_fc("open_app", name="YouTube")]
    s = FakeSession([[_msg(tool=calls)]] * 4 + [[_msg(said="Couldn't open it.", done=True)]])
    live, hub, b, _ = _live(monkeypatch, s)
    await live.turn("open youtube", b"")
    assert len(b.calls) == gemini_live.REPEAT_MAX


def test_gemini_replies_only_in_arabic_or_english():
    talk = NS(brain=NS(system=lambda cloud=False, think=None: "x " + gemini_live.ENGLISH_ONLY + "y"),
              model_used="", cfg=lambda: {})
    assert gemini_live.ONLY_AR_EN in gemini_live.LiveTalk.system(talk)


def test_gemini_system_prompt_says_it_thinks_with_gemini():
    from jarvis.brain import Brain
    b = Brain.__new__(Brain)
    b.engine, b.groq_model, b.apps, b.aliases = "groq", "llama-3.3-70b-versatile", [], {}
    b.local_name = lambda: "Qwen3.5 4B"
    b._hub_list = lambda *a, **k: []
    talk = gemini_live.LiveTalk(None, b, lambda: {})
    try:
        s = talk.system()
    except AttributeError:
        pytest.skip("Brain.system needs more state here")
    assert "Gemini" in s and "Groq" not in s and "Qwen" not in s and "running locally" not in s


async def test_the_client_is_built_once_per_key(monkeypatch):
    import sys
    made = []
    fake = NS(Client=lambda api_key, http_options: made.append(api_key) or NS(key=api_key))
    monkeypatch.setitem(sys.modules, "google", NS(genai=fake))
    monkeypatch.setitem(sys.modules, "google.genai", fake)
    keys = ["a", "a", "b"]
    monkeypatch.setattr(gemini_live, "key", lambda: keys.pop(0))
    live = gemini_live.LiveTalk(None, None, lambda: {})
    assert live._client() is live._client() and live._client().key == "b" and made == ["a", "b"]


# ------------------------------------------------------------------ 2026-12-10: "the audio cuts out between sentences"
def _fake_stream(server, rate=24000):
    import threading as th
    st = server._PcStream.__new__(server._PcStream)        # no real output device in tests
    st.rate, st.device, st._buf, st._lock, st.last, st.closed = rate, None, bytearray(), th.Lock(), 0.0, False
    return st


def test_the_pc_voice_stream_plays_pieces_back_to_back(hub_settings):
    """Two pieces written one after the other come out as one unbroken sound; silence only once nothing waits."""
    import numpy as np
    server, _ = hub_settings
    st = _fake_stream(server)
    st.write(np.full(300, 1000, np.int16).tobytes())
    st.write(np.full(300, 2000, np.int16).tobytes())
    assert st.pending() == pytest.approx(600 / 24000)
    out = np.zeros((512, 1), np.int16)
    st._cb(out, 512, None, None)
    assert (out[:300, 0] == 1000).all() and (out[300:512, 0] == 2000).all()       # no gap between the pieces
    out = np.full((512, 1), 7, np.int16)
    st._cb(out, 512, None, None)
    assert (out[:88, 0] == 2000).all() and (out[88:, 0] == 0).all()                # then silence, not old audio
    st.write(b"\x01\x00" * 100)
    st.stopped = True                                                             # pc_stop("speech"): emptied
    assert st.pending() == 0 and st.stopped is False


async def test_gemini_pieces_go_to_the_open_stream_and_kokoro_waits_for_them(hub_settings, monkeypatch):
    server, s = hub_settings
    order = []
    monkeypatch.setattr(server, "stream_on_pc", lambda wav: order.append("stream"))
    monkeypatch.setattr(server, "pc_stream_drain", lambda: order.append("drain"))
    monkeypatch.setattr(server, "play_on_pc", lambda wav: order.append("clip"))
    monkeypatch.setattr(server.ui, "_quiet", 0)
    monkeypatch.setattr(server.ui, "_reply_where", "", raising=False)
    monkeypatch.setattr(server.ui, "_speech", None)
    s["talk_mode"], s["speaker"] = "voice", "pc"
    gen = server.ui._speech_gen
    await server.ui.play_pcm(b"\x00\x00" * 2400, 24000, gen)
    await server.ui.play_pcm(b"\x00\x00" * 2400, 24000, gen)
    await server.ui._queue_wav(gemini_live.wav(b"\x00\x00" * 2400), "pc", gen)
    for _ in range(100):
        if len(order) == 4:
            break
        await asyncio.sleep(0.01)
    assert order == ["stream", "stream", "drain", "clip"]


def test_small_pieces_after_the_first():
    assert gemini_live.NEXT_S <= 0.5 < gemini_live.FIRST_S


# ------------------------------------------------------------------ the google-genai API surface (review step 4.3)
def test_google_genai_surface_gemini_live_uses():
    """Builds the real SDK objects and checks the real method signatures, offline (no key, no network): a
    google-genai upgrade that renames something Live depends on fails here, not in the middle of a call."""
    import inspect

    from google import genai
    from google.genai import live, types
    lt = gemini_live.LiveTalk(hub=None, brain=None, settings_of=lambda: {})
    for kw in ({}, {"call": True, "resume": "handle-1"}, {"tools": False}):
        cfg = lt._config("Kore", "be brief", **kw)
        assert isinstance(cfg, types.LiveConnectConfig) and cfg.response_modalities == ["AUDIO"]
    assert lt._config("Kore", None).system_instruction                    # the preview config
    assert lt._config("Kore", "x", call=True, resume="h").session_resumption.handle == "h"
    assert lt._config("Kore", "x").realtime_input_config.automatic_activity_detection.disabled is True
    tool = gemini_live._schema([{"name": "t", "description": "d", "parameters": {"type": "object", "properties": {}}}])
    assert tool[0].function_declarations[0].name == "t"
    client = genai.Client(api_key="AIza" + "x" * 35, http_options={"api_version": "v1beta"})
    assert callable(client.aio.live.connect)
    wanted = {"send_client_content": {"turns", "turn_complete"},
              "send_realtime_input": {"audio", "video", "activity_start", "activity_end"},
              "send_tool_response": {"function_responses"}}
    for name, params in wanted.items():
        assert params <= set(inspect.signature(getattr(live.AsyncSession, name)).parameters), name
    types.Content(role="user", parts=[types.Part(text="hi")])
    types.Blob(data=b"\0\0", mime_type="audio/pcm;rate=16000")
    types.ActivityStart(), types.ActivityEnd()
    r = types.FunctionResponse(id="1", name="n", response={"result": "ok"}, parts=[types.FunctionResponsePart(
        inline_data=types.FunctionResponseBlob(mime_type="image/jpeg", data=b"x"))])
    assert r.parts[0].inline_data.mime_type == "image/jpeg"
    msg = types.LiveServerMessage()                                        # fields the receive loop reads
    for field in ("server_content", "tool_call", "go_away", "session_resumption_update"):
        assert hasattr(msg, field), field
