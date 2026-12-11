"""Nonsense voice turns are dropped silently, and Arabic is Gemini Live's (user's Q&A, 2026-12-08). The phrases are
real false wakes from hub.log 2026-12-05..08: each one went to the local model and came back, 1-95 s later, as a
spoken "Sorry, I didn't catch that." Nothing here talks to a model: the chain and Gemini are fakes."""
import numpy as np
import pytest

from jarvis import brain
from jarvis import gemini_live

LOG_NOISE = [
    ("Hats, Saat, la, la, la, la, la, la, la, la, la, la.", "word loop"),
    ("OBS, OBS, OBS.", "word loop"),
    ("1. 1. 1. 1. 2. 1. 2.", "word loop"),
    ("Come on, come on, come on.", "word loop"),
    ("No, I don't want to see you. Oh, oh, oh, oh, oh, oh, oh.", "word loop"),
    ("Uuuuuh.", "filler"),
    ("Awww.", "filler"),
    ("Um.", "filler"),
    ("", "empty"),
]
REAL = ["open chrome", "volume up", "What does CLI stand for?", "Give me a joke.", "Hmm, open Chrome",
        "Oh no, close it", "Type.", "Okay.", "what's the weather tomorrow", "Explain the thing in my clipboard."]


@pytest.mark.parametrize("said, why", LOG_NOISE)
def test_log_noise_is_noise(said, why):
    assert brain.noise_reason(said) == why


@pytest.mark.parametrize("said", REAL)
def test_real_requests_are_not_noise(said):
    assert brain.noise_reason(said) == ""


def test_a_whisper_guess_is_noise_and_arabic_is_seen():
    assert brain.noise_reason("I'll go over here, bro.", unsure=True) == "whisper guessed"
    assert brain.is_arabic("تتكلم عربي؟")
    assert brain.is_arabic("Harpiyan, الحين V-RAM هو اللي تشتغل فيه AI. طيب لو عندي رامات يشتغل فيها AI ولا?")
    assert not brain.is_arabic("open chrome") and not brain.is_arabic("")


def test_tape_is_type():
    assert brain.fix_heard("Tape.") == "Type." and brain.fix_heard("I need tape") == "I need tape"


# ------------------------------------------------------------------ the brain
class FakeLive:
    def __init__(self, on):
        self._on, self.calls = on, []

    def on(self):
        return self._on

    async def turn(self, text, audio, context=""):
        self.calls.append(text)
        return "مرحبا"


@pytest.fixture
def chain(jarvis, monkeypatch):
    asked = []

    async def answer(text, on_sentence=None):
        asked.append(text)
        jarvis.route = "gemma"
        return brain.NOT_UNDERSTOOD if "catch" in text else "An answer."
    monkeypatch.setattr(jarvis, "_chain_answer", answer)
    return asked


async def _say(jarvis, text, voice=True, unsure=False):
    jarvis.voice_turn, jarvis.unsure = voice, unsure
    reply = await jarvis.handle(text)
    return reply, jarvis.silent


async def test_spoken_noise_never_reaches_a_model_and_is_silent(jarvis, chain):
    for said, _ in LOG_NOISE:
        reply, silent = await _say(jarvis, said)
        assert silent and reply == brain.NOT_UNDERSTOOD, said
    reply, silent = await _say(jarvis, "what is the capital of Peru", unsure=True)
    assert silent
    assert chain == []
    assert jarvis.voice_turn is False                    # reset after every turn


async def test_typed_text_is_never_dropped(jarvis, chain):
    reply, silent = await _say(jarvis, "OBS, OBS, OBS.", voice=False)
    assert reply == "An answer." and not silent and chain == ["OBS, OBS, OBS."]


async def test_a_spoken_didnt_catch_from_the_model_is_not_said(jarvis, chain):
    reply, silent = await _say(jarvis, "please catch this")
    assert reply == brain.NOT_UNDERSTOOD and silent
    reply, silent = await _say(jarvis, "please catch this", voice=False)
    assert not silent                                    # typed: the chat shows it as always


async def test_arabic_hint_once_then_silent_and_gemini_when_on(jarvis, chain, monkeypatch):
    jarvis.live = FakeLive(False)
    reply, silent = await _say(jarvis, "تتكلم عربي؟")
    assert "Gemini Live" in reply and not silent
    reply, silent = await _say(jarvis, "طيب بما")
    assert silent                                        # the hint was just given
    jarvis.live = FakeLive(True)
    monkeypatch.setattr(gemini_live, "ready", lambda: True)
    jarvis.live_audio = b"pcm"
    reply, _ = await _say(jarvis, "تتكلم عربي؟")
    assert reply == "مرحبا" and jarvis.live.calls == ["تتكلم عربي؟"]
    assert chain == []


def test_gemini_gets_the_arabic_rule_instead_of_english_only(jarvis):
    assert gemini_live.ENGLISH_ONLY in jarvis.system(cloud=True)


# ------------------------------------------------------------------ voice.py: the language check
def test_arabic_check_only_while_gemini_is_on():
    from jarvis import voice as voice_mod
    v = voice_mod.Voice.__new__(voice_mod.Voice)
    checks = []

    class Whisper:
        def detect_language(self, audio):
            checks.append(1)
            return "ar", 0.9, [("ar", 0.9), ("en", 0.05)]
    v.whisper = Whisper()
    audio = np.zeros(1600, np.float32)
    v.arabic_ok = lambda: False
    assert not v._spoke_arabic(audio) and not checks
    v.arabic_ok = lambda: True
    assert v._spoke_arabic(audio) and checks
