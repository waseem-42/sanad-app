"""Jarvis's quick path (no AI) on real phrases from hub.log. When you fix a misheard phrase, add it here.

Run: cd sanad/hub && uv run pytest
"""
import pytest

from jarvis import brain
from conftest import ask

NOT_UNDERSTOOD = brain.NOT_UNDERSTOOD

# (said, tool, args that must be in the tool call)
TOOLS = [
    ("How long do you keep our chats?", "old_chats", {"days": None}),
    # media
    ("Play the video.", "media", {"key": "play_pause"}),
    ("pause the video", "media", {"key": "play_pause"}),
    ("Blay.", "media", {"key": "play_pause"}),
    ("Bones.", "media", {"key": "play_pause"}),
    ("Pods.", "media", {"key": "play_pause"}),        # hub.log 2026-11-26: "pause" to a playing YouTube video
    ("Boads.", "media", {"key": "play_pause"}),
    ("volume up", "media", {"key": "volume_up"}),
    ("Volume up.", "media", {"key": "volume_up"}),
    ("mute", "media", {"key": "mute"}),
    ("volume to 30", "set_volume", {"percent": 30}),
    # apps
    ("open chrome", "open_app", {"name": "chrome"}),
    ("Oppen í Kron", "open_app", {"name": "chrome"}),
    ("Open YouTube.", "open_app", {"name": "youtube"}),
    ("I hope on YouTube.", "open_app", {"name": "youtube"}),
    ("افتح يوتيوب", "open_app", {"name": "youtube"}),
    ("open youtube web", "open_app", {}),
    ("Open WhatsApp Web.", "open_app", {}),
    ("Open WhatsApp, Applik, Web.", "open_app", {}),
    ("Open Discord Web.", "open_app", {}),
    ("OpenStream.io", "open_app", {"name": "stream io"}),
    ("close calculator", "close_app", {"name": "calculator"}),
    ("Close the term.", "close_app", {"name": "term"}),
    ("lock the pc", "lock_pc", {}),
    # webcam (Whisper: "webcam" -> "will come" / "have come" / "Web, Cam")
    ("turn on the webcam", "webcam_mode", {"on": True}),
    ("Open Webcam.", "webcam_mode", {"on": True}),
    ("When you have come.", "webcam_mode", {"on": True}),
    ("close the webcam", "webcam_mode", {"on": False}),
    ("Close, Web, Cam.", "webcam_mode", {"on": False}),
    ("Laws will come.", "webcam_mode", {"on": False}),
    ("Rose will come.", "webcam_mode", {"on": False}),
    # timers
    ("set a timer for 10 minutes", "timer", {"do": "start", "seconds": 600}),
    ("Make a timer for 10 minutes.", "timer", {"do": "start", "seconds": 600}),
    ("Sit the timer for five minutes.", "timer", {"do": "start", "seconds": 300}),
    ("Give me a reminder after ten minutes.", "timer", {"do": "start", "seconds": 600}),
    ("remind me in 20 minutes to check the oven", "timer", {"do": "start", "seconds": 1200}),
    ("how much time is left", "timer", {}),
    ("cancel the timer", "timer", {}),
    # search
    ("Search up Cocomelon.", "web_search", {"query": "cocomelon"}),
    ("search for the best pizza", "web_search", {"query": "the best pizza"}),
    ("search youtube for cats", "open_url", {"url": "https://www.youtube.com/results?search_query=cats"}),
    ("search cats on youtube", "open_url", {"url": "https://www.youtube.com/results?search_query=cats"}),
    # "Play sad music." ran a web search ("I found a few great playlists", 2026-11-24)
    ("Play sad music.", "open_url", {"url": "https://www.youtube.com/results?search_query=sad+music"}),
    # AI sessions
    ("claude status", "ai_status", {}),
    ("Claude stealth", "ai_status", {}),
    ("tell me when claude is done", "tell_when_ai_done", {}),
    ("What does the cloud logo in the Jarvis bar do?", "sanad_help", {}),
    ("What does the Windows tray icon show during dictation?", "sanad_help", {}),
    # hub.log 2026-12-05..08: "Explain" heard as "Explore" / "Explained", "clipboard" as "club board": the model
    # answered from an old clipboard read instead of reading it again
    ("Explore the thing in my clipboard.", "read_clipboard", {}),
    ("Explore to me the thing in the clipboard.", "read_clipboard", {}),
    ("Explore the first thing in my club board.", "read_clipboard", {}),
    ("Explained the stuff in my clipboard, the first one.", "read_clipboard", {}),
    ("Explore the thing I copy.", "read_clipboard", {}),
    ("Explain my club board.", "read_clipboard", {}),
    ("Tick a clipboard.", "read_clipboard", {}),
    ("I copy a huge pack of texts in your clipboard.", "read_clipboard", {}),
    ("Explore this word in my screen.", "look_at_screen", {}),
    ("Bows.", "media", {"key": "play_pause"}),             # 2026-12-09, a video playing
]


@pytest.mark.parametrize("said,fixed", [
    ("Explained ITL for me.", "Explain ITL for me."),
    ("Explore the city of Paris.", "Explore the city of Paris."),     # no clipboard / screen: a real "explore"
    ("Copy hello to my club board.", "Copy hello to my clipboard."),
])
def test_explain_and_clipboard_misheard(said, fixed):
    assert brain.fix_heard(said) == fixed


async def test_copy_to_clipboard_is_not_a_read(jarvis):
    reply, tools, hub = await ask(jarvis, "I copied it to the clipboard for you.")
    assert "read_clipboard" not in tools


@pytest.mark.parametrize("said,tool,args", TOOLS)
async def test_tool(jarvis, said, tool, args):
    reply, tools, hub = await ask(jarvis, said)
    assert tools and tools[0] == tool, f"{said!r} -> {reply!r} {jarvis.tools} {hub}"
    got = jarvis.tools[0][1]
    for k, v in args.items():
        assert got.get(k) == v, f"{said!r}: {k}={got.get(k)!r}, want {v!r}"


# (said, hub method) for things the hub does itself
HUB = [
    ("Turn off the PC.", "request_power"),
    ("Tell of the PC.", "request_power"),
    ("Turn of the BC.", "request_power"),
    ("Close the computer.", "request_power"),
    ("restart the pc", "request_power"),
    ("طفي الجهاز", "request_power"),
    ("soundboard", "open_soundboard"),
    ("Play Soundworld.", "open_soundboard"),
    ("Open Sound World.", "open_soundboard"),
    ("Blei, Sound, Word.", "open_soundboard"),
    ("Play, has, has, has, Soundboard.", "play_sound_named"),
    ("play bye bye on the soundboard", "play_sound_named"),
    ("Play the milany sound from the sound board.", "play_sound_named"),
    ("Play some cardboard, Hass Hass Hass.", "play_sound_named"),
    ("play soundboard has has", "play_sound_named"),
    ("Soundboard, play Bye Bye.", "play_sound_named"),
    ("Play some cardboard.", "open_soundboard"),
    ("Play sound 3.", "play_sound_named"),
    ("Play sound number three.", "play_sound_named"),
    ("Play number 2.", "play_sound_named"),
    ("Sound number 4.", "play_sound_named"),
    ("play soundboard 5", "play_sound_named"),
    ("play number 1 on the soundboard", "play_sound_named"),
    ("Play to soundboard.", "play_sound_named"),
    # hub.log 2026-11-23/24: "play number two" misheard, a bare number, a sound's name without "soundboard"
    ("Lay number two.", "play_sound_named"),
    ("To play number 3.", "play_sound_named"),
    ("Leynum bara three.", "play_sound_named"),
    ("Play 2.", "play_sound_named"),
    ("Play has has.", "play_sound_named"),
    ("Play hashas.", "play_sound_named"),
    ("play three on the soundboard", "play_sound_named"),
    ("Stop soundboard.", "stop_sounds"),
    ("stop the sound board", "stop_sounds"),
    ("stop all sounds", "stop_sounds"),
    ("play the soundboard", "open_soundboard"),
    ("Change the model to the local one.", "set_engine"),
    ("switch to claude", "set_engine"),
    ("I can't hear you.", "set_voice_volume"),
    ("Can you raise your own volume?", "set_voice_volume"),
    ("speak louder", "set_voice_volume"),
]


@pytest.mark.parametrize("said", ["Stop.", "stop it", "Stop, stop.", "enough", "pause"])
async def test_stop_while_a_sound_plays_stops_the_soundboard(jarvis, said):
    jarvis.fake_hub.soundboard_busy = True
    reply, tools, hub = await ask(jarvis, said)
    assert "stop_sounds" in hub and not tools, f"{said!r} -> {reply!r} tools={tools} hub={hub}"


async def test_stop_without_a_sound_is_still_the_media_key(jarvis):
    jarvis.fake_hub.soundboard_busy = False
    reply, tools, hub = await ask(jarvis, "Stop.")
    assert "stop_sounds" not in hub
    reply, tools, hub = await ask(jarvis, "pause the video")
    assert "stop_sounds" not in hub


async def test_pause_the_video_while_a_sound_plays_is_still_the_video(jarvis):
    jarvis.fake_hub.soundboard_busy = True
    reply, tools, hub = await ask(jarvis, "pause the video")
    assert "stop_sounds" not in hub


class _NowPlaying:
    def __init__(self, playing):
        self.playing = playing

    async def read(self):
        return {"playing": self.playing, "title": "a video"}


@pytest.mark.parametrize("playing,want", [(True, "Paused."), (False, "Playing.")])
async def test_blade_is_play_or_pause_by_the_media_state(jarvis, monkeypatch, playing, want):
    # hub.log 2026-11-26: "pause" to a playing video heard as "Blade." -> "I'm not sure what you're referring to"
    np_ = _NowPlaying(playing)
    jarvis.fake_hub.now_playing = np_
    monkeypatch.setattr(brain.asyncio, "sleep", _no_sleep)
    orig = jarvis.call_tool

    async def call_tool(name, args):
        out = await orig(name, args)
        if name == "media":
            np_.playing = not np_.playing
        return out
    monkeypatch.setattr(jarvis, "call_tool", call_tool)
    reply, tools, _ = await ask(jarvis, "Blade.")
    assert reply == want and tools == ["media"]


async def test_blade_with_unknown_media_state_goes_to_the_ai(jarvis):
    jarvis.fake_hub.now_playing = None
    reply, _, _ = await ask(jarvis, "Blade.")
    assert reply is None


async def _no_sleep(_s):
    return None


@pytest.mark.parametrize("said,method", HUB)
async def test_hub_call(jarvis, said, method):
    reply, tools, hub = await ask(jarvis, said)
    assert method in hub, f"{said!r} -> {reply!r} tools={tools} hub={hub}"


# (said, words the reply must contain), no tool
REPLIES = [
    ("Bye.", "Goodbye."),
    ("Can you tell me how to say wish baggy in the English?", "What's left?"),
    ("How do I say وش باقي لك in English?", "What do you have left?"),
    ("Hi.", "I'm here"),
    ("Speak.", "I'm here"),
    ("hello", "I'm here"),
    ("Thank you very much. Thank you.", "welcome"),
    ("thanks", "welcome"),
    ("Yeah.", "Okay"),
    ("No, no, no.", "Okay"),
    ("Refresh", "F5"),
    ("Press enter.", "Enter"),
    ("Breast enter.", "Enter"),                     # hub.log 2026-11-24: "Press" heard as Breast / Breath
    ("Breast X.", "X"),
    ("Breath and Tap.", "Tab"),
    ("Briss F", "F"),                               # hub.log 2026-11-26
    ("press enter in the pc", "Enter"),
    ("Enter.", "Enter"),                            # hub.log 2026-11-26: went to the LLM, "not sure what you mean"
    ("Okay, enter.", "Enter"),
    ("Escape.", "Esc"),
    ("Tab", "Tab"),
    ("Backspace.", "Backspace"),
    ("close this window", "Alt+F4"),
    ("close this tab", "Ctrl+W"),
    ("take a screenshot", "Win+Shift+S"),
    ("show desktop", "Win+D"),
    ("what time is it", "It's"),
    ("what day is it", "Today is"),
    ("prayer time", " is in "),
    ("Break time.", " is in "),
    ("Great time.", " is in "),
    ("when is maghrib", "Maghrib is in"),
    ("prayer times today", "Fajr"),
    ("search inside youtube", "What should I search YouTube for?"),
    ("claude usage", "usage"),
    ("What model are you using?", "thinking with"),
    ("remember that my favorite game is deadlock", "remember"),
]


@pytest.mark.parametrize("said,words", REPLIES)
async def test_reply(jarvis, said, words, monkeypatch):
    if "model" in said.lower():               # "what model": with Bionic up (conftest has it closed)
        async def up():
            return True
        monkeypatch.setattr(jarvis, "lm_up", up)
    reply, tools, hub = await ask(jarvis, said)
    assert reply and words in reply, f"{said!r} -> {reply!r} tools={tools}"


# Noise, other languages from PC sound, and Whisper loops: answered at once, no AI, nothing done
NOISE = [
    "Þau sjálf kokkumanum.",
    "Ygg sem blem mýða karls.",
    "Geð mér mændar aftar tím minút.",
    "S.T.R.S.T.R.S.T.R.S.T.",
    "Jarvis, Zeg, Zeg, Zeg, Zeg, Zeg, Zeg, Zeg.",
]


@pytest.mark.parametrize("said", NOISE)
async def test_noise(jarvis, said):
    reply, tools, hub = await ask(jarvis, said)
    assert reply == NOT_UNDERSTOOD and not tools and not hub


# Real questions / chat: must reach the AI (None), and must not run anything on the way
TO_AI = [
    "Tell me a joke.",
    "Explain how cars work.",
    "Sing a song.",
    "Can you speak in Arabic?",
    "Tell me a false sentence.",
    "Jarvis, what hotel are you using right now?",
    "I'll see you soon.",
    "open my phone",
]


@pytest.mark.parametrize("said", TO_AI)
async def test_goes_to_ai(jarvis, said):
    reply, tools, hub = await ask(jarvis, said)
    assert reply is None and not tools and not hub, f"{said!r} -> {reply!r} {tools} {hub}"


async def test_open_two_apps(jarvis):
    reply, tools, _ = await ask(jarvis, "open discord and spotify")
    assert tools == ["open_app", "open_app"] and reply == "Opened Discord and Spotify."


async def test_search_follow_up(jarvis):
    await ask(jarvis, "search for cats")
    reply, tools, _ = await ask(jarvis, "on youtube")
    assert tools == ["open_url"] and "cats" in jarvis.tools[0][1]["url"]
    reply, tools, _ = await ask(jarvis, "try google")          # a search on YouTube is a search too: chains
    assert tools == ["web_search"] and jarvis.tools[0][1]["query"] == "cats"
    await ask(jarvis, "what time is it")                        # anything else in between ends it
    reply, tools, _ = await ask(jarvis, "on youtube")
    assert tools == [] and reply == "What should I search YouTube for?"


async def test_open_it_in_the_web(jarvis):
    # hub.log 2026-12-09: after a lookup, "Open it in the web." opened the app "it in" and Jarvis said the guard's
    # note to the model out loud. Now it opens the last search; with none, it goes to the AI.
    reply, tools, _ = await ask(jarvis, "Open it in the web.")
    assert reply is None and not tools
    jarvis._last_search = ("Succession TV show", __import__("time").monotonic())   # what web_lookup leaves
    reply, tools, _ = await ask(jarvis, "Open it in the web.")
    assert tools == ["web_search"] and jarvis.tools[0][1]["query"] == "Succession TV show"
    await ask(jarvis, "search for cats")
    reply, tools, _ = await ask(jarvis, "open that in chrome")
    assert tools == ["web_search"] and jarvis.tools[0][1]["query"] == "cats"


async def test_model_notes_never_spoken(jarvis, monkeypatch):
    # A tool's note to the model that comes back on the quick path goes to the model, not to the speaker.
    async def quick(text):
        return "Skipped: the user did not ask for it in. Don't open or close apps they didn't name."

    async def chain(text, on_sentence=None):
        return "the model's answer"
    monkeypatch.setattr(jarvis, "quick", quick)
    monkeypatch.setattr(jarvis, "_chain_answer", chain)
    jarvis.voice_turn = False
    assert await jarvis._handle("Open it in the web.") == "the model's answer"


async def test_search_asks_then_takes_the_answer(jarvis):
    reply, _, _ = await ask(jarvis, "search inside youtube")
    assert reply.startswith("What should I search")
    reply, tools, _ = await ask(jarvis, "funny cats")
    assert tools == ["open_url"] and "funny+cats" in jarvis.tools[0][1]["url"]


async def test_tasks(jarvis):
    assert (await ask(jarvis, "add a task review the invoice"))[0] == "Added task 1: review the invoice."
    assert (await ask(jarvis, "add buy milk to my to-do list"))[0] == "Added task 2: buy milk."
    assert "already task 1" in (await ask(jarvis, "add a task Review the invoice"))[0]
    assert (await ask(jarvis, "add that to my tasks"))[0].startswith("Which task?")
    assert (await ask(jarvis, "list my tasks"))[0] == "1. review the invoice. 2. buy milk."
    assert (await ask(jarvis, "complete task one"))[0] == "Completed: review the invoice."
    assert (await ask(jarvis, "complete task 5"))[0] == "No open task numbered 5."
    assert (await ask(jarvis, "what's on my task list"))[0] == "2. buy milk."


async def test_memory(jarvis):
    await ask(jarvis, "remember that my favorite game is deadlock")
    reply, _, _ = await ask(jarvis, "what do you remember")
    assert "deadlock" in reply.lower()


@pytest.mark.parametrize("instance, expected", [("local-instance", True), (None, False), (OSError("offline"), False)])
async def test_preload_reports_model_availability(jarvis, monkeypatch, instance, expected):
    async def model(_client):
        if isinstance(instance, Exception):
            raise instance
        return instance

    monkeypatch.setattr(jarvis, "_lm_model", model)
    assert await jarvis.preload_gemma() is expected


@pytest.mark.parametrize("said", [
    'Reminder renamed to "English learning" for 2:00 PM today.',     # hub.log 2026-11-24, no tool was called
    "Set a daily reminder for 2:04 PM.", "Changed the reminder to 3 PM.", "Your timer is set for 5 minutes.",
    "I've renamed it.", "Opened Chrome."])
def test_claimed_actions_are_caught(said):
    assert brain.CLAIM.search(said)


@pytest.mark.parametrize("said", ["It's 3 PM.", "You have one reminder: every day at 2 PM, English learning.",
                                  "Why did the computer go to the doctor? Because it had a virus!", "Goodbye!"])
def test_plain_answers_are_not_claims(said):
    assert not brain.CLAIM.search(said)


@pytest.mark.parametrize("said", [
    "Stop talking.",                     # hub.log 2026-11-26 16:40: the AI said it "cannot stop talking" for 13 s
    "Jarvis, stop talking.", "Shut up.", "Be quiet.", "Okay, enough.", "That's enough.", "Quiet please.",
    "Stop speaking now.", "You talk too much.", "اسكت", "خلاص اسكت",
])
async def test_stop_talking_is_instant_and_silent(jarvis, said):
    reply, tools, hub = await ask(jarvis, said)
    assert reply and "stop_speaking" in hub and jarvis.silent and not tools, (said, reply, hub)


@pytest.mark.parametrize("said", ["Stop the video.", "Talk to me.", "Stop.", "Stop the timer."])
async def test_other_stops_are_not_shut_up(jarvis, said):
    reply, tools, hub = await ask(jarvis, said)
    assert "stop_speaking" not in hub, (said, reply, hub)


@pytest.mark.parametrize("said", ["Sup.", "Sob.", "Stop.", "Stop it.", "Okay, stop.", "Enough.", "خلاص"])
async def test_stop_right_after_a_barge_in_hushes(jarvis, said):
    """hub.log 2026-11-26 16:47: "Jarvis" cut him off, then "stop" was heard as "Sup." and the AI said "Sup!"."""
    import time
    jarvis.fake_hub.barged_at = time.time()
    try:
        reply, tools, hub = await ask(jarvis, said)
    finally:
        del jarvis.fake_hub.barged_at
    assert reply and "stop_speaking" in hub and jarvis.silent and not tools, (said, reply, hub, tools)


async def test_sup_without_a_barge_in_is_not_a_hush(jarvis):
    reply, tools, hub = await ask(jarvis, "Sup.")
    assert "stop_speaking" not in hub


def test_long_failures_are_cut_to_one_breath():
    long = ("Claude's answer: I couldn't check this properly. My folder searches returned nothing usable, so I have "
            "no deployment logs or status for Safi, Nabd, Canvas, or Qassa. I also haven't confirmed that the other "
            "four folders exist. If you tell me where Sanad deploys, such as Vercel, Firebase, or Docker, I'll check.")
    out = brain.first_sentences(long)
    assert out.endswith(".") and len(out.split()) <= 40 and out.startswith("Claude's answer: I couldn't")
    assert brain.first_sentences("Opened Chrome.") == "Opened Chrome."


def test_claude_answers_are_not_failed_tools():
    assert "Claude's answer: I couldn't check that.".startswith(brain.ANSWER_RESULTS)
