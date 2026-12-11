"""Arabic that Sanad shows or says is Saudi (Najdi), and Jarvis survives bad input (task 25, 2026-12-06).

1. Every Arabic string a user sees or hears in these files (Jarvis's replies, the public Drive pages) has none of the
   Levantine / Egyptian words (لسا، شو، بدي، هلق، ازاي، عايز). Recognition patterns (what the USER may say, inside
   re.* calls and the spoken-name tables) are left out: they may keep any dialect so more people are understood.
2. An empty / garbled transcript, an unknown tool name, args that aren't an object or have the wrong type, a
   handler that blows up, or broken JSON from a model all end in a short reply, never an exception or silence.
Run: cd sanad/hub && uv run pytest tests/test_najdi_text.py
"""
import ast
import json
import re
import types
from pathlib import Path

import httpx
import numpy as np
import pytest

from jarvis import brain
from phone import night
from jarvis import phrases
from jarvis import voice
from conftest import FakeHub, hub_file

HUB = Path(__file__).resolve().parent.parent
FILES = ["brain.py", "brain_words.py", "brain_reply.py", "brain_tools.py", "brain_local.py", "brain_screen.py",
         "brain_quick.py", "phrases.py", "prayer.py", "night.py", "soundboard.py", "tts.py", "voice.py", "learn.py",
         "sitefilter.py", "main.py", "drive.py", "drive_pin.py", "drive_links.py", "drive_requests.py",
         "drive_trash.py", "drive_photos.py", "drive_routes.py", "drive_server.py", "drive_phone.py"]
ARABIC = re.compile(r"[؀-ۿ]")
NOT_NAJDI = re.compile(r"\b(?:لسا|شو|بدي|هلق|[اإ]زاي|عايز)\b")
DIACRITICS = re.compile(r"[\u064b-\u065f\u0670]")
# tables of words the USER says (matched, never shown): any dialect is fine there
RECOGNITION_TABLES = {"AR_APPS", "_AR_LATIN", "SPOKEN"}


def _user_facing(path: Path) -> list[tuple[int, str]]:
    """(line, text) of every Arabic string constant that isn't a pattern, a recognition table or a docstring."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    skip: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
                if f.value.id == "re":
                    if node.args:
                        skip.update(id(n) for n in ast.walk(node.args[0]))
                    for item in node.keywords:
                        if item.arg == "pattern":
                            skip.update(id(n) for n in ast.walk(item.value))
                elif f.value.id == "str" and f.attr == "maketrans":
                    skip.update(id(n) for n in ast.walk(node))
        elif isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in RECOGNITION_TABLES
                                                  for t in node.targets):
            skip.update(id(n) for n in ast.walk(node.value))
        elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            skip.add(id(node.value))                              # docstrings
    return [(n.lineno, n.value) for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and ARABIC.search(n.value)
            and id(n) not in skip]


@pytest.mark.parametrize("name", FILES)
def test_user_facing_arabic_is_najdi(name):
    bad = [(line, text) for line, text in _user_facing(hub_file(name))
           if NOT_NAJDI.search(DIACRITICS.sub("", text))]
    assert not bad, f"{name}: not Saudi/Najdi wording: {bad}"


def test_the_scan_sees_the_drive_pages():
    """The scanner really finds the public Drive page's Arabic (so the test above isn't empty by mistake)."""
    texts = " ".join(t for _, t in _user_facing(hub_file("drive_routes.py")))
    assert "رقم سري" in texts and "الحين" in texts


def test_patterns_are_not_user_facing_but_still_understood():
    """'شو' stays understood (a recognition pattern), and the Najdi words added next to it work."""
    assert brain.CLIP_ASK.search("شو معناه اللي نسخته")
    assert brain.CLIP_ASK.search("وش معناه اللي نسخته")
    assert night.GOOD_NIGHT.match("بروح انام") and night.GOOD_NIGHT.match("أبغى أنام")
    assert night.GOOD_MORNING.match("صبحك الله بالخير")
    assert phrases.CANT_HEAR.search("ما اسمعك") and phrases.CANT_HEAR.search("ما سمعت")


@pytest.mark.parametrize("word", ["لسا", "شو", "بدي", "هلق", "ازاي", "عايز"])
def test_the_word_check_itself(word):
    assert NOT_NAJDI.search(f"الملف،{word}؟")
    assert not NOT_NAJDI.search("شوف الملف للحين هنا")


# ---------------------------------------------------------------- Jarvis and bad input
@pytest.fixture
def b():
    return brain.Brain(FakeHub())


@pytest.mark.parametrize("args", [None, [], "on", 3, ["x"]])
async def test_call_tool_rejects_invalid_argument_objects(b, args):
    assert await b.call_tool("webcam_mode", args) == brain.BAD_TOOL_ARGS
    assert b.hub.calls == []


@pytest.mark.parametrize("args", [{}, {"on": None}, {"on": "maybe"}, {"on": [False]}, {"on": 0}])
async def test_call_tool_rejects_missing_or_wrong_typed_fields(b, args):
    assert (await b.call_tool("webcam_mode", args)).startswith("I couldn't")
    assert b.hub.calls == []


async def test_numbers_written_as_text_still_work(b, no_real_pc):
    """A small model's {"times": "2"} is a number, not "I couldn't read the tool arguments"; "two" is refused."""
    assert brain.numbers_from_text("media", {"key": "next", "times": "2"}) == {"key": "next", "times": 2}
    assert brain.numbers_from_text("timer", {"seconds": "90.5"}) == {"seconds": 90.5}
    assert (await b.call_tool("tasks", {"do": "done", "number": "1.5"})) == brain.BAD_TOOL_ARGS
    assert (await b.call_tool("media", {"key": "next", "times": "2"})) != brain.BAD_TOOL_ARGS
    assert (await b.call_tool("media", {"key": "next", "times": "two"})) == brain.BAD_TOOL_ARGS


async def test_call_tool_preserves_explicit_false(b):
    assert await b.call_tool("webcam_mode", {"on": False}) == "webcam ok"
    assert b.hub.calls == [("webcam", (False,), {})]


@pytest.mark.parametrize("name", ["", None, "   ", 5])
async def test_call_tool_without_a_real_name(b, name):
    out = await b.call_tool(name, {})
    assert isinstance(out, str) and out.startswith("Unknown tool")


async def test_call_tool_unknown_name(b):
    assert (await b.call_tool("make_coffee", {"cups": 2})) == "Unknown tool make_coffee."


async def test_a_handler_that_blows_up_is_one_short_line(b, monkeypatch):
    def boom(number):
        raise OSError("temporary I/O error")
    monkeypatch.setattr(brain.tasklist, "done", boom)
    out = await b.call_tool("tasks", {"do": "done", "number": 1})
    assert out == "Running tasks failed. Try again."


def _call(name, arguments, i=0):
    return {"id": f"c{i}", "type": "function", "function": {"name": name, "arguments": arguments}}


def _local(monkeypatch, said, rounds_out):
    """A Brain whose local model answers each round from rounds_out; the tools it runs are recorded."""
    b = brain.Brain(FakeHub())
    b._said = said
    rounds, ran = [], []

    async def model(client, announce=""):
        return "m"

    async def stream_round(client, payload, on_text):
        rounds.append(payload)
        return rounds_out[len(rounds) - 1]

    real = b.call_tool

    async def call_tool(name, args):
        ran.append((name, args))
        return await real(name, args)
    monkeypatch.setattr(b, "_lm_model", model)
    monkeypatch.setattr(b, "_stream_round", stream_round)
    monkeypatch.setattr(b, "call_tool", call_tool)
    return b, rounds, ran


async def test_unknown_tool_goes_back_to_the_model(monkeypatch):
    """A made-up tool isn't run and isn't read out ("Unknown tool ..."): the model is told and answers in words."""
    b, rounds, ran = _local(monkeypatch, "how are you", [("", [_call("feelings", "{}")]), ("I'm good, thanks.", [])])
    out = await b._ask_lmstudio("how are you")
    assert out == "I'm good, thanks." and ran == [] and len(rounds) == 2
    told = rounds[1]["messages"][-1]
    assert told["role"] == "tool" and told["content"].startswith("Unknown tool feelings.")


async def test_empty_tool_name_and_no_answer(monkeypatch):
    """A model that keeps sending nameless tool calls: after the rounds run out, "didn't catch that", not a crash."""
    b, rounds, ran = _local(monkeypatch, "hmm", [("", [_call("", "{}")])] * 5)
    assert await b._ask_lmstudio("hmm") == brain.NOT_UNDERSTOOD and ran == []


@pytest.mark.parametrize("arguments", ["{broken", "[1, 2]", "\"on\"", "null", 5])
async def test_bad_model_arguments_never_dispatch(monkeypatch, arguments):
    b, _, ran = _local(monkeypatch, "turn off webcam", [("", [_call("webcam_mode", arguments)] )])
    assert await b._ask_lmstudio("turn off webcam") == brain.BAD_TOOL_ARGS
    # the prompt reads button labels / names from the hub; the webcam itself is never touched
    assert ran == [] and not any(c[0] == "webcam" for c in b.hub.calls)


async def test_invalid_screen_args_are_rejected_before_defaults(monkeypatch):
    b, _, ran = _local(monkeypatch, "what's on screen",
                       [("", [_call("look_at_screen", '{"question": ["this"], "deliver": "say"}')])])
    assert await b._ask_lmstudio("what's on screen") == brain.BAD_TOOL_ARGS
    assert ran == []


async def test_malformed_stream_event_does_not_interrupt_valid_reply(b):
    good = json.dumps({"choices": [{"delta": {"content": "Try again."}}]})
    stream = f"data: {{broken\n\ndata: null\n\ndata: {{\"choices\": [null]}}\n\ndata: {good}\n\ndata: [DONE]\n"
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=stream))
    pieces = []

    async def receive(text):
        pieces.append(text)

    async with httpx.AsyncClient(transport=transport) as client:
        assert await b._stream_round(client, {}, receive) == ("Try again.", [])
    assert pieces == ["Try again."]


@pytest.mark.parametrize("said", ["", "   ", "...", "-", "?!", "…", "Geð mér", "音声", None, 5])
async def test_empty_transcript_is_not_understood(b, said):
    """Nothing said: "Sorry, I didn't catch that." from the quick path, no model asked."""
    async def no_model(*a, **k):
        raise AssertionError("the model was asked about an empty transcript")
    b._ask_lmstudio = no_model
    b._ask_claude_live = no_model
    assert await b.handle(said) == brain.NOT_UNDERSTOOD


async def test_handle_never_raises(b, monkeypatch):
    async def broken(text, on_sentence=None):
        raise KeyError("choices")
    monkeypatch.setattr(b, "_handle", broken)
    assert await b.handle("open chrome") == brain.SOMETHING_WRONG


@pytest.mark.parametrize("reply", ['{"tool": "weather", "args": {"when": }', '{"say": "x"} and {"tool": 1}',
                                   '[{"tool": "lock_pc"}]', '{"tool": ["weather"], "args": "now", "say": 5}'])
async def test_haiku_broken_json(b, monkeypatch, reply):
    async def once(self, prompt, model="haiku", web=False, timeout=60, tool="", stdin=False):
        return reply
    monkeypatch.setattr(brain.Brain, "_claude_once", once)
    assert await b._ask_claude("what's the weather") == brain.NOT_UNDERSTOOD


@pytest.mark.parametrize("reply, expected", [
    ('```json\n{"actions": [\n```', brain.NOT_UNDERSTOOD),
    ('{"actions": 42, "say": "Done."}', brain.NOT_UNDERSTOOD),
    ('{"actions": [{"tool": "webcam_mode", "args": "off"}], "say": "Done."}', brain.BAD_TOOL_ARGS),
    ('{"actions": [{"tool": 7}], "say": "Done."}', "Unknown tool (no name)."),
    ('{"actions": [], "say": "Try again."}', "Try again."),
])
async def test_claude_live_validates_the_plan(b, monkeypatch, reply, expected):
    monkeypatch.setattr(b.claude, "configure", lambda *a, **k: None)
    monkeypatch.setattr(b.claude, "send", lambda msg: reply)
    assert await b._ask_claude_live("turn off webcam") == expected
    assert not any(call[0] == "webcam" for call in b.hub.calls)


# ---------------------------------------------------------------- the voice pipeline
def _voice(heard: str):
    said, states = [], []

    async def on_state(state, extra=None):
        states.append(state)

    async def on_text(text):
        said.append(text)
    v = voice.Voice(on_state, on_text)
    v.oww = types.SimpleNamespace(reset=lambda: None)
    v._turn_speech = True                   # the user spoke (no "Yes?" second chance in this test)

    async def set_state(state, **extra):
        v.state = state
        states.append(state)
    v._set = set_state
    v.transcribe = lambda audio, lang="en": heard
    return v, said, states


@pytest.mark.parametrize("heard", ["", "...", " - ", "?", "♪", "Geð mér", None, ["noise"]])
async def test_voice_asks_for_a_repeat_then_accepts_the_next_command(heard):
    v, said, states = _voice(heard)
    await v._process(np.zeros(1600, dtype=np.float32))
    assert said == [""] and states[-1] == "idle"
    v.transcribe = lambda audio, lang: "what time is it"
    await v._process(np.zeros(1600, dtype=np.float32))
    assert said == ["", "what time is it"]


@pytest.mark.parametrize("speech,unsure,expected", [(True, False, "Bye."), (False, False, ""), (True, True, "")])
async def test_spoken_bye(speech, unsure, expected):
    v, said, _ = _voice("Bye.")
    v._turn_speech, v.unsure = speech, unsure
    await v._process(np.zeros(1600, dtype=np.float32))
    assert said == [expected]


@pytest.mark.parametrize("speech,unsure", [(True, False), (False, True)])
async def test_no_clear_speech_makes_the_words_a_guess(speech, unsure):
    """hub.log 2026-12-05..09: every transcript after "no clear speech after wake word" (14 of 14) was noise
    ("Thank you.", "And the 500 you can.") that the model answered out loud. The brain gets them as unsure."""
    v, said, _ = _voice("And the 500 you can.")
    v._turn_speech = speech
    seen = []

    async def on_text(text):
        seen.append((text, v.unsure))
    v.on_text = on_text
    await v._process(np.zeros(1600, dtype=np.float32))
    assert seen == [("And the 500 you can.", unsure)] and v.unsure is False


async def test_voice_recovers_from_transcription_error():
    v, said, states = _voice("")

    def broken(audio, lang):
        raise RuntimeError("Whisper stopped")

    v.transcribe = broken
    await v._process(np.zeros(1600, dtype=np.float32))
    assert said == [""] and states[-1] == "idle"


async def test_voice_survives_a_failing_hub():
    v, said, states = _voice("open chrome")

    async def broken(text):
        raise RuntimeError("hub went away")
    v.on_text = broken
    await v._process(np.zeros(1600, dtype=np.float32))
    assert states[-1] == "idle"


def test_text_booleans_become_real_bools():
    """A small model writes {"on": "false"}: it must mean off, not True (and not a refusal)."""
    from jarvis import brain
    assert brain.numbers_from_text("webcam_mode", {"on": "false"}) == {"on": False}
    assert brain.numbers_from_text("webcam_mode", {"on": " TRUE "}) == {"on": True}
    assert brain.numbers_from_text("webcam_mode", {"on": "maybe"}) == {"on": "maybe"}
    assert brain.tool_argument_error("webcam_mode", brain.numbers_from_text("webcam_mode", {"on": "false"})) == ""
