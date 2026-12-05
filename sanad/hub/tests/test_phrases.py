"""Rules the hub checks before Jarvis's brain (phrases.py), plus small parsers."""
from datetime import date

import pytest

import brain
import commands
import prayer
from phrases import (ALLOW, CANT_HEAR, DENY, DICTATE_AGAIN, DICTATE_OFF, DICTATE_OFF_AR, PC_AUDIO_OFF, PC_AUDIO_ON, REPEAT, SPEAK_PC, SPEAK_PHONE,
                     dictation_request, dictation_request_lang, split_phone_suffix)


@pytest.mark.parametrize("said", ["Sound on Phone", "Sound and Phone.", "play the sound on the phone",
                                  "Make the sound on the phone.", "طلع الصوت من الجوال",
                                  "Sound, on, phone.", "Make the sound on the horn."])     # hub.log 2026-11-24
def test_pc_audio_on(said):
    assert PC_AUDIO_ON.search(said)


@pytest.mark.parametrize("said", ["sound back to the pc", "رجع الصوت للكمبيوتر", "audio on the headphones",
                                  "Bling the sound on the ABC.", "Sound, on, PC."])
def test_pc_audio_off(said):
    assert PC_AUDIO_OFF.search(said)


@pytest.mark.parametrize("said,rule", [("speak on phone", SPEAK_PHONE), ("Spík on the mobile, talk on phone", SPEAK_PHONE),
                                       ("speak on pc", SPEAK_PC), ("Speak in BC", SPEAK_PC)])
def test_speaker(said, rule):
    assert rule.search(said)


@pytest.mark.parametrize("said", ["Repeat that.", "say that again", "What did you say?",
                                  "I couldn't hear you before. Repeat what you say.",
                                  "I cannot hear you repeat what you say."])
def test_repeat(said):
    assert REPEAT.search(said)


def test_cant_hear():
    assert CANT_HEAR.search("I couldn't hear you before. Repeat what you say.")
    assert not CANT_HEAR.search("Repeat that.")


@pytest.mark.parametrize("said,on,text", [
    ("type hello", True, "hello"),
    ("dictation", True, ""),
    ("Type what I'm saying right now. Hello there", True, "Hello there"),
    ("I want to type", True, ""),
    ("I need to write a message to Ali", True, ""),
    ("write a message to Ali", True, ""),
    ("open chrome", False, ""),
    ("Hey, type.", True, ""),                        # hub.log 2026-11-27: went to the AI
    ("hype", False, ""),                             # only as the whole sentence, via fix_heard
])
def test_dictation_request(said, on, text):
    assert dictation_request(said) == (on, text)


@pytest.mark.parametrize("said,text,lang", [
    ("Type in Arabic.", "", "ar"),
    ("type in arabic", "", "ar"),
    ("Start typing in Arabic.", "", "ar"),
    ("Arabic typing.", "", "ar"),
    ("type arabic", "", "ar"),
    ("Type what I say in Arabic.", "", "ar"),
    ("Type in Arabic. Marhaba", "", "ar"),           # heard as English: not typed
    ("I want to type in Arabic", "", "ar"),
    ("type in english hello", "hello", "en"),
    ("type hello", "hello", None),
    ("type", "", None),
])
def test_dictation_language(said, text, lang):
    assert dictation_request_lang(said) == (True, text, lang)


@pytest.mark.parametrize("said", ["stop", "stop typing", "that's it", "Jarvis, stop", "خلاص", "ستوب", "ستوب.", "Stop.",
                                  "وغف", "وقف", "قف"])     # hub.log 2026-11-26: "وغف" was typed three times
def test_dictation_off(said):
    assert DICTATE_OFF.match(said)


def test_dictation_off_not_text():
    assert not DICTATE_OFF.match("stop the car at the corner")
    assert not DICTATE_OFF.match("وقف السيارة")


@pytest.mark.parametrize("said", ["top", "Top.", "stob", "stop"])   # Arabic typing: "stop" heard as "top"
def test_dictation_off_arabic_typing(said):
    assert DICTATE_OFF_AR.match(said)
    assert not DICTATE_OFF_AR.match("top of the page")


@pytest.mark.parametrize("said,want", [
    ("what time is it on the phone", ("what time is it", True)),
    ("tell me a joke, phone", ("tell me a joke", True)),
    ("open my phone", ("open my phone", False)),
    ("call phone", ("call phone", False)),
    ("what time is it", ("what time is it", False)),
])
def test_phone_suffix(said, want):
    assert split_phone_suffix(said) == want


@pytest.mark.parametrize("said,rule", [("allow", ALLOW), ("Jarvis, approve", ALLOW), ("yes", ALLOW),
                                       ("deny", DENY), ("no", DENY)])
def test_approvals(said, rule):
    assert rule.match(said)


@pytest.mark.parametrize("text,secs", [("10 minutes", 600), ("half an hour", 1800), ("an hour and a half", 5400),
                                       ("1 hour 20 minutes", 4800), ("90 seconds", 90), ("five minutes", 300)])
def test_parse_duration(text, secs):
    assert brain.parse_duration(text) == secs


@pytest.mark.parametrize("heard,means", [("OpenStream.io", "Open Stream.io"), ("in BC", "in PC"),
                                         ("Claude stealth", "Claude status"),
                                         ("Hype.", "Type"), ("Taip.", "Type"), ("Hey, hype.", "Type")])   # hub.log 2026-11-27
def test_fix_heard(heard, means):
    assert brain.fix_heard(heard).lower().rstrip(".") == means.lower()


def test_prayer_times_riyadh():
    """Umm al-Qura, Riyadh: 2026-11-21 matched the real Isha alert in hub.log (6:35 PM)."""
    t = {n: d.strftime("%H:%M") for n, d in prayer.times(date(2026, 11, 21))}
    assert t == {"Fajr": "04:52", "Sunrise": "06:13", "Dhuhr": "11:39", "Asr": "14:44", "Maghrib": "17:05", "Isha": "18:35"}


def test_isha_in_ramadan():
    t = dict(prayer.times(date(2026, 3, 1)))            # Ramadan 1447
    assert (t["Isha"] - t["Maghrib"]).seconds == 120 * 60


def test_friday_is_jumuah():
    names = [n for n, _ in prayer.times(date(2026, 11, 20))]
    assert "Jumuah" in names and "Dhuhr" not in names


CMDS = [{"id": "1", "enabled": True, "phrases": ["movie time"], "steps": []},
        {"id": "2", "enabled": True, "phrases": ["play * on youtube"], "steps": []},
        {"id": "3", "enabled": False, "phrases": ["secret"], "steps": []}]


def test_commands_match():
    assert commands.match("Movie time.", CMDS)[0]["id"] == "1"
    c, caught, how = commands.match("play lofi beats on youtube", CMDS)
    assert (c["id"], caught, how) == ("2", "lofi beats", "words")
    assert commands.match("movie dime", CMDS)[2] == "close"
    assert commands.match("secret", CMDS) is None
    assert commands.match("open chrome", CMDS) is None
    assert commands.fill({"q": "{}"}, "cats") == {"q": "cats"}


def test_command_wildcard_keeps_word_boundaries():
    assert commands.match("playground on youtube", CMDS) is None
    assert commands.match("play cats onyoutube", CMDS) is None
    assert commands.match("play on youtube", CMDS) is None
    assert commands.match("Play   cats and dogs on YouTube!", CMDS)[1] == "cats and dogs"
    assert commands.match("youtube cats", [{"phrases": ["youtube*"]}])[1] == "cats"


@pytest.mark.parametrize("said", ["Hey Jarvis", "Hey Jarvis.", "Jarvis", "Type", "Hey Jarvis, type.", "typing mode"])
def test_dictate_again_not_typed(said):          # hub.log 2026-11-27: these were typed into the document
    assert DICTATE_AGAIN.match(said)


@pytest.mark.parametrize("said", ["", "OK", "Hey", "type the letter", "and make an accurate measurement", "Jarvis is great"])
def test_dictate_again_keeps_text(said):
    assert not DICTATE_AGAIN.match(said)
