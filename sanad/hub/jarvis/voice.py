"""Always-on voice pipeline fed by the phone mic (16 kHz mono int16 over WebSocket).

idle --"hey jarvis"--> recording --silence--> thinking (Whisper -> Brain -> Piper) --> idle
dictating: no wake word; every phrase (split on silence) is transcribed and typed where the cursor is.
"""
import asyncio
import collections
import concurrent.futures
import contextlib
import glob
import logging
import os
import re
import sys
import time

import numpy as np
from background import spawn

log = logging.getLogger("voice")

RATE = 16000
WAKE_CHUNK = 1280           # 80 ms, what openWakeWord expects
WAKE_THRESHOLD = 0.4        # was 0.5: real calls scored 0.50-0.56 (2026-11-18), so some fell just under
BARGE_THRESHOLD = 0.45      # "Jarvis" while he talks stops him; a bit stricter so his own voice can't do it
NEAR_MISS = 0.2             # peaks between this and the threshold are logged, to tune it
VAD_FRAME = 480             # 30 ms
SPEECH_PROB = 0.3           # far-field phone mic gives low Silero scores
ENERGY_RATIO = 2.5          # ...so also count "clearly louder than the room" as speech
ENERGY_MIN = 250
END_SILENCE_S = 0.7         # stop after this much silence once speech started
NO_SPEECH_GIVEUP_S = 4.0    # detectors heard nothing: transcribe what we have anyway
CALL_TAIL_S = 0.3           # live call: the mic is sent again this long after his voice stops (room echo)
IGNORE_START_S = 0.35       # the wake chime may be in the first moments: don't count it as speech
WHISPER_PROMPT = ("Jarvis voice commands: open Chrome, search the web for, find files named, play, pause, volume up, "
                  "mute, next track, lock the PC, webcam on, speak on phone, Claude status, dictation, press enter, "
                  "type hello, ask Claude, ask Codex, pray time, prayer time, when is Maghrib, play soundboard, live, live call.")
PROMPT_TOKENS = 215         # Whisper keeps at most 223 prompt tokens; the rest would be cut from the front


def build_prompt(words: list[str], count_tokens=None) -> tuple[str, int, int]:
    """Command phrases + as many names as fit (most important first).
    Returns (prompt, tokens used, how many names fit)."""
    count = count_tokens or (lambda t: len(t) // 4 + 1)
    prompt = WHISPER_PROMPT
    names: list[str] = []
    for w in words:
        trial = prompt + " Names: " + ", ".join(names + [w]) + "."
        if count(trial) > PROMPT_TOKENS:
            break
        names.append(w)
    if names:
        prompt = prompt + " Names: " + ", ".join(names) + "."
    return prompt, count(prompt), len(names)


MAX_RECORD_S = 15.0
WAKE_COOLDOWN_S = 1.5       # ignore the wake word right after a reply (our own TTS)

DICT_END_SILENCE_S = 0.9   # dictation: a pause this long ends a phrase
DICT_MAX_PHRASE_S = 20.0
DICT_TIMEOUT_MIN = 10.0    # default: dictation stops by itself after this many minutes without speech (0 = never)
PREROLL_CHUNKS = 4         # ~320 ms kept before speech starts, so first syllables aren't cut
HELD_CHUNKS = 75           # ~6 s of audio kept while a command is processed ("type" -> dictation keeps it)
PROMPT_KEEP_S = 20.0       # dictation: the previous phrase guides Whisper's casing/punctuation for this long

HALLUCINATIONS = {"", "thank you.", "thanks for watching.", "you", "bye.", "thank you", "."}
# Whisper's subtitle-credit hallucinations from noise ("Sous-titrage Société Radio-Canada", 2026-11-19)
HALLUC_RE = re.compile(r"sous-titr|radio-canada|subtitles? by|amara\.org|thanks for watching|please subscribe|"
                       r"اشتركوا في القناة|ترجمة نانسي", re.I)
# what Whisper "hears" in silence / noise while dictating (never typed)
DICT_JUNK = re.compile(
    r"^\W*(thank you|thanks for watching|thank you for watching|you|bye|uh|um|hmm|mm|ah|"
    r"subtitles? by.*|transcri\w+ by.*|please subscribe.*|"
    r"اشتركوا في القناة|اشترك في القناة|ترجمة .*|شكرا|شكراً|شكرا لكم|شكرا للمشاهدة|موسيقى|"
    r"\[.*\]|\(.*\)|♪.*)\W*$", re.I)


from config import LOG_DIR  # noqa: E402

LAST_WAV = LOG_DIR / "last_utterance.wav"
MISHEARD_DIR = LOG_DIR / "misheard"     # commands that came out garbled, kept to tune recognition (newest 30)
UNSURE_TEMP = 0.8      # Whisper's fallback temperature at or above which a command transcript is flagged unsure
# same as brain.GARBLED: letters from scripts the user never speaks to Jarvis (Icelandic ð/þ, Greek, Cyrillic, CJK...)
GARBLED = re.compile(r"[ðþæÆøØåÅÐÞͰ-ϿЀ-ӿऀ-ॿ぀-ヿ一-鿿가-힯]")


def _keep_misheard(audio: np.ndarray, text: str) -> None:
    try:
        MISHEARD_DIR.mkdir(exist_ok=True)
        name = time.strftime("%Y%m%d-%H%M%S")
        _save_wav(MISHEARD_DIR / f"{name}.wav", audio)
        (MISHEARD_DIR / f"{name}.txt").write_text(text, encoding="utf-8")
        old = sorted(MISHEARD_DIR.glob("*.wav"))[:-30]
        for p in old:
            p.unlink(missing_ok=True)
            p.with_suffix(".txt").unlink(missing_ok=True)
    except Exception:
        log.exception("could not keep the misheard clip")


def _is_arabic(text: str) -> bool:
    return bool(re.search(r"[؀-ۿ]", text))


def _rms(chunk: np.ndarray) -> float:
    return float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2)))


def _save_wav(path, audio: np.ndarray) -> None:
    import wave
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())


def _add_cuda_dlls() -> None:
    base = os.path.join(sys.prefix, "Lib", "site-packages", "nvidia")
    for d in glob.glob(os.path.join(base, "*", "bin")):
        os.add_dll_directory(d)
        os.environ["PATH"] = d + os.pathsep + os.environ["PATH"]


class Voice:
    def __init__(self, on_state, on_text, on_wake=None, on_dictation=None, on_nothing=None):
        """on_state(state, extra), on_text(text), on_wake(), on_dictation(text) are async callbacks into the hub."""
        self.on_state = on_state
        self.on_text = on_text
        self.last_pcm: tuple[str, bytes] | None = None     # (words, 16 kHz PCM) of the turn being answered
        # () -> bool: Talks with Gemini Live is on (server.py). Then a command is checked for Arabic first: Arabic is
        # written down in Arabic and goes to Gemini (user, 2026-12-08: "Arabic only in Gemini Live")
        self.arabic_ok = None
        self.on_wake = on_wake
        self.on_dictation = on_dictation
        self.on_nothing = on_nothing     # async () -> seconds: only "Hey Jarvis" was said; hub says "Yes?"
        self.on_dict_timeout = None      # async (): dictation stopped by itself (hub tells the user)
        self.on_barge = None             # async (): "Jarvis" was said while he talks -> hub stops the speech
        self.on_call_audio = None        # (pcm bytes): a live call is on (state "call"): every packet goes to Gemini
        self.talking_until = 0.0         # set by the hub: Jarvis's own voice plays until then
        self._followup = False           # this recording is the second chance after "Yes?"
        self._turn_speech = False
        self._near = 0.0                 # highest wake score of the current near miss
        self.dict_lang = "auto"          # dictation language: auto | en | ar
        self.unsure = False              # the command being handled now was a Whisper guess (UNSURE_TEMP)
        self.dict_timeout_min = DICT_TIMEOUT_MIN
        self._dict_last = 0.0
        self._dict_prev = ("", 0.0)      # last typed phrase + when (prompt for the next one)
        self._preroll: collections.deque = collections.deque(maxlen=PREROLL_CHUNKS)
        self._held: collections.deque = collections.deque(maxlen=HELD_CHUNKS)   # audio heard while "thinking"
        self._dict_queue: asyncio.Queue | None = None
        self.last_audio = 0.0            # time.time() of the last mic packet (admin health)
        self.level = 0                   # RMS of the last packet fed to Jarvis (int16 units)
        self.state = "loading"
        self.enabled = True
        self._buf = np.zeros(0, dtype=np.int16)
        self._rec: list[np.ndarray] = []
        self._rec_started = 0.0
        self._speech_seen = False
        self._last_speech = 0.0
        self._cooldown_until = 0.0
        self._noise = 300.0          # running RMS of background noise (int16 units)
        self.ring = collections.deque(maxlen=80)   # ~20 s of 4096-ish sample packets
        self.received = 0
        self._max_prob = 0.0
        self.oww = self.vad = self.whisper = None
        # The wake-word and VAD models run on this one thread, never on the hub's event loop: oww.predict every 80 ms
        # blocked the loop 150-200 ms at times (hub.log), stalling PC sound to the phone and every request (review
        # step 2.1, 2026-12-10). One worker = calls stay in order (the models keep state between chunks).
        self._infer = concurrent.futures.ThreadPoolExecutor(1, thread_name_prefix="voice-models")
        self._feed_lock = asyncio.Lock()     # one feed at a time (two mic sockets, the dictation replay)
        self._feed_owner: asyncio.Task | None = None
        self.vocab: list[str] = []       # app names + user words, most important first (set by the hub)
        self._prompt_cache: tuple[tuple, str] | None = None

    # ------------------------------------------------------------ models
    def load(self) -> None:
        from openwakeword.model import Model
        from openwakeword.vad import VAD
        self.oww = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")
        self.vad = VAD()
        _add_cuda_dlls()
        from faster_whisper import WhisperModel
        try:
            self.whisper = WhisperModel("large-v3-turbo", device="cuda", compute_type="int8_float16")
        except Exception as e:
            log.warning("CUDA whisper failed (%s); using CPU small.en", e)
            self.whisper = WhisperModel("small.en", device="cpu", compute_type="int8")
        log.info("voice models loaded")

    async def start(self) -> None:
        t = time.time()
        await asyncio.to_thread(self.load)
        log.info("voice ready in %.1fs", time.time() - t)
        await self._set("idle")

    async def _set(self, state: str, **extra) -> None:
        self.state = state
        await self.on_state(state, extra)

    # ------------------------------------------------------------ models, off the event loop
    async def _wake_score(self, chunk: np.ndarray) -> float:
        return await asyncio.get_running_loop().run_in_executor(self._infer, self._wake_score_now, chunk)

    def _wake_score_now(self, chunk: np.ndarray) -> float:
        return self.oww.predict(chunk).get("hey_jarvis", 0.0)

    async def _speech_prob(self, chunk: np.ndarray) -> float:
        return await asyncio.get_running_loop().run_in_executor(self._infer, self._speech_prob_now, chunk)

    def _speech_prob_now(self, chunk: np.ndarray) -> float:
        return self.vad.predict(chunk, frame_size=VAD_FRAME)

    def _reset_wake(self) -> None:
        """Queued behind any score still being computed, so the next chunk always sees the reset model."""
        self._infer.submit(self.oww.reset)

    # ------------------------------------------------------------ audio in
    async def feed(self, pcm: bytes) -> None:
        self.last_audio = time.time()
        if self.oww is None or not self.enabled:
            return
        samples = np.frombuffer(pcm, dtype=np.int16)
        if len(samples):
            self.level = int(np.sqrt(np.mean(samples.astype(np.float32) ** 2)))   # /admin mic level bar
        self.ring.append(samples)                      # last ~20 s, for /api/debug/dump
        self.received += len(samples)
        async with self._feeding():
            await self._feed_chunks(samples)

    @contextlib.asynccontextmanager
    async def _feeding(self):
        """The feed lock, unless this task already holds it (a callback inside feed must never deadlock the mic)."""
        me = asyncio.current_task()
        if self._feed_owner is me:
            yield
            return
        async with self._feed_lock:
            self._feed_owner = me
            try:
                yield
            finally:
                self._feed_owner = None

    async def _feed_chunks(self, samples: np.ndarray) -> None:
        self._buf = np.concatenate([self._buf, samples])
        while len(self._buf) >= WAKE_CHUNK:
            chunk, self._buf = self._buf[:WAKE_CHUNK], self._buf[WAKE_CHUNK:]
            if self.state == "idle":
                await self._idle(chunk)
            elif self.state == "recording":
                await self._recording(chunk)
            elif self.state == "dictating":
                await self._dictating(chunk)
            elif self.state == "call":
                await self._calling(chunk)
            elif self.state == "thinking":
                self._held.append(chunk)   # kept in case the command was "type": the user keeps talking
                if time.time() < self.talking_until:     # answer already playing: "Jarvis" stops it
                    await self._barge(await self._wake_score(chunk), listen=False)

    async def _idle(self, chunk: np.ndarray) -> None:
        score = await self._wake_score(chunk)
        if score < 0.1:   # track the room's background level while nobody is talking
            self._noise = 0.95 * self._noise + 0.05 * _rms(chunk)
            if self._near:
                log.info("wake word near miss (%.2f, threshold %.2f)", self._near, WAKE_THRESHOLD)
                self._near = 0.0
        elif score < WAKE_THRESHOLD and score >= NEAR_MISS:
            self._near = max(self._near, score)
        if time.time() < self.talking_until and await self._barge(score, listen=True):
            return
        if score >= WAKE_THRESHOLD and time.time() > self._cooldown_until:
            log.info("wake word (%.2f)", score)
            self._reset_wake()
            self._near = 0.0
            self._followup = False
            self._rec, self._speech_seen, self._last_speech, self._max_prob = [], False, 0.0, 0.0
            await self._set("recording")
            if self.on_wake:
                spawn(self.on_wake(), "on_wake")

    async def _barge(self, score: float, listen: bool) -> bool:
        """The user said "(Hey) Jarvis" while Jarvis was talking: stop talking at once (hub.on_barge).
        listen: also record what comes next ("Jarvis, open Chrome"); silence after it says nothing (no "Yes?")."""
        if score < BARGE_THRESHOLD or not self.on_barge:
            return False
        log.info("barge-in: wake word while talking (%.2f), stopping speech", score)
        self._reset_wake()
        self.talking_until = 0.0
        self._cooldown_until = 0.0
        await self.on_barge()
        if listen:
            self._near = 0.0
            self._followup = True                  # nothing said after it = stay quiet
            self._rec, self._speech_seen, self._last_speech, self._max_prob = [], False, 0.0, 0.0
            await self._set("recording")
        return True

    async def _recording(self, chunk: np.ndarray) -> None:
        # time is measured in audio samples, not wall clock (robust to network bursts)
        self._rec.append(chunk)
        now = sum(len(c) for c in self._rec) / RATE
        prob = await self._speech_prob(chunk)
        loud = _rms(chunk) > max(ENERGY_MIN, self._noise * ENERGY_RATIO)
        self._max_prob = max(self._max_prob, prob)
        if (prob >= SPEECH_PROB or loud) and now > IGNORE_START_S:
            self._speech_seen, self._last_speech = True, now
        if self._speech_seen and now - self._last_speech >= END_SILENCE_S:
            await self._finish()
        elif not self._speech_seen and now >= NO_SPEECH_GIVEUP_S:
            # the detectors missed it; let Whisper (with its own VAD) decide
            log.info("no clear speech after wake word (max vad %.2f, noise %.0f); transcribing anyway",
                     self._max_prob, self._noise)
            await self._finish()
        elif now >= MAX_RECORD_S:
            await self._finish()

    # ------------------------------------------------------------ live call (gemini_live.LiveCall)
    async def start_call(self) -> None:
        """Everything the mic hears goes to Gemini Live (on_call_audio) until stop_call: no wake word, no Whisper."""
        self._rec, self._speech_seen = [], False
        self._held.clear()
        self._reset_wake()
        await self._set("call")

    async def stop_call(self) -> None:
        if self.state == "call":
            await self._set("idle")
            self._reset_wake()
            self.hold(WAKE_COOLDOWN_S)

    async def _calling(self, chunk: np.ndarray) -> None:
        """Half duplex: while his voice plays the mic isn't sent (he'd hear himself on a speaker and stop); "Jarvis"
        over him still stops him (barge-in), then the mic is his again at once."""
        if time.time() < self.talking_until + CALL_TAIL_S:
            if time.time() < self.talking_until:
                await self._barge(await self._wake_score(chunk), listen=False)
            return
        if self.on_call_audio:
            self.on_call_audio(chunk.tobytes())

    # ------------------------------------------------------------ dictation
    async def start_dictation(self, replay: bool = False) -> None:
        """replay: also type what was said while the "type" command itself was being processed."""
        if self.whisper is None:
            return
        async with self._feeding():        # live audio waits until the replay is done, so it can't jump ahead
            held = list(self._held) if replay else []
            self._held.clear()
            self._rec, self._speech_seen, self._last_speech = [], False, 0.0
            self._preroll.clear()
            self._dict_last = time.time()
            self._dict_prev = ("", 0.0)
            self._cooldown_until = 0.0
            if self._dict_queue is None:
                self._dict_queue = asyncio.Queue()
                spawn(self._dict_worker(), "dictation worker")
            self.state = "dictating"
            for chunk in held:
                await self._dictating(chunk, live=False)
            if held:
                log.info("dictation: replayed %.1fs said right after the command", len(held) * WAKE_CHUNK / RATE)
        await self._set("dictating")

    async def stop_dictation(self, discard: bool = False) -> None:
        """discard: drop phrases not typed yet (the user said "stop": what came after it isn't text)."""
        if self.state == "dictating":
            if discard:
                while self._dict_queue and not self._dict_queue.empty():
                    self._dict_queue.get_nowait()
            elif self._speech_seen and self._rec:
                self._queue_phrase()
            self._rec, self._speech_seen = [], False
            await self._set("idle")
            self._reset_wake()
            self.hold(WAKE_COOLDOWN_S)

    async def _dictating(self, chunk: np.ndarray, live: bool = True) -> None:
        if live and time.time() < self._cooldown_until:          # our own voice/beep is playing
            return
        prob = await self._speech_prob(chunk)
        loud = _rms(chunk) > max(ENERGY_MIN, self._noise * ENERGY_RATIO)
        speech = prob >= SPEECH_PROB or loud
        if not self._speech_seen:
            self._preroll.append(chunk)
            if speech:
                self._rec = list(self._preroll)
                self._speech_seen, self._last_speech = True, len(self._rec) * WAKE_CHUNK / RATE
                self._dict_last = time.time()
            else:
                self._noise = 0.97 * self._noise + 0.03 * _rms(chunk)
                limit = float(self.dict_timeout_min or 0) * 60
                if live and limit > 0 and time.time() - self._dict_last > limit:
                    log.info("dictation timed out (%.0f min without speech)", limit / 60)
                    await self.stop_dictation()
                    if self.on_dict_timeout:
                        spawn(self.on_dict_timeout(), "dictation timeout")
            return
        self._rec.append(chunk)
        now = sum(len(c) for c in self._rec) / RATE
        if speech:
            self._last_speech = now
            self._dict_last = time.time()
        if now - self._last_speech >= DICT_END_SILENCE_S or now >= DICT_MAX_PHRASE_S:
            self._queue_phrase()

    def _queue_phrase(self) -> None:
        audio = np.concatenate(self._rec).astype(np.float32) / 32768.0
        self._rec, self._speech_seen = [], False
        self._preroll.clear()
        self._dict_queue.put_nowait(audio)

    async def _dict_worker(self) -> None:
        """Phrases are typed in the order they were spoken, while the mic keeps listening."""
        while True:
            audio = await self._dict_queue.get()
            try:
                text = await asyncio.to_thread(self.transcribe_dictation, audio)
                if not text or DICT_JUNK.match(text):
                    if text:
                        log.info("dictation: ignored %r (noise)", text)
                    continue
                if self.on_dictation:
                    await self.on_dictation(text)
            except Exception:
                log.exception("dictation phrase failed")

    def transcribe_dictation(self, audio: np.ndarray) -> str:
        """Dictation: English or Arabic only ("auto" on a short phrase can pick Welsh, Malay... and type nonsense).
        The previous phrase is the prompt, so a sentence split by a pause keeps its casing and punctuation."""
        lang = self.dict_lang if self.dict_lang in ("en", "ar") else None
        if lang is None:
            try:
                _, _, probs = self.whisper.detect_language(audio)
                p = dict(probs)
                lang = "ar" if p.get("ar", 0) > p.get("en", 0) else "en"
            except Exception:
                lang = "en"
        prev, ts = self._dict_prev
        prompt = prev if prev and time.time() - ts < PROMPT_KEEP_S and _is_arabic(prev) == (lang == "ar") else None
        t = time.time()
        _save_wav(LAST_WAV, audio)
        segs, _ = self.whisper.transcribe(audio, language=lang, beam_size=5, vad_filter=True,
                                          initial_prompt=prompt, condition_on_previous_text=False)
        text = " ".join(s.text.strip() for s in segs).strip()
        log.info("dictated [%s] %r (%.2fs)", lang, text, time.time() - t)
        if text and not DICT_JUNK.match(text):
            self._dict_prev = (text[-200:], time.time())
        return text

    def hold(self, seconds: float) -> None:
        """Ignore the wake word for a while (e.g. while our own TTS reply is playing)."""
        self._cooldown_until = max(self._cooldown_until, time.time() + seconds)

    async def _finish(self) -> None:
        # don't block the mic socket: process in the background, drop audio meanwhile
        audio = np.concatenate(self._rec).astype(np.float32) / 32768.0
        self._rec = []
        self._turn_speech = self._speech_seen
        self._held.clear()
        await self._set("thinking")
        spawn(self._process(audio), "voice turn")

    async def _process(self, audio: np.ndarray) -> None:
        relisten = False
        try:
            try:
                heard = await asyncio.to_thread(self.transcribe, audio, "en_cmd")
            except Exception:
                log.exception("command transcription failed")
                heard = None
            text = heard.strip() if isinstance(heard, str) else ""
            if text and not self._turn_speech:
                # "no clear speech after wake word ... transcribing anyway": the VAD never heard a voice, so the words
                # are Whisper's guess at room noise / PC sound. hub.log 2026-12-05..09: all 14 such transcripts were
                # junk ("Thank you.", "Konnichiwa, Narita...", "And the 500 you can.") and the model then said "Sorry,
                # I didn't catch that." out loud. Unsure = only the quick path (a clear command) may still take it.
                self.unsure = True
            farewell = text.lower().rstrip(".!?") == "bye"
            junk = (not self._turn_speech or self.unsure) if farewell else text.lower() in HALLUCINATIONS
            if (junk or HALLUC_RE.search(text) or GARBLED.search(text)
                    or not re.search(r"[^\W_]", text)):
                log.info("ignored empty/hallucinated transcript %r", text)
                # only "Hey Jarvis", then silence: the user is waiting for us. Say "Yes?" and listen once more
                if not self._turn_speech and not self._followup and self.on_nothing:
                    seconds = await self.on_nothing()
                    await asyncio.sleep(seconds + 0.4)          # don't record our own "Yes?"
                    relisten = True
                elif self._turn_speech or text:
                    await self.on_text("")                     # ask for a repeat without routing noise as a command
            else:
                # the recording itself goes along: Talks with Gemini Live hears it (ui_voice.heard picks it up)
                self.last_pcm = (text, (np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
                await self.on_text(text)
        except Exception:
            log.exception("voice turn failed")
        finally:
            self.last_pcm = None
            self.unsure = False                       # typed text from /admin is never "unsure"
            self._reset_wake()
            self._buf = np.zeros(0, dtype=np.int16)
            if relisten:
                log.info("listening again after \"Yes?\"")
                self._followup = True
                self._rec, self._speech_seen, self._last_speech, self._max_prob = [], False, 0.0, 0.0
                await self._set("recording")
            elif self.state not in ("dictating", "call"):   # the command started dictation / a live call: keep it
                self.hold(WAKE_COOLDOWN_S)
                await self._set("idle")
            self._held.clear()

    def count_tokens(self, text: str) -> int:
        try:
            return len(self.whisper.hf_tokenizer.encode(" " + text, add_special_tokens=False).ids)
        except Exception:
            return len(text) // 4 + 1

    def prompt_info(self) -> dict:
        prompt, tokens, n = build_prompt(self.vocab, self.count_tokens if self.whisper else None)
        return {"prompt": prompt, "tokens": tokens, "limit": PROMPT_TOKENS, "names_used": n, "names_total": len(self.vocab)}

    def prompt(self) -> str:
        key = tuple(self.vocab)
        if not self._prompt_cache or self._prompt_cache[0] != key:
            info = self.prompt_info()
            self._prompt_cache = (key, info["prompt"])
            log.info("whisper prompt: %d tokens, %d of %d names", info["tokens"], info["names_used"], info["names_total"])
        return self._prompt_cache[1]

    def _run_whisper(self, audio: np.ndarray, language: str | None, prompt: str | None,
                     temperature=None) -> tuple[str, float]:
        """One Whisper pass -> (text, highest temperature used; > 0 = its fallback sampling kicked in)."""
        kw = {} if temperature is None else {"temperature": temperature}
        segs, _ = self.whisper.transcribe(audio, language=language, beam_size=5, vad_filter=True,
                                          initial_prompt=prompt, condition_on_previous_text=False, **kw)
        segs = list(segs)
        text = " ".join(s.text.strip() for s in segs).strip()
        return text, max((getattr(s, "temperature", 0.0) or 0.0 for s in segs), default=0.0)

    def _spoke_arabic(self, audio: np.ndarray) -> bool:
        """Only while Gemini Live is on (arabic_ok()): one language check (~1 encoder pass) before the English pass."""
        try:
            if not self.arabic_ok():
                return False
            _, _, probs = self.whisper.detect_language(audio)
            p = dict(probs)
            return p.get("ar", 0) > max(0.5, p.get("en", 0))
        except Exception:
            log.exception("language check failed")
            return False

    def transcribe(self, audio: np.ndarray, lang: str = "en") -> str:
        """lang "en" = commands (with the command vocabulary prompt); "auto"/"ar"/... = dictation.

        Commands that come out in another script ("Geð mér mændar aftar tím minút." for "give me a reminder after
        ten minutes", 2026-11-21): Whisper's first pass was unsure, so it fell back to sampling at a higher
        temperature, which drifts into Icelandic and the like even with English forced. Retry greedy (temperature
        0) with and then without the vocabulary prompt and keep the first English-looking result."""
        t = time.time()
        _save_wav(LAST_WAV, audio)   # for debugging recognition quality
        command = lang == "en_cmd" or lang is None
        language = None if lang in ("auto", None) else lang.replace("_cmd", "")
        prompt = self.prompt() if command else None
        if command and self.arabic_ok is not None and self._spoke_arabic(audio):
            text, temp = self._run_whisper(audio, "ar", None)
            self.unsure = temp >= UNSURE_TEMP
            log.info("heard [ar] %r (%.2fs%s)", text, time.time() - t, f", temperature {temp:.1f}" if temp else "")
            return text
        text, temp = self._run_whisper(audio, language, prompt)
        first = text
        # temperature >= 0.8: greedy decoding failed its checks and sampling took over, so the words are a guess
        # (2026-11-21: Arabic chatter from a Discord call, "heard" at 1.0, got a made-up answer about a project).
        # The brain tells the LLM to say "Sorry, I didn't catch that" unless the words clearly make sense.
        # A long one that needed any fallback is chatter too: 11 s of people talking ("...that's Jarvis. Yes, Jarvis.")
        # at 0.2 got "I'm here, Jarvis." (2026-11-26); the commands in that log were all 2-12 words at 0.
        self.unsure = command and (temp >= UNSURE_TEMP or temp > 0 and len(text.split()) >= 15)
        if command and GARBLED.search(text):
            _keep_misheard(audio, text)
            for p in (prompt, None):
                text, temp = self._run_whisper(audio, language, p, temperature=0.0)
                if not GARBLED.search(text):
                    break
            log.info("re-heard %r -> %r (greedy%s)", first, text, "" if p else ", no prompt")
        log.info("heard %r (%.2fs%s)", text, time.time() - t, f", temperature {temp:.1f}" if temp else "")
        return text
