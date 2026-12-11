"""Gemini Live (2026-12-08, phase 3 of the Mila rebuild; idea after Mila, github.com/Faris372/Mila, CC BY-NC 4.0,
FatihMakes; no Mila code copied): Jarvis can TALK through Google's Gemini Live, speech to speech, in one of its 30
voices, instead of Whisper text -> the AI models chain -> Kokoro.

How a voice turn goes when it's on (settings.gemini.talk, /admin → Jarvis → Settings → Brain → Talks with):
  "Hey Jarvis" + the recording are Sanad's as always (voice.py); Whisper still writes the words down, so the user's
  own commands, buttons, typing mode and the instant quick path (open Chrome, volume, timers...) stay instant and
  local. Anything that would go to an AI goes to Gemini instead, AS AUDIO (LiveTalk.turn): it hears the user itself,
  answers in its voice (streamed to the PC or phone speaker through UIHub.play_pcm), and runs Jarvis's skills as
  tools (every skill in skills.py, through Brain.call_tool, like any brain). One session stays open for follow-ups
  ("and tomorrow?") and closes after IDLE_S without talk.
  If Gemini fails before it said or did anything, the AI models chain + Kokoro answer the same words (Brain._handle).
Typed questions (/admin, /api/ask, Pocket) never go to Gemini: they have no voice to hear.
The key: sanad/data/gemini.key (gitignored, github_sync/public_repo keep *.key out; Home → Setup saves it, or the user
puts it there). Sent only to Google's API; never logged or sent to a page.
"""
import asyncio
import io
import logging
import re
import time
import wave

import config
import secret_file

log = logging.getLogger("gemini")

KEY_FILE = config.GEMINI_KEY_FILE
RATE_IN = 16000               # what voice.py records: 16-bit mono PCM
RATE_OUT = 24000              # what Gemini Live speaks
IDLE_S = 180                  # close the session after this long without a turn (follow-ups keep its memory)
TURN_S = 45                   # one turn (with tool calls) at most
# seconds of audio gathered before the first / each next piece is played. The first keeps a cushion against network
# jitter; after it, small pieces keep the queue fed (2026-12-10: NEXT_S was 1.6 s, and every piece left a gap on the
# PC; the PC now plays them through one open stream, server._PcStream, and the phone schedules them back to back)
FIRST_S, NEXT_S = 0.6, 0.4
AFTER_TOOL_S = 12             # after a tool answer, wait this long for Gemini's words about it
READ_S = 8                    # Reader: one line in Gemini's voice at most, else Kokoro says it
READ_CACHE = 64               # Reader: short lines kept ("Yes?", "Done.", "Opening Chrome.")
READ_MIN_S = 0.15             # Reader: less audio than this per word = it was cut short (seen once: 8 words, 0.8 s)

# (id, name, note): the Live models, best first; a model that's gone or refused is skipped (_connect)
MODELS = [
    ("models/gemini-3.1-flash-live-preview", "Gemini 3.1 Flash Live", "warm, has feelings"),
    ("models/gemini-3.8-live", "Gemini 3.8 Live", "about 1.3 s to the first word"),
    ("models/gemini-4-live", "Gemini 4 Live", "fast, flatter voice"),
    ("models/gemini-2.5-flash-native-audio-preview-12-2025", "Gemini 2.5 Native Audio", "older, steady"),
]
MODEL_IDS = [m[0] for m in MODELS]
# Gemini's prebuilt voices: (name, character, gender)
VOICES = [
    ("Charon", "Informative", "man"), ("Puck", "Upbeat", "man"), ("Kore", "Firm", "woman"),
    ("Fenrir", "Excitable", "man"), ("Aoede", "Breezy", "woman"), ("Zephyr", "Bright", "woman"),
    ("Leda", "Youthful", "woman"), ("Orus", "Firm", "man"), ("Callirrhoe", "Easy-going", "woman"),
    ("Autonoe", "Bright", "woman"), ("Enceladus", "Breathy", "man"), ("Iapetus", "Clear", "man"),
    ("Umbriel", "Easy-going", "man"), ("Algieba", "Smooth", "man"), ("Despina", "Smooth", "woman"),
    ("Erinome", "Clear", "woman"), ("Algenib", "Gravelly", "man"), ("Rasalgethi", "Informative", "man"),
    ("Laomedeia", "Upbeat", "woman"), ("Achernar", "Soft", "woman"), ("Alnilam", "Firm", "man"),
    ("Schedar", "Even", "man"), ("Gacrux", "Mature", "woman"), ("Pulcherrima", "Forward", "woman"),
    ("Achird", "Friendly", "man"), ("Zubenelgenubi", "Casual", "man"), ("Vindemiatrix", "Gentle", "woman"),
    ("Sadachbia", "Lively", "man"), ("Sadaltager", "Knowledgeable", "man"), ("Sulafat", "Warm", "woman"),
]
VOICE_NAMES = [v[0] for v in VOICES]
DEFAULTS = {"talk": False, "model": MODEL_IDS[0], "voice": "Charon"}
# brain.py's rule 5 (Kokoro can't speak Arabic); Gemini's voice can: Arabic is Gemini-only (user, 2026-12-08 Q&A)
REPEAT_MAX = 2                # the same tool call (same args) at most this often per thing the user said
# hub.log 2026-12-09 20:03: open_app YouTube was refused and Gemini called it 51 times in 30 s
REPEAT_STOP = ("Stopped: you already made this exact call and it didn't work. Do not call it again; tell the user "
               "in one short sentence what happened.")
# hub.log 2026-12-09: misheard noise came out as Japanese and Gemini answered in Japanese
ONLY_AR_EN = ("Reply only in Arabic or English. If the user's words come out in any other language, you misheard "
              "them: ask them to say it again, in the language they mostly use (Arabic or English). ")


def repeat_guard(seen: dict, name: str, args: dict) -> str | None:
    """REPEAT_STOP once this exact call was made REPEAT_MAX times (seen = this utterance's counts), else None."""
    key = f"{name} {sorted((str(k), str(v)) for k, v in (args or {}).items())}"
    seen[key] = seen.get(key, 0) + 1
    if seen[key] <= REPEAT_MAX:
        return None
    if seen[key] == REPEAT_MAX + 1:
        log.info("tool %s %s called again: stopped (asked %d times already)", name, args, REPEAT_MAX)
    return REPEAT_STOP


ENGLISH_ONLY = "Your reply is spoken by an English-only voice: always reply in English, even when the user speaks Arabic. "
SAY_STYLE = ("\n\nYOU ARE SPEAKING OUT LOUD through Gemini Live, in your own voice: answer in one to three short "
             "spoken sentences, no lists, no markdown, no emoji. Answer in the language the user spoke. Use your "
             "tools to act or look things up, exactly as described above; never claim you did something without "
             "the tool. The user may ask follow-up questions: you remember this conversation.\n")


# a Gemini API key: the classic "AIza…" or Google's newer "AQ.…" (AI Studio, 2026; tried live 2026-12-08)
KEY_RE = re.compile(r"AIza[A-Za-z0-9_\-]{30,}|AQ\.[A-Za-z0-9_\-]{30,}")


def key() -> str:
    return secret_file.read_protecting(KEY_FILE, "Sanad Gemini key")


def ready() -> bool:
    return bool(KEY_RE.fullmatch(key()))


def save_key(text: str) -> str:
    k = (text or "").strip()
    if not KEY_RE.fullmatch(k):
        raise ValueError("That doesn't look like a Gemini API key (it starts with AIza or AQ.). Get one at "
                         "aistudio.google.com → Get API key (not the project name gen-lang-client-…).")
    secret_file.write(KEY_FILE, k, "Sanad Gemini key")
    log.info("Gemini key saved")                     # never the key
    return "Gemini key saved. Turn on Gemini Live in Jarvis → Settings → Brain → Talks with."


def model_name(mid: str) -> str:
    return next((n for i, n, _ in MODELS if i == mid), mid.split("/")[-1])


def wav(pcm: bytes, rate: int = RATE_OUT) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return out.getvalue()


def louder(pcm: bytes, volume: float) -> bytes:
    """A fixed gain for streamed pieces (Kokoro's per-sentence peak normalizing would make every piece a different
    loudness): volume 2.5 (the 250 % default) = x1.25, soft above 0.8 so it never clips."""
    import numpy as np
    x = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768 * max(0.2, volume / 2)
    a = np.abs(x)
    over = a > 0.8
    if over.any():
        x[over] = np.sign(x[over]) * (0.8 + 0.2 * np.tanh((a[over] - 0.8) / 0.2))
    return (x * 32767).astype(np.int16).tobytes()


def _schema(skill_tools: list[dict]):
    from google.genai import types
    return [types.Tool(function_declarations=[
        types.FunctionDeclaration(name=t["name"], description=t.get("description", ""),
                                  parameters_json_schema=t.get("parameters") or {"type": "object", "properties": {}})
        for t in skill_tools])]


class Failed(RuntimeError):
    """A turn failed. acted: something was already said or done (then nothing may answer it again)."""
    def __init__(self, msg: str, acted: bool):
        super().__init__(msg)
        self.acted = acted


class LiveTalk:
    def __init__(self, hub, brain, settings_of):
        """settings_of(): the hub's settings["gemini"] (live: /admin changes apply at the next turn)."""
        self.hub, self.brain, self.settings_of = hub, brain, settings_of
        self._cm = self._s = None
        self._key = ("", "")                  # (model, voice) of the open session
        self._last = 0.0
        self._closer: asyncio.Task | None = None
        self._lock = asyncio.Lock()
        self._previews: dict[str, bytes] = {}
        self.model_used = ""
        self._client_obj = None
        self._client_key = ""
        self.last_error = ""
        self.call_wanted = False              # Gemini called live_call during a turn: the hub starts the call after it
        self._stale = False                   # this session must not be reused (go_away, words still to come)

    # ------------------------------------------------------------ state
    def cfg(self) -> dict:
        return {**DEFAULTS, **(self.settings_of() or {})}

    def on(self) -> bool:
        return bool(self.cfg().get("talk")) and ready()

    def _client(self):
        """One client per key (building it makes an SSL context, ~150 ms)."""
        k = key()
        if self._client_obj is None or self._client_key != k:
            from google import genai
            self._client_obj = genai.Client(api_key=k, http_options={"api_version": "v1beta"})
            self._client_key = k
        return self._client_obj

    def _config(self, voice: str, system: str | None, tools: bool = True, call: bool = False,
                resume: str | None = None):
        """call: a live call (LiveCall): Gemini's own voice detection decides when the user finished, and the
        session can be resumed after Google drops it (resume = the last handle)."""
        from google.genai import types
        speech = types.SpeechConfig(voice_config=types.VoiceConfig(
            prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice)))
        if system is None:                         # a preview: read the text, nothing else
            return types.LiveConnectConfig(response_modalities=["AUDIO"], speech_config=speech,
                                           system_instruction="Read the user's text aloud exactly as written, once. Add nothing.")
        from jarvis import skills
        extra = ({"session_resumption": types.SessionResumptionConfig(handle=resume)} if call else
                 # one turn: Sanad already cut it (wake word + silence): tell Gemini exactly where it starts and ends
                 {"realtime_input_config": types.RealtimeInputConfig(
                     automatic_activity_detection=types.AutomaticActivityDetection(disabled=True))})
        return types.LiveConnectConfig(
            response_modalities=["AUDIO"], speech_config=speech, system_instruction=system,
            tools=_schema(skills.tools(local=False)) if tools else None,
            output_audio_transcription=types.AudioTranscriptionConfig(),
            input_audio_transcription=types.AudioTranscriptionConfig(),
            context_window_compression=types.ContextWindowCompressionConfig(sliding_window=types.SlidingWindow()),
            **extra)

    async def _connect(self, voice: str, system: str | None, call: bool = False, resume: str | None = None):
        """Open a session on the picked model; one that's gone or refused -> the next in MODELS."""
        picked = self.cfg().get("model")
        order = [picked] + [m for m in MODEL_IDS if m != picked] if picked in MODEL_IDS else list(MODEL_IDS)
        last = None
        client = await asyncio.to_thread(self._client)       # first build is ~150 ms: not on the event loop
        for mid in order:
            cm = client.aio.live.connect(model=mid, config=self._config(voice, system, call=call,
                                                                               resume=resume))
            try:
                s = await asyncio.wait_for(cm.__aenter__(), 15)
            except Exception as e:                 # not found / not allowed for this key / quota: try the next
                last = e
                log.info("Gemini Live %s refused: %s", model_name(mid), str(e)[:160])
                if re.search(r"API key|PERMISSION_DENIED|401|403", str(e)):
                    break                          # the key itself: every model will say the same
                continue
            self.model_used = mid
            return cm, s
        raise last or RuntimeError("no Gemini Live model answered")

    async def close(self) -> None:
        cm, self._cm, self._s = self._cm, None, None
        if cm is not None:
            try:
                await cm.__aexit__(None, None, None)
            except Exception:
                pass

    async def _close_when_idle(self) -> None:
        try:
            while True:
                async with self._lock:
                    if self._s is None:
                        return
                    remaining = IDLE_S - (time.time() - self._last)
                    if remaining <= 0:
                        log.info("Gemini Live: closed after %d s without talk", IDLE_S)
                        await self.close()
                        return
                await asyncio.sleep(max(1.0, remaining))
        except asyncio.CancelledError:
            pass

    def voice(self) -> str:
        v = self.cfg().get("voice")
        return v if v in VOICE_NAMES else DEFAULTS["voice"]

    def system(self) -> str:
        mine = model_name(self.model_used or self.cfg().get("model") or MODEL_IDS[0])
        think = f"Google's {mine} through Gemini Live, in the cloud"
        return self.brain.system(cloud=True, think=think).replace(
            ENGLISH_ONLY, "Your voice speaks Arabic and English: reply in the language the user spoke. "
            "For translation, use the requested target language. A phrase inside an English question can be "
            "Saudi Arabic. If you cannot make out the phrase, ask the user to repeat just that part. " + ONLY_AR_EN)

    async def _session(self):
        c = self.cfg()
        want = (c["model"], self.voice())
        if self._s is not None and self._key == want and time.time() - self._last < IDLE_S and not self._stale:
            return self._s
        self._stale = False
        await self.close()
        system = self.system() + SAY_STYLE
        self._cm, self._s = await self._connect(want[1], system)
        self._key = want
        log.info("Gemini Live: session open (%s, voice %s)", model_name(self.model_used), want[1])
        if self._closer is None or self._closer.done():
            self._closer = asyncio.create_task(self._close_when_idle())
        return self._s

    # ------------------------------------------------------------ one voice turn
    async def turn(self, text: str, pcm: bytes, context: str = "", gen: int | None = None) -> str:
        """The user's recorded words (16 kHz PCM) in, Gemini's spoken answer out (played as it comes). Returns what
        Gemini said (its own transcript) for the conversation, the phone and the diary. Raises Failed."""
        from google.genai import types
        st = {"played": False, "acted": False}
        seen: dict = {}                      # repeat_guard: this question's tool calls
        buf, said = bytearray(), []
        async with self._lock:
            previous = self._s
            try:
                s = await self._session()
            except Exception as e:
                self.last_error = str(e)[:200]
                raise Failed(f"couldn't open Gemini Live: {e}", False) from None

            async def flush(final: bool = False) -> None:
                need = int(RATE_OUT * 2 * (FIRST_S if not st["played"] else NEXT_S))
                if buf and (final or len(buf) >= need):
                    piece = bytes(buf)
                    buf.clear()
                    st["played"] = True
                    await self.hub.play_pcm(piece, RATE_OUT, gen)

            async def run() -> None:
                if context:                     # the time, the PC's state, what the Brain knows about this
                    await s.send_client_content(turns=types.Content(role="user", parts=[types.Part(text=context)]),
                                                turn_complete=False)
                if pcm:
                    await s.send_realtime_input(activity_start=types.ActivityStart())
                    step = RATE_IN * 2                  # one second per message
                    for i in range(0, len(pcm), step):
                        await s.send_realtime_input(audio=types.Blob(data=pcm[i:i + step],
                                                                     mime_type=f"audio/pcm;rate={RATE_IN}"))
                    await s.send_realtime_input(activity_end=types.ActivityEnd())
                else:
                    await s.send_client_content(turns=types.Content(role="user", parts=[types.Part(text=text)]),
                                                turn_complete=True)
                # After a tool answer Gemini first closes the turn that held the call, THEN speaks about the result
                # in a new one (hub.log 2026-12-09: "Opened the soundboard" was played as the answer to the NEXT
                # question, every answer one turn late). So a turn_complete with a tool answer still unanswered
                # waits for that reply, AFTER_TOOL_S at most.
                st["waiting"] = False
                while True:
                    done = False
                    if st["waiting"]:
                        try:
                            done = await asyncio.wait_for(one_round(), AFTER_TOOL_S)
                        except asyncio.TimeoutError:      # it had nothing to say: what it may say later must not
                            self._stale = True            # become the next question's answer -> a fresh session
                            return
                    else:
                        done = await one_round()
                    if done:
                        return

            async def one_round() -> bool:
                """One s.receive() round (it ends at a turn_complete). True = this question is answered."""
                got = done = False
                async for msg in s.receive():
                    got = True
                    if msg.tool_call and msg.tool_call.function_calls:
                        answers = []
                        for fc in msg.tool_call.function_calls:
                            st["acted"] = True
                            log.info("tool %s %s (Gemini)", fc.name, dict(fc.args or {}))
                            if fc.name == "live_call" and (fc.args or {}).get("on", True) is not False:
                                # it heard "live" / "call" better than Whisper: the call starts right after this
                                # turn (brain._live_answer); opening it now would close this very session
                                self.call_wanted = True
                                result = ("The live call starts the moment you finish speaking: say only a few "
                                          "words like 'Go ahead, I'm listening.'")
                            elif (stop := repeat_guard(seen, fc.name or "", dict(fc.args or {}))):
                                result = stop
                            else:
                                try:
                                    result = await self.brain.call_tool(fc.name or "", dict(fc.args or {}))
                                except Exception as e:      # the AI hears what went wrong, like every brain
                                    result = f"That failed: {e}"
                            answers.append(types.FunctionResponse(id=fc.id, name=fc.name,
                                                                  response={"result": str(result)[:4000]}))
                        await s.send_tool_response(function_responses=answers)
                        st["waiting"] = True                 # its words about the result are still to come
                    sc = msg.server_content
                    if sc is not None:
                        if sc.model_turn:
                            for p in sc.model_turn.parts or []:
                                if p.inline_data and p.inline_data.data:
                                    buf.extend(p.inline_data.data)
                                    st["waiting"] = False
                            await flush()
                        if sc.output_transcription and sc.output_transcription.text:
                            said.append(sc.output_transcription.text)
                            st["waiting"] = False
                        if sc.turn_complete:
                            done = not st["waiting"]
                    if msg.go_away is not None:              # Google ends the session soon: a new one next turn
                        self._stale = True
                if not got:
                    raise ConnectionError("Gemini closed the session")
                return done

            try:
                try:
                    await asyncio.wait_for(run(), TURN_S)
                except Exception as e:
                    if (s is not previous or st["played"] or st["acted"]
                            or "client inactivity" not in str(e).lower()):
                        raise
                    log.info("Gemini Live: reopening session after client inactivity")
                    await self.close()
                    buf.clear()
                    said.clear()
                    s = await self._session()
                    await asyncio.wait_for(run(), TURN_S)
                await flush(final=True)
            except Exception as e:
                self.last_error = str(e)[:200]
                await self.close()                        # a broken session is never reused
                raise Failed(f"Gemini Live turn failed: {type(e).__name__}: {str(e)[:160]}",
                             st["played"] or st["acted"]) from None
            finally:
                self._last = time.time()
        reply = re.sub(r"\s+", " ", "".join(said)).strip()
        return reply or ("Done." if st["acted"] else "")

    # ------------------------------------------------------------ "Hear him" on a Gemini voice
    async def preview(self, voice: str, sentence: str = "Hello, I'm Jarvis. This is how I sound.") -> bytes:
        """That voice saying one sentence (24 kHz PCM). Cached per voice for the hub's lifetime."""
        if voice not in VOICE_NAMES:
            raise ValueError("Pick one of the Gemini voices.")
        if not ready():
            raise ValueError("Add your Gemini key first (Home → Setup).")
        if voice in self._previews:
            return self._previews[voice]
        pcm = bytearray()
        cm, s = await self._connect(voice, None)
        try:
            await s.send_realtime_input(text=sentence)

            async def recv():
                async for msg in s.receive():
                    sc = msg.server_content
                    if sc and sc.model_turn:
                        for p in sc.model_turn.parts or []:
                            if p.inline_data and p.inline_data.data:
                                pcm.extend(p.inline_data.data)
                    if sc and sc.turn_complete:
                        return
            await asyncio.wait_for(recv(), 25)
        finally:
            try:
                await cm.__aexit__(None, None, None)
            except Exception:
                pass
        if not pcm:
            raise ValueError("Gemini sent no audio. Try again in a moment.")
        self._previews[voice] = bytes(pcm)
        return self._previews[voice]


# ---------------------------------------------------------------------------------------------------------------
# One voice (user, 2026-12-09: "fix Jarvis's voice, he mixes Gemini and the original one"): with Talks with = Gemini
# Live, Gemini's answers came in its voice but everything else Jarvis says (the quick path: "Opening Chrome.",
# "Yes?", reminders, timers, errors) still came from Kokoro. hub.speak now has those lines read aloud by the same
# Gemini voice through this Reader (its own session, "read this exactly"), kept open like LiveTalk's for IDLE_S;
# short lines are cached. Kokoro says a line only when Gemini can't (no network, quota, READ_S).
class Reader:
    def __init__(self, talk: LiveTalk):
        self.talk = talk
        self._cm = self._s = None
        self._voice = ""
        self._last = 0.0
        self._lock = asyncio.Lock()
        self._cache: dict[tuple[str, str], bytes] = {}

    async def close(self) -> None:
        cm, self._cm, self._s = self._cm, None, None
        if cm is not None:
            try:
                await cm.__aexit__(None, None, None)
            except Exception:
                pass

    async def read(self, text: str) -> bytes:
        """text in Gemini's voice (24 kHz 16-bit mono PCM). Raises when it can't (the hub then uses Kokoro)."""
        text = re.sub(r"\s+", " ", text or "").strip()
        if not text:
            raise ValueError("nothing to read")
        k = (self.talk.voice(), text)
        if k in self._cache:
            self._cache[k] = self._cache.pop(k)          # most recently used goes last
            return self._cache[k]
        async with self._lock:
            if k in self._cache:
                return self._cache[k]
            reused = self._s is not None and self._voice == k[0] and time.time() - self._last < IDLE_S
            try:
                pcm = await asyncio.wait_for(self._read(k[0], text), READ_S)
            except asyncio.CancelledError:
                await self.close()
                raise
            except Exception as e:
                await self.close()                       # a broken session is never reused
                if not (reused or isinstance(e, CutShort)):
                    raise
                # Google closed the idle one / it stopped mid-line: once more on a fresh session
                pcm = await asyncio.wait_for(self._read(k[0], text), READ_S)
            finally:
                self._last = time.time()
        if len(text) <= 120:
            self._cache[k] = pcm
            while len(self._cache) > READ_CACHE:
                self._cache.pop(next(iter(self._cache)))
        return pcm

    async def warm(self) -> None:
        """Open the session ahead ("Hey Jarvis" was heard): a cold one costs ~2 s before the first word."""
        try:
            async with self._lock:
                await asyncio.wait_for(self._open(self.talk.voice()), READ_S)
                self._last = time.time()
        except Exception as e:
            await self.close()
            log.info("Gemini reader not opened: %s", str(e)[:120])

    async def _open(self, voice: str) -> None:
        if self._s is None or self._voice != voice or time.time() - self._last >= IDLE_S:
            await self.close()
            self._cm, self._s = await self.talk._connect(voice, None)
            self._voice = voice

    async def _read(self, voice: str, text: str) -> bytes:
        await self._open(voice)
        s, pcm = self._s, bytearray()
        await s.send_realtime_input(text=text)
        async for msg in s.receive():                    # ends at turn_complete
            sc = msg.server_content
            if sc and sc.model_turn:
                for p in sc.model_turn.parts or []:
                    if p.inline_data and p.inline_data.data:
                        pcm.extend(p.inline_data.data)
        if not pcm:
            raise ConnectionError("Gemini sent no audio")
        if len(pcm) / (RATE_OUT * 2) < READ_MIN_S * len(text.split()):
            raise CutShort(f"{len(pcm) / (RATE_OUT * 2):.1f} s for {len(text.split())} words")
        return bytes(pcm)


class CutShort(ConnectionError):
    """Gemini read only part of the line."""


# ---------------------------------------------------------------------------------------------------------------
# A live call (2026-12-08, user: "when I say hey Jarvis live, he makes a live call so I can chat with him
# immediately without saying hey Jarvis"): "Hey Jarvis, live" (brain.quick -> live_call) opens ONE Gemini Live session
# and every mic packet goes straight to it (voice.py state "call"); Gemini's own voice detection decides when the
# user finished, answers in its voice, runs Jarvis's skills as tools. No Whisper, no wake word, until the user says
# bye / hang up (Gemini calls live_call off, or HANGUP_RE on what it heard), the phone's mic button / /admin, or
# CALL_IDLE_S of quiet. Half duplex: while his voice plays the mic isn't sent (a speaker would make him hear and
# interrupt himself); "Jarvis" over him stops him (voice._barge). Google drops a session every ~10 min: it's resumed
# with the last handle (session resumption), so the call goes on and remembers.
CALL_IDLE_S = 60              # nothing said by either side for this long: hang up
SHARE_IDLE_S = 600            # ..while the screen is shared (studying is quiet): this long
SHARE_EVERY_S = 1.0           # screen sharing: a frame at most this often (Gemini Live takes ~1 frame a second)
SHARE_KEEP_S = 10.0           # ..an unchanged screen is sent again this often, so Gemini knows it's still there
CALL_SEND_S = 0.1             # mic audio is sent in pieces of this length
CALL_DROPS = 3                # reconnect at most this many times in a row before giving up
HANGUP_RE = re.compile(r"^\W*(?:(?:ok(?:ay)?|alright|thanks|thank you)\W+)*(?:bye|good\s*bye|bye\s*bye)\b|"
                       r"\b(?:end|stop|finish|close)\s+(?:the\s+|this\s+|our\s+)?call\b|\bhang\s*up\b|"
                       r"\bstop\s+calling\b|مع السلامة|(?:اقفل|سكر|انهي|أنهي)\s*(?:ال)?مكالمة", re.I)
# a short sentence that is only "end" (user, 2026-12-08: "make it end the call when I say end"), after fillers
HANGUP_SHORT = re.compile(r"(?:end|end it|end now|end call|end the call|end this|stop calling|hang up|bye|goodbye|"
                          r"good bye|bye bye|that's all|that is all|انهي|أنهي|اقفل|سكر|باي|يلا باي|مع السلامة)")
FILLERS = re.compile(r"^(?:(?:hey|ok|okay|alright|thanks|thank you|please|now|jarvis|javis|jervis|gemini|يا|خلاص|طيب)\s+)+")
HANGUP_WAIT_S = 0.9           # "end" ends the call when nothing more was said for this long (so "end of..." doesn't)
PAUSE_S = 1.0                 # a gap this long between transcript pieces starts a new sentence


def hangup(text: str) -> bool:
    """The user wants the call over: "end", "Hey Jarvis, end", "bye", "hang up", "stop calling", "اقفل المكالمة"."""
    if HANGUP_RE.search(text or ""):
        return True
    t = re.sub(r"[^\w\s']", " ", (text or "").lower())
    t = re.sub(r"\s+", " ", t).strip()
    t = FILLERS.sub("", t + " ").strip()
    t = re.sub(r"\s+(?:please|now|jarvis|يا)$", "", t)
    return bool(HANGUP_SHORT.fullmatch(t))


CALL_STYLE = ("\n\nTHIS IS A LIVE VOICE CALL through Gemini Live: the user talks to you freely, with no wake word, "
              "and you answer out loud in your own voice in one to three short spoken sentences, no lists, no "
              "markdown, no emoji. Answer in the language the user spoke. Use your tools to act or look things up, "
              "exactly as described above; never claim you did something without the tool. When the user says "
              "goodbye or asks to end or hang up the call, say a very short goodbye and call live_call with "
              "on=false. Before a tool that takes a while (asking Claude or Codex, a web search) say a few words "
              "first, like 'One moment.' If what you hear is background noise, a video or people not talking to "
              "you, say nothing.\n"
              "INTERRUPTING: this call is half-duplex. While you speak, the microphone is not sent to you (the "
              "speaker would echo into it), so the user cannot talk over you; they stop you by saying \"Jarvis\". "
              "If they ask why they can't interrupt, or how to stop you, explain that.\n"
              "SEEING THE SCREEN: in this call you see the user's PC screen yourself, as video images. When they ask "
              "you to look at something once, call look_at_screen: its answer has the screenshot attached. When they want you to keep watching ('share my screen', 'watch my screen', 'help me "
              "study this'), call share_screen with on=true: you then see their screen about once a second until "
              "they say stop sharing (share_screen on=false) or the call ends. Never say you can't see the screen "
              "while it is shared; if the picture is unclear, ask them to zoom in or scroll.\n"
              "STUDYING: when the user studies, be a patient tutor. Explain what is on the screen simply, one step at "
              "a time, with a short example; check they understood with one quick question; for exercises and "
              "homework give a hint first and the full answer only when they ask for it; offer to quiz them, to "
              "summarize the page, or to start a study timer (timer tool). You can also open things for them "
              "(open_app, open_url, open_path, web_search, search_files) and act on the PC (press_keys, type_text, "
              "click_on_screen) when they ask.\n")


class LiveCall:
    def __init__(self, talk: LiveTalk, hub):
        """talk: the one-turn LiveTalk (its key, model, voice, brain). hub: server.UIHub (play_pcm, call_turn,
        call_ended, call_interrupted, _speech_gen)."""
        self.talk, self.hub = talk, hub
        self.active = False
        self._held: tuple[str, float] | None = None   # (user text, t0) of a turn that ended in a tool call, no reply yet
        self.started = 0.0
        self._cm = self._s = None
        self._q: asyncio.Queue | None = None
        self._tasks: list[asyncio.Task] = []
        self._resume: str | None = None
        self._hangup = False
        self._last = 0.0
        self._tools: set[asyncio.Task] = set()     # tool calls run beside the call, so "end" is heard meanwhile
        self._check: asyncio.Task | None = None    # the pending "was that 'end'?" check
        self._recent, self._heard_at = "", 0.0     # what the user said since their last pause
        self._seen: dict = {}                      # repeat_guard: tool calls since they last spoke
        self.sharing = False                       # the user shares their screen with Gemini (share)
        self._share: asyncio.Task | None = None

    # ------------------------------------------------------------ start / stop
    async def start(self) -> None:
        """Open the call's session (raises Failed), then stream. The hub switches the mic to it."""
        if self.active:
            return
        if not ready():
            raise Failed("Gemini Live needs its key first: Home → Setup → Gemini key.", False)
        await self.talk.close()                  # the one-turn session; the call has its own
        self._resume, self._hangup = None, False
        try:
            await self._open()
        except Exception as e:
            self.talk.last_error = str(e)[:200]
            raise Failed(f"couldn't open Gemini Live: {str(e)[:160]}", False) from None
        self._q = asyncio.Queue(maxsize=40)      # ~3 s: a stalled network drops the oldest audio, never grows
        self.active = True
        self.started = self._last = time.time()
        self._tasks = [asyncio.create_task(self._run()), asyncio.create_task(self._send_loop()),
                       asyncio.create_task(self._idle_loop())]
        log.info("Gemini Live call started (%s, voice %s)", model_name(self.talk.model_used), self.talk.voice())

    async def stop(self, why: str = "") -> None:
        if not self.active:
            return
        self.active = False
        if self._held is not None:                       # a turn still waiting for its reply: don't lose it
            (h_user, h_t0), self._held = self._held, None
            try:
                await self.hub.call_turn(h_user, "", time.time() - (h_t0 or time.time()))
            except Exception as e:
                log.info("Gemini Live call: held turn not saved: %s", e)
        await self._share_off(quiet=True)
        me = asyncio.current_task()
        for t in self._tasks:
            if t is not me and not t.done():
                t.cancel()
        for t in list(self._tools) + [self._check]:
            if t is not None and t is not me and not t.done():
                t.cancel()
        self._tasks, self._tools, self._check = [], set(), None
        await self._close()
        log.info("Gemini Live call ended after %d s (%s)", time.time() - self.started, why or "hung up")
        await self.hub.call_ended(why)

    async def _open(self) -> None:
        off = time.localtime().tm_gmtoff / 3600
        state = self.talk.brain.state_line()
        system = (self.talk.system() + CALL_STYLE + f"\nThe call started {time.strftime('%A %d %B %Y, %I:%M %p')} "
                  f"(UTC{off:+g})." + (f" The PC then: {state}." if state else ""))
        self._cm, self._s = await self.talk._connect(self.talk.voice(), system, call=True, resume=self._resume)

    async def _close(self) -> None:
        cm, self._cm, self._s = self._cm, None, None
        if cm is not None:
            try:
                await cm.__aexit__(None, None, None)
            except Exception:
                pass

    # ------------------------------------------------------------ mic -> Gemini
    def send(self, pcm: bytes) -> None:
        """One mic packet (16 kHz 16-bit mono), from voice.py. Never blocks the mic."""
        q = self._q
        if not self.active or q is None:
            return
        if q.full():
            try:
                q.get_nowait()
            except asyncio.QueueEmpty:
                pass
        q.put_nowait(pcm)

    async def _send_loop(self) -> None:
        from google.genai import types
        buf = bytearray()
        need = int(RATE_IN * 2 * CALL_SEND_S)
        try:
            while self.active:
                buf.extend(await self._q.get())
                if len(buf) < need:
                    continue
                piece = bytes(buf)
                buf.clear()
                s = self._s
                if s is None:                            # reconnecting: this bit of audio is lost
                    continue
                try:
                    await s.send_realtime_input(audio=types.Blob(data=piece, mime_type=f"audio/pcm;rate={RATE_IN}"))
                except Exception as e:                   # the receiver notices and reconnects
                    log.debug("call audio not sent: %s", e)
        except asyncio.CancelledError:
            pass

    async def _idle_loop(self) -> None:
        try:
            while self.active:
                await asyncio.sleep(2)
                limit = SHARE_IDLE_S if self.sharing else CALL_IDLE_S
                if time.time() - self._last > limit:
                    await self.stop(f"quiet for {limit} s")
                    return
        except asyncio.CancelledError:
            pass

    # ------------------------------------------------------------ "end": hang up at once, even mid-answer or mid-tool
    def _heard_piece(self, text: str) -> None:
        now = time.time()
        if now - self._heard_at > PAUSE_S:
            self._recent = ""
            self._seen = {}
        self._recent += text
        self._heard_at = now
        if self._check is not None and not self._check.done():
            self._check.cancel()
        if hangup(self._recent):
            self._check = asyncio.create_task(self._hang_up_if_done(self._recent))

    async def _hang_up_if_done(self, said: str) -> None:
        try:
            await asyncio.sleep(HANGUP_WAIT_S)
            if self.active and self._recent == said:
                log.info("Gemini Live call: hang-up words %r", said.strip()[:80])
                await self.hub.call_interrupted()        # his voice stops too
                await self.stop("you said end")
        except asyncio.CancelledError:
            pass

    async def _run_tools(self, s, calls) -> None:
        """One message's tool calls, beside the call (a screen look can take 40 s; the call keeps listening)."""
        from google.genai import types
        answers = []
        brain = self.talk.brain
        if self._recent.strip():
            # what the user said IN the call, not the "Live." that started it: named_by_user (open_app) checks this.
            # hub.log 2026-12-09: "افتح اليوتيوب" was refused 51 times as "the user didn't name it (said 'Live.')"
            brain._said = self._recent.strip()
        for fc in calls:
            args = dict(fc.args or {})
            picture = None
            if fc.name == "live_call" and not args.get("on", True):
                result = "The call ends after your goodbye."
            elif (stop := repeat_guard(self._seen, fc.name or "", args)):
                result = stop
            elif fc.name == "look_at_screen" and self.active and self._s is s:
                result, picture = await self._look(args)   # Gemini sees it itself: no Claude round trip (~40 s)
            else:
                try:
                    result = await brain.call_tool(fc.name or "", args)
                except asyncio.CancelledError:
                    raise
                except Exception as e:          # the AI hears what went wrong, like every brain
                    result = f"That failed: {e}"
            answers.append(types.FunctionResponse(
                id=fc.id, name=fc.name, response={"result": str(result)[:4000]},
                parts=[types.FunctionResponsePart(inline_data=types.FunctionResponseBlob(
                    mime_type="image/jpeg", data=picture))] if picture else None))
        self._last = time.time()
        if self.active and self._s is s:
            try:
                await s.send_tool_response(function_responses=answers)
            except Exception as e:
                log.info("Gemini Live call: tool answer not sent (%s)", e)

    # ------------------------------------------------------------ the screen, as Gemini's video input
    # 2026-12-10 (user: "she can see my screen and help me study"). Only because the user asked: look_at_screen = one
    # frame; share_screen = a frame about once a second (only when it changed, or every SHARE_KEEP_S) until they say
    # stop, or the call ends. The phone / /admin show the "looking at your screen" sign the whole time. Frames go to
    # Google with the call's audio and are never saved.
    async def _look(self, args: dict) -> tuple[str, bytes | None]:
        """look_at_screen in a call: (tool answer, the screenshot attached to it). Tried live 2026-12-10 on Gemini 3.1
        Flash Live: a picture inside the tool answer was read right every time; one sent as a video frame during the
        tool call was guessed ("Chapter 7" for "Chapter 4")."""
        from jarvis import screen
        region = str(args.get("region") or "")
        if region not in screen.REGIONS:
            region = screen.parse_region(str(args.get("question") or ""))
        indicator = getattr(self.hub, "screen_look", None)
        try:
            if indicator and not self.sharing:
                await indicator(True)
            jpg = await asyncio.to_thread(screen.grab_frame, region)
        except Exception as e:
            log.info("Gemini Live call: screenshot failed (%s)", e)
            return f"Screen look failed: {e}", None
        finally:
            if indicator and not self.sharing:
                await indicator(False)
        return (f"The screenshot of {screen.SPOKEN.get(region, 'the screen')} is attached. Answer the user's "
                "question from it.", jpg)

    async def share(self, on: bool) -> str:
        """share_screen: Gemini sees the screen about once a second (on) / no more (off)."""
        if not on:
            if not self.sharing:
                return "The screen isn't being shared."
            await self._share_off()
            return "Stopped sharing the screen."
        if not self.active:
            return "Screen sharing works in a live call: say 'Hey Jarvis, share my screen'."
        if self.sharing:
            return "The screen is already shared: Gemini sees it."
        self.sharing = True
        self._last = time.time()
        indicator = getattr(self.hub, "screen_look", None)
        if indicator:
            await indicator(True)
        self._share = asyncio.create_task(self._share_loop())
        log.info("Gemini Live call: screen shared")
        return "Sharing the screen now: you see it about once a second until the user says stop sharing."

    async def _share_off(self, quiet: bool = False) -> None:
        if not self.sharing:
            return
        self.sharing = False
        t, self._share = self._share, None
        if t is not None and t is not asyncio.current_task() and not t.done():
            t.cancel()
        indicator = getattr(self.hub, "screen_look", None)
        if indicator:
            try:
                await indicator(False)
            except Exception:
                pass
        log.info("Gemini Live call: screen sharing stopped")
        if not quiet and hasattr(self.hub, "event"):
            await self.hub.event("screen", "Stopped sharing the screen with Gemini")

    async def _share_loop(self) -> None:
        import hashlib
        from jarvis import screen
        from google.genai import types
        last, sent = b"", 0.0
        try:
            while self.active and self.sharing:
                t0 = time.time()
                s = self._s
                if s is not None:
                    try:
                        jpg = await asyncio.to_thread(screen.grab_frame, "full")
                        h = hashlib.blake2b(jpg, digest_size=16).digest()
                        if h != last or t0 - sent >= SHARE_KEEP_S:
                            await s.send_realtime_input(video=types.Blob(data=jpg, mime_type="image/jpeg"))
                            last, sent = h, t0
                    except asyncio.CancelledError:
                        raise
                    except Exception as e:           # reconnecting / a locked screen: try again next second
                        log.debug("screen frame not sent: %s", e)
                await asyncio.sleep(max(0.1, SHARE_EVERY_S - (time.time() - t0)))
        except asyncio.CancelledError:
            pass

    # ------------------------------------------------------------ Gemini -> speaker, tools, the chat
    async def _run(self) -> None:
        drops = 0
        try:
            while self.active:
                try:
                    if self._s is None:
                        await self._open()
                    await self._receive(self._s)          # returns on go_away or a goodbye
                    drops = 0
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    drops += 1
                    self.talk.last_error = str(e)[:200]
                    log.warning("Gemini Live call dropped (%d): %s: %s", drops, type(e).__name__, str(e)[:160])
                    if drops >= CALL_DROPS:
                        await self.stop("Gemini dropped the call")
                        return
                    await asyncio.sleep(1)
                await self._close()
                if self._hangup:
                    await self.stop("you said bye")
                    return
        except asyncio.CancelledError:
            pass

    async def _receive(self, s) -> None:
        heard, said, buf = [], [], bytearray()
        turn = {"gen": None, "played": False, "t0": 0.0, "tool": False}

        async def flush(final: bool = False) -> None:
            need = int(RATE_OUT * 2 * (FIRST_S if not turn["played"] else NEXT_S))
            if buf and (final or len(buf) >= need):
                piece = bytes(buf)
                buf.clear()
                turn["played"] = True
                if turn["gen"] is None:
                    turn["gen"] = self.hub._speech_gen
                await self.hub.play_pcm(piece, RATE_OUT, turn["gen"])

        while True:
            got = False
            async for msg in s.receive():
                got = True
                up = msg.session_resumption_update
                if up is not None and up.resumable and up.new_handle:
                    self._resume = up.new_handle
                if msg.go_away is not None:              # Google ends this session soon: resume in a new one
                    log.info("Gemini Live call: session renewed")
                    return
                if msg.tool_call and msg.tool_call.function_calls:
                    calls = list(msg.tool_call.function_calls)
                    self._last = time.time()
                    for fc in calls:
                        log.info("tool %s %s (Gemini call)", fc.name, dict(fc.args or {}))
                        if fc.name == "live_call" and not dict(fc.args or {}).get("on", True):
                            self._hangup = True             # after its goodbye (turn_complete)
                    t = asyncio.create_task(self._run_tools(s, calls))
                    self._tools.add(t)
                    turn["tool"] = True
                    t.add_done_callback(self._tools.discard)
                sc = msg.server_content
                if sc is None:
                    continue
                if sc.input_transcription and sc.input_transcription.text:
                    heard.append(sc.input_transcription.text)
                    self._heard_piece(sc.input_transcription.text)
                    self._last = time.time()
                    turn["t0"] = turn["t0"] or time.time()
                if sc.interrupted:                        # the user talked over him: stop his voice
                    buf.clear()
                    if turn["played"]:
                        await self.hub.call_interrupted()
                    turn["gen"], turn["played"] = None, False
                if sc.model_turn:
                    self._last = time.time()
                    for p in sc.model_turn.parts or []:
                        if p.inline_data and p.inline_data.data:
                            buf.extend(p.inline_data.data)
                    await flush()
                if sc.output_transcription and sc.output_transcription.text:
                    said.append(sc.output_transcription.text)
                if sc.turn_complete:
                    await flush(final=True)
                    user = re.sub(r"\s+", " ", "".join(heard)).strip()
                    reply = re.sub(r"\s+", " ", "".join(said)).strip()
                    t0 = turn["t0"]
                    if self._held is not None:           # an earlier turn ended in a tool call with no words
                        h_user, h_t0 = self._held
                        self._held = None
                        user, t0 = (h_user + " " + user).strip(), h_t0 or t0
                    if user and not reply and turn["tool"]:   # tool-call turn: the reply comes in the next one
                        self._held = (user, t0)
                    elif user or reply:
                        await self.hub.call_turn(user, reply, time.time() - (t0 or time.time()))
                    if user and (hangup(user) or hangup(self._recent)):
                        self._hangup = True
                    heard, said = [], []
                    turn.update(gen=None, played=False, t0=0.0, tool=False)
                    self._last = time.time()
                    if self._hangup:
                        return
            if not got:
                raise ConnectionError("Gemini closed the call")
