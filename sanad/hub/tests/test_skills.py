"""Jarvis knows his own tools (skills.py, 2026-11-26).

These fail when a feature is added to Sanad without telling Jarvis: a new button action, /admin page or settings
section must get a Skill and/or a KNOWLEDGE entry in skills.py, and every tool must have a handler in
brain.Brain.call_tool. Run: cd sanad/hub && uv run pytest tests/test_skills.py
"""
import ast
import json
import re
from pathlib import Path

import pytest

from pc import actions
from jarvis import brain
from jarvis import reminders
from jarvis import skills
from jarvis import tasklist
from jarvis import weather
from conftest import FakeHub, ask

HUB = Path(__file__).resolve().parent.parent
WEB = HUB.parent / "web"


# ------------------------------------------------------------ coverage: nothing new without Jarvis
def test_every_button_action_has_a_tool():
    """A button / My-command action Jarvis can't do by voice = the 'I added it and he can't' problem."""
    covered = {a for s in skills.SKILLS for a in s.covers}
    missing = (set(actions.ACTIONS) | set(actions.HUB_ACTIONS)) - covered
    assert not missing, f"add a Skill (or `covers=`) in skills.py for: {sorted(missing)}"


def test_hub_actions_run_in_the_hub():
    code = (HUB / "server.py").read_text(encoding="utf-8")
    body = code[code.index("async def special_action"):]
    body = body[:body.index("\nasync def ", 10)]
    for a in actions.HUB_ACTIONS:
        assert f'action == "{a}"' in body, f"server.special_action doesn't run {a}"


def test_every_admin_page_is_explained():
    tabs = set(re.findall(r'data-tab="(\w+)"', (WEB / "admin.html").read_text(encoding="utf-8")))
    known = {k.get("tab") for k in skills.KNOWLEDGE}
    assert tabs and not tabs - known, f"add a KNOWLEDGE entry (tab=...) in skills.py for: {sorted(tabs - known)}"


def _default_settings() -> list[str]:
    tree = ast.parse((HUB / "server.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "DEFAULT_SETTINGS":
            return [k.value for k in node.value.keys]
    raise AssertionError("DEFAULT_SETTINGS not found")


def test_every_setting_is_explained():
    """Jarvis can only explain or report a setting his manual mentions."""
    known = {s for k in skills.KNOWLEDGE for s in k.get("settings", [])}
    missing = set(_default_settings()) - known
    assert not missing, f"mention these settings sections in a KNOWLEDGE entry (settings=[...]): {sorted(missing)}"


# ------------------------------------------------------------ the tools themselves
def test_tool_schemas_are_valid():
    names = [s.name for s in skills.SKILLS]
    assert len(names) == len(set(names))
    for s in skills.SKILLS:
        sch = s.schema()
        assert re.fullmatch(r"[a-z_]{3,40}", s.name) and s.desc and s.group in skills.GROUPS
        assert set(s.required) <= set(s.params), s.name
        for p in s.params.values():
            assert p.get("type") in ("string", "integer", "boolean") and p.get("enum", [1])
        json.dumps(sch)
        assert s.help and s.examples, f"{s.name}: help + examples are what 'what can you do' / sanad_help say"
        assert not s.info_do or "do" in s.params


def test_prompt_mentions_only_real_tools():
    """A renamed tool that the prompt still names = a model calling a tool that doesn't exist."""
    text = brain.SYSTEM + brain.HARD_LOCAL + brain.HARD_CLAUDE + "".join(t["description"] for t in brain.TOOLS)
    values = {v for t in brain.TOOLS for p in t["parameters"]["properties"].values() for v in p.get("enum", [])}
    named = set(re.findall(r"\b([a-z]+(?:_[a-z]+)+)\b", text)) - {"search_query"} - values
    assert not named - set(skills.BY_NAME), sorted(named - set(skills.BY_NAME))


def test_prompt_fits_the_local_context():
    """Prompt + tools must leave room for the conversation and tool results in the local model's context
    (2026-11-26: 3821 of 4096 tokens were used before the user said anything). ~3.5 chars per token."""
    b = brain.Brain(FakeHub())
    b.apps = [f"Some App Name {i}" for i in range(140)]
    chars = len(b.system()) + len(json.dumps(brain.TOOLS))
    assert chars / 3.5 < brain.JARVIS_CTX * 0.6, f"{chars} chars of prompt: shorten skill descriptions"
    assert skills.tools(local=False) and all(t["name"] != "ask_claude" for t in skills.tools(local=False))


def _minimal_args(s: skills.Skill) -> dict:
    out = {}
    for k in s.required:
        p = s.params[k]
        out[k] = (p["enum"][0] if "enum" in p else 1 if p["type"] == "integer" else True if p["type"] == "boolean"
                  else "test")
    return out


@pytest.fixture
def real_brain(tmp_path, monkeypatch):
    """A Brain whose call_tool is REAL (only the hub, files, network and PC are fakes)."""
    monkeypatch.setattr(tasklist, "DB", tmp_path / "tasks.sqlite3")
    monkeypatch.setattr(reminders, "FILE", tmp_path / "reminders.json")
    monkeypatch.setattr(actions, "search_files", lambda q, limit=15: [])
    monkeypatch.setattr(weather, "report", lambda when="now": "(test) sunny")
    hub = FakeHub()
    return brain.Brain(hub), hub


@pytest.mark.parametrize("skill", skills.SKILLS, ids=lambda s: s.name)
async def test_every_tool_has_a_handler(real_brain, skill):
    b, hub = real_brain
    out = await b.call_tool(skill.name, _minimal_args(skill))
    assert isinstance(out, str) and out and not out.startswith("Unknown tool"), f"{skill.name}: {out!r}"


async def test_old_tool_names_still_work(real_brain):
    b, hub = real_brain
    assert await b.call_tool("remember", {"fact": "The user's car is a Camry."}) == "Saved to memory."
    assert "Camry" in await b.call_tool("memory", {"do": "list"})
    assert (await b.call_tool("hotkey", {"keys": "ctrl+c"})).startswith("Pressed")


async def test_slow_tools_say_something_first(real_brain):
    b, hub = real_brain
    out = await b.call_tool("web_lookup", {"question": "who won the match"})
    assert out.startswith("Web answer:") and ("interim", ("Let me check.",), {}) in hub.calls


async def test_ask_claude_can_type_or_copy(real_brain, no_real_pc):
    b, hub = real_brain
    assert (await b.call_tool("ask_claude", {"question": "an email", "deliver": "type"})).startswith("Typed.")
    assert no_real_pc[-1][0] == "text"                       # went through the faked typing, not the real one
    assert "Copied" in await b.call_tool("ask_claude", {"question": "an email", "deliver": "copy"})
    assert (await b.call_tool("read_clipboard", {})).startswith("Clipboard text: (test) claude")


async def test_tasks_tool(real_brain):
    b, _ = real_brain
    assert await b.call_tool("tasks", {"do": "add", "task": "buy milk"}) == "Added task 1: buy milk."
    assert await b.call_tool("tasks", {"do": "list"}) == "1. buy milk."
    assert await b.call_tool("tasks", {"do": "done", "number": 1}) == "Completed: buy milk."


async def test_soundboard_and_keys(real_brain, no_real_pc):
    b, hub = real_brain
    await b.call_tool("soundboard", {"do": "play", "sound": "3"})
    assert ("play_sound_named", ("number 3",), {}) in hub.calls
    assert await b.call_tool("press_keys", {"keys": "control shift t"}) == "Pressed Ctrl+Shift+T."
    await b.call_tool("press_keys", {"keys": "enter", "times": 3})
    assert len([k for k in no_real_pc if k[0] == 0x0D]) == 6          # 3 presses, down + up


def test_info_tools():
    assert skills.is_info("weather") and skills.is_info("reminder", {"do": "list"})
    assert not skills.is_info("reminder", {"do": "add"}) and not skills.is_info("open_app")


def test_buttons_and_sounds_reach_the_prompt():
    """What the user adds in /admin (buttons) or Safi (sounds) is usable by voice without code changes."""
    hub = FakeHub()
    hub.button_labels = lambda: ["Movie time", "Stream setup"]
    hub.sound_names = lambda: ["has has", "bye bye"]
    s = brain.Brain(hub).system()
    assert "Movie time, Stream setup" in s and "1. has has, 2. bye bye" in s


# ------------------------------------------------------------ the manual and "what can you do"
@pytest.mark.parametrize("q,topic", [
    ("which mic are you using", "microphone"),
    ("where can I find the reminder", "reminders"),
    ("how do I add a button", "phone buttons"),
    ("can you share a file with my friend", "drive"),
    ("how do I send a photo from my phone to the pc", "sanad pocket"),
    ("can I chat with claude opus on my s22", "pocket chat"),
    ("which model does the phone chat use", "pocket chat"),
    ("where are my old chats with you on the phone", "pocket chat"),
    ("how do I block a website", "network"),
    ("how do I stop you talking", "wake word"),
    ("can you read my screen", "seeing the screen"),
    ("can you read my whatsapp messages", "what I can't do"),
    ("where do I change your voice", "AI models"),      # the voice cards (2026-12-08)
])
def test_lookup_finds_the_right_entry(q, topic):
    assert skills.lookup(q).startswith(topic), skills.lookup(q)[:120]


def test_help_is_short_enough_to_say():
    t = skills.help_text()
    assert t.startswith("I can ") and len(t.split()) < 50      # ~15 s spoken at most
    full = skills.help_text(full=True)
    assert all(g + ":" in full for g in ["Apps and the PC", "Answers", "Time"])


@pytest.mark.parametrize("said", ["What can you do?", "Help.", "What else can you do", "What are your features?"])
async def test_what_can_you_do_is_instant(jarvis, said):
    reply, tools, _ = await ask(jarvis, said)
    assert reply and reply.startswith("I can do a lot. I can ") and not tools


@pytest.mark.parametrize("said", ["Which mic are you using right now?", "What microphone are you using?",
                                  "Which mic is on?", "What mic are you listening with?"])
async def test_which_mic_is_instant(jarvis, said):
    reply, tools, _ = await ask(jarvis, said)
    assert jarvis.tools and jarvis.tools[0] == ("jarvis_status", {"topic": "mic"}), (said, reply, tools)


@pytest.mark.parametrize("said", ["Which mic should I buy?", "What's the best microphone for streaming?"])
async def test_mic_shopping_goes_to_the_ai(jarvis, said):
    reply, tools, _ = await ask(jarvis, said)
    assert reply is None and not tools


# live 2026-11-26: "How hot is the GPU right now?" got the weather, "What voice are you using?" got "Qwen",
# "How's the phone battery?" got a made-up 78% from the model
@pytest.mark.parametrize("said,topic", [
    ("How hot is the GPU right now?", "pc"),
    ("What's the CPU usage?", "pc"),
    ("How's my PC doing?", "pc"),
    ("How much disk space do I have?", "disk"),
    ("How much free space is on my drives?", "disk"),
    ("What voice are you using?", "voice"),
    ("Where are you speaking from?", "voice"),
    ("How's the phone battery?", "phone"),
    ("How much battery does the phone have?", "phone"),
    ("Is the phone charging?", "phone"),
])
async def test_self_status_is_instant(jarvis, said, topic):
    reply, tools, _ = await ask(jarvis, said)
    assert jarvis.tools and jarvis.tools[0] == ("jarvis_status", {"topic": topic}), (said, reply, jarvis.tools)


@pytest.mark.parametrize("said", ["How hot is it today?", "What's the weather?", "Is it cold outside?"])
async def test_weather_still_weather(jarvis, monkeypatch, said):
    monkeypatch.setattr(weather, "report", lambda when="now": "(test) sunny")
    reply, tools, _ = await ask(jarvis, said)
    assert reply == "(test) sunny"


@pytest.mark.parametrize("q,a,guess", [
    ("How's the phone battery?", "The phone battery is at 78%.", True),
    ("How hot is my GPU?", "Your GPU is at 65 degrees.", True),
    ("What's the weather?", "It's 30 degrees and sunny.", True),
    ("What's 15 percent of 240?", "36.", False),
    ("Tell me a joke", "Why did the CPU cross the road? To get to the other side.", False),
])
def test_live_guess_guard(q, a, guess):
    assert bool(brain.LIVE_ASK.search(q) and brain.LIVE_GUESS.search(a)) == guess


@pytest.mark.parametrize("reply,out", [
    ("Sorry, I didn't catch that.", "Sorry, I didn't catch that."),
    ("Sorry, I didn't catch that. Could you please clarify what you need help with?", "Sorry, I didn't catch that."),
    ("Sorry, I didn't catch that. Which file and to whom would you like to send it?",
     "Which file and to whom would you like to send it?"),
    ("Sorry, I didn't catch that. Did you want me to do something specific?", "Sorry, I didn't catch that."),
    ("Opened Chrome.", "Opened Chrome."),
])
def test_fix_catch(reply, out):
    assert brain.fix_catch(reply) == out


@pytest.mark.parametrize("reply,out", [            # hub.log 2026-11-26, a misheard "pause" three times
    ("I'm not sure what you're referring to with 'Blade'. Could you clarify?", "Sorry, I didn't catch that."),
    ("I'm not sure what 'Boads' means.", "Sorry, I didn't catch that."),
    ("Sorry, I'm not sure what you mean. Which file do you want to send?", "Which file do you want to send?"),
    ("Opened Chrome.", "Opened Chrome."),
    ("I'm not sure it will rain today.", "I'm not sure it will rain today."),
    ("Did you want me to do something specific?", "Sorry, I didn't catch that."),     # eval 2026-12-05, noise
    ("What did you want me to do?", "Sorry, I didn't catch that."),
    ("Hello! How can I help you today?", "Hello! How can I help you today?"),        # a greeting stays
    ("Did you want me to open Discord?", "Did you want me to open Discord?"),
])
def test_vague_reply_is_didnt_catch(reply, out):
    assert brain.fix_catch(brain.vague_to_catch(reply)) == out


@pytest.mark.parametrize("said,asks", [
    ("Can you share a file with my friend?", True), ("How do I add a button?", True),
    ("Where can I find my reminders?", True), ("Jarvis, could you lock the PC?", True),
    ("And then he told me the car was broken.", False), ("Grrrr, good thing.", False),
])
def test_clear_questions_are_never_background(said, asks):
    assert bool(brain.CAN_ASK.search(said)) == asks


@pytest.mark.parametrize("said,how_to", [
    ("How do I make Jarvis use the phone mic?", True),     # switched the real mic in the live test, 2026-11-26
    ("Where can I find my reminders?", True), ("How can I add a button?", True), ("Where is the admin page?", True),
    ("Can you use the phone mic?", False), ("Use the phone mic.", False), ("Open Chrome.", False),
])
def test_how_to_questions_change_nothing(said, how_to):
    assert bool(brain.HOW_TO.search(said)) == how_to
    if how_to:     # what the model is offered for them: only tools that read
        assert all(skills.BY_NAME[n].info for n in skills.INFO) and "set_mic" not in skills.INFO


@pytest.mark.parametrize("text,claim", [
    ("Volume at 30.", True), ("Volume is now 40.", True), ("Your voice volume increased by 50%.", True),
    ("Copied it.", True), ("The volume knob is a nice idea.", False), ("It is 30 degrees.", False),
])
def test_claims_without_tools(text, claim):
    assert bool(brain.CLAIM.search(text)) == claim


@pytest.mark.parametrize("said,app,ok", [
    ("Can you share a file with my friend?", "Safi", False),     # the local model opened Safi for this, 2026-11-26
    ("open chrome", "Google Chrome", True), ("open the browser", "Google Chrome", True),
    ("open the editor", "DaVinci Resolve", True), ("Open Stream.io", "Stremio", True),
    ("open whatsapp and spotify", "Spotify", True), ("open safi", "Safi", True),
    ("افتح يوتيوب", "YouTube", True), ("close OBS", "OBS Studio", True),
    ("What's the weather like?", "Weather", True),
    ("Tell me a joke.", "Discord", False),
])
def test_apps_only_when_named(said, app, ok):
    b = brain.Brain(FakeHub())
    b.aliases = {"the editor": "DaVinci Resolve"}
    b._said = said
    assert b.named_by_user(app) == ok


async def test_unnamed_app_is_not_opened(real_brain):
    b, _ = real_brain
    b._said = "Can you share a file with my friend?"
    out = await b.call_tool("open_app", {"name": "Safi"})
    assert out.startswith("Skipped") and not any(m in out.lower() for m in brain.FAIL_MARKERS)
