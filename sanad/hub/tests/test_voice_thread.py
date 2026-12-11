"""The wake-word and VAD models run on voice's own worker thread, never on the hub's event loop (review step 2.1).
oww.predict on the loop blocked it 150-200 ms at times, stalling PC sound to the phone and every request."""
import asyncio
import threading
import time
from types import SimpleNamespace as NS

import numpy as np

from jarvis import voice as voice_mod


async def _nothing(*a, **k):
    return None


def _voice(score=0.0):
    v = voice_mod.Voice(on_state=_nothing, on_text=_nothing)
    calls = []

    def predict(chunk):
        calls.append(("predict", threading.current_thread().name))
        return {"hey_jarvis": score}

    v.oww = NS(predict=predict, reset=lambda: calls.append(("reset", threading.current_thread().name)))
    v.state = "idle"
    return v, calls


async def test_wake_word_runs_off_the_event_loop():
    v, calls = _voice()
    await v.feed(np.zeros(1280 * 3, np.int16).tobytes())
    assert [c[0] for c in calls] == ["predict"] * 3
    assert all(name.startswith("voice-models") for _, name in calls)
    assert threading.current_thread().name not in {name for _, name in calls}


async def test_wake_word_found_and_model_reset_before_the_next_chunk():
    v, calls = _voice(score=0.9)
    v._cooldown_until = 0.0
    await v.feed(np.zeros(1280, np.int16).tobytes())
    assert v.state == "recording"
    v.vad = NS(predict=lambda chunk, frame_size: (calls.append(("vad", "")), 0.0)[1])
    await v.feed(np.zeros(1280, np.int16).tobytes())
    assert [c[0] for c in calls] == ["predict", "reset", "vad"]


async def test_a_slow_model_does_not_block_the_loop():
    v, _ = _voice()
    slow = v.oww.predict

    def predict(chunk):
        time.sleep(0.3)
        return slow(chunk)
    v.oww.predict = predict
    ticks = []

    async def ticker():
        for _ in range(5):
            ticks.append(time.monotonic())
            await asyncio.sleep(0.02)
    await asyncio.gather(v.feed(np.zeros(1280, np.int16).tobytes()), ticker())
    assert max(b - a for a, b in zip(ticks, ticks[1:], strict=False)) < 0.2


async def test_dictation_replay_comes_before_live_audio():
    v, _ = _voice()
    v.whisper = object()
    v._dict_queue = asyncio.Queue()          # no worker task needed here
    order = []

    def vad(chunk, frame_size):
        order.append(int(chunk[0]))
        time.sleep(0.01)
        return 0.0
    v.vad = NS(predict=vad)
    v.state = "thinking"
    for i in range(1, 4):                    # said while the "type" command was being handled
        v._held.append(np.full(1280, i, np.int16))
    live = np.full(1280, 9, np.int16).tobytes()
    await asyncio.gather(v.start_dictation(replay=True), v.feed(live))
    assert order == [1, 2, 3, 9]
    assert v.state == "dictating"


async def test_a_callback_inside_feed_cannot_deadlock_the_mic():
    v, _ = _voice(score=0.9)
    v.whisper = object()
    v._dict_queue = asyncio.Queue()
    v.vad = NS(predict=lambda chunk, frame_size: 0.0)
    v.state = "thinking"
    v.talking_until = time.time() + 5         # he is talking: "Jarvis" barges in

    async def barge():                        # a hub callback that starts dictation from inside feed
        await v.start_dictation()
    v.on_barge = barge
    await asyncio.wait_for(v.feed(np.zeros(1280, np.int16).tobytes()), 2)
    assert v.state == "dictating"
