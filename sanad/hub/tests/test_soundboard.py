"""Soundboard toggle: a second tap on a playing sound stops it (no real audio: no stream is opened)."""
import asyncio

import numpy as np

from pc import soundboard


def test_second_tap_stops_the_sound():
    async def run():
        b = soundboard.Soundboard()
        sent = []

        async def notify(state):
            sent.append(state)
        b.notify = notify
        audio = np.zeros((48000, 2), np.float32)
        for out in (b.cable, b.local):
            out.voices["clip-1"] = [audio, 0, 1.0]
        b.playing["clip-1"] = {"name": "has has", "started": 0, "ms": 1000}

        text = await b.play("clip-1")
        assert text == "Stopped has has"
        assert "clip-1" not in b.playing
        assert not b.cable.voices and not b.local.voices
        assert sent and sent[-1]["playing"] == []

    asyncio.run(run())


SOUNDS = [{"id": "1", "name": "has has"}, {"id": "2", "name": "Bye Bye"}, {"id": "3", "name": "milany"},
          {"id": "4", "name": "صافى يا صافى"}]


def test_find_by_name():
    assert soundboard.find_by_name("has has has", SOUNDS)["id"] == "1"      # Whisper said it three times
    assert soundboard.find_by_name("bye bye", SOUNDS)["id"] == "2"
    assert soundboard.find_by_name("milanie", SOUNDS)["id"] == "3"
    assert soundboard.find_by_name("صافى يا صافى", SOUNDS)["id"] == "4"
    assert soundboard.find_by_name("thunder", SOUNDS) is None
    assert soundboard.find_by_name("", SOUNDS) is None
    assert soundboard.find_by_name("hashas", SOUNDS)["id"] == "1"           # hub.log 2026-11-23: "Play hashas."
    assert soundboard.find_by_name("safi yasafi", SOUNDS)["id"] == "4"      # an Arabic name said in English letters
    assert soundboard.find_by_name("Safi, Ya Safi", SOUNDS)["id"] == "4"
    assert soundboard.find_by_name("sad music", SOUNDS, min_score=0.85) is None
    assert soundboard.find_by_name("despacito", SOUNDS, min_score=0.85) is None


def test_find_by_number():
    """The number on the phone's tile: 1 = the first sound in Safi's order."""
    assert soundboard.find_by_name("3", SOUNDS)["id"] == "3"
    assert soundboard.find_by_name("number three", SOUNDS)["id"] == "3"
    assert soundboard.find_by_name("number 2", SOUNDS)["id"] == "2"
    assert soundboard.find_by_name("number to", SOUNDS)["id"] == "2"       # Whisper writes "to" for "two"
    assert soundboard.find_by_name("sound four", SOUNDS)["id"] == "4"
    assert soundboard.find_by_name("9", SOUNDS) is None                     # only 4 sounds
    assert soundboard.find_by_name("0", SOUNDS) is None
    assert soundboard.sound_number("has has") is None
    assert soundboard.sound_number("for") is None
