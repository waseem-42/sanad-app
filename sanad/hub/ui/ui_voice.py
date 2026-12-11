"""Voice in and out (UIHub, split out of server.py, review step 3.2): heard -> brain (_heard), dictation,
cues, say / speak, the speech queue (_queue_wav, play_pcm, _speech_worker), voice volume, stop speaking.
A mixin of server.UIHub. Server's state is reached as S.<name> at call time (never a copy), so tests that
patch `server.X` still apply; importing this module runs nothing (import server, not this module)."""
import asyncio
import base64
import io
import logging
import re
import time
import wave

from pc import actions
from jarvis import gemini_live
from phone import night as night_mod
from jarvis import tts
from background import spawn
from jarvis.brain import NOT_UNDERSTOOD, fix_heard
from jarvis.phrases import (ALLOW, ALWAYS, CANT_HEAR, DENY, DICTATE_AGAIN, DICTATE_CMD, DICTATE_ENTER, DICTATE_OFF,
                     DICTATE_OFF_AR, DICTATE_PARA, DICTATE_UNDO, NO, PC_AUDIO_OFF, PC_AUDIO_ON, REPEAT, SPEAK_PC,
                     SPEAK_PHONE, STOP_ADHAN, YES, dictation_request_lang, format_dictation, split_phone_suffix)
import server as S

log = logging.getLogger("hub")


class VoiceMixin:
    async def interim(self, text: str) -> None:
        """'One moment.' before a slow tool (web lookup, Claude): spoken and shown, never the final reply."""
        await self.send_all({"type": "reply", "text": text, "partial": True})
        await self.speak(text)

    # ------------------------------------------------------------ voice
    async def voice_state(self, state: str, extra: dict) -> None:
        await self.send_all({"type": "voice", "state": state, **extra})

    async def _answer(self, route: str, text: str, say: bool = True, short: bool = False) -> None:
        """An answer from one of _heard's own routes: a `reply [route]` line in hub.log like the brain's answers
        (before 2026-11-24 "Sound on the PC." / "Speak on the phone." / buttons had no answer in the log).
        short: say only "Done." for a plain success (routes_phone.done_only); the log keeps the whole answer."""
        log.info("reply [%s 0.0s] %r", route, (text or "")[:200])
        if say and text:
            await self.say(S.routes_phone.done_only(text) if short else text, route=route)

    async def heard(self, text: str, quiet: bool = False) -> None:
        """quiet: a typed request whose answer is shown but not spoken (POST /api/ask {"quiet": true})."""
        if quiet:
            self._quiet += 1
            try:
                return await self.heard(text)
            finally:
                self._quiet -= 1
        # the recording these words came from (voice.py): Gemini Live hears it itself, never a typed request
        rec = S.voice.last_pcm
        self._live_pcm = rec[1] if (rec and rec[0] == text and not self._quiet
                                    and S.settings.get("talk_mode") != "type") else None
        # a SPOKEN turn (voice.py; "" = it heard only noise): nonsense is dropped silently (brain._drop_noise)
        self._voice_turn = not self._quiet and (text == "" or bool(rec and rec[0] == text))
        fixed = fix_heard(S.apply_corrections(text))          # the user's corrections, then the built-in ones
        if fixed != text:
            log.info("corrected %r -> %r", text, fixed)
            text = fixed
        to_phone = False
        if not (SPEAK_PHONE.search(text) or SPEAK_PC.search(text) or PC_AUDIO_ON.search(text)):
            text, to_phone = split_phone_suffix(text)     # "..., phone" -> this answer plays on the phone
        self._reply_where = "phone" if to_phone else None
        try:
            await self._heard(text, to_phone)
        finally:
            self._reply_where = None

    async def _heard(self, text: str, to_phone: bool) -> None:
        await self.send_all({"type": "heard", "text": text + ("  📱" if to_phone else "")})
        if S.adhan_until > time.time() and STOP_ADHAN.search(text):
            await self.stop_adhan()
            await self._answer("adhan", "Stopped the adhan.", say=False)
            return
        wants_typing, first, lang = dictation_request_lang(text)
        if wants_typing:
            await self.dictation(True, first=first, replay=True, lang=lang)
            await self._answer("typing", "Typing mode on" + (f" ({lang})" if lang else ""), say=False)
            return
        if night_mod.Night.handle_phrase(text):
            await self.night_phrase(text)
            await self._answer("night", "Night mode phrase", say=False)
            return
        if PC_AUDIO_ON.search(text) or PC_AUDIO_OFF.search(text):
            await self._answer("pc sound", await self.phone_audio(
                bool(PC_AUDIO_ON.search(text)) and not PC_AUDIO_OFF.search(text)), short=True)
            return
        if SPEAK_PHONE.search(text) or SPEAK_PC.search(text):
            await self._answer("speaker", await self.set_speaker("phone" if SPEAK_PHONE.search(text) else "pc"),
                               short=True)
            return
        if self.power_until > time.time() and (NO.match(text) or STOP_ADHAN.search(text)
                                               or re.search(r"\b(cancel|abort|don't|wait)\b|لا|الغ", text, re.I)):
            await self._answer("power", await self.abort_power())
            return
        if S.approvals.snapshot():                  # a Claude Code permission prompt is on the phone
            verdict = ("always" if ALWAYS.match(text) else "allow" if ALLOW.match(text)
                       else "deny" if DENY.match(text) else None)
            if verdict:
                first = S.approvals.snapshot()[0]
                if verdict == "always" and not first.get("always"):
                    verdict = "allow"                 # nothing to remember for this kind (plans): just allow it
                    note = " I can't always allow this kind, so only this once."
                else:
                    note = ""
                a = S.approvals.decide_oldest(verdict)     # in the loop: it resolves an asyncio future
                if a:
                    said = {"always": f"Allowed. From now on I'll allow {a['always']} by myself.",
                            "allow": "Allowed.", "deny": "Denied."}[verdict]
                    await self._answer("approval", said + note + (" One more is waiting." if S.approvals.snapshot() else ""))
                    if verdict == "always":
                        await self.send_admins({"type": "approval_rules"})
                    return
        if self.pending:
            cid = next(iter(self.pending))
            if YES.match(text):
                await self.resolve_confirm(cid, True)
                await self._answer("confirm", "Yes", say=False)
                return
            if NO.match(text):
                await self.resolve_confirm(cid, False)
                await self._answer("confirm", "No", say=False)
                return
        b = S.button_for_phrase(text)
        if b:
            await self._answer("button", await S.routes_phone.run_button(b, "voice"), short=True)
            return
        if REPEAT.search(text) and len(text.split()) <= 12:
            last = self.last_reply
            if CANT_HEAR.search(text):
                await self.set_voice_volume("up")
            log.info("reply [repeat 0.0s] %r", last[:200])
            await self.say(last or "I haven't said anything yet.", route="repeat")
            return
        spoken: list[str] = []
        gen = self._speech_gen

        async def on_sentence(part: str) -> None:      # speak while the model is still writing
            if gen != self._speech_gen:                # "Jarvis" was said over it: stay quiet
                return
            spoken.append(part)
            await self.send_all({"type": "reply", "text": " ".join(spoken), "partial": True})
            await self.speak(part, gen)

        t0 = time.time()
        S.brain.unsure = S.voice.unsure                    # Whisper guessed these words: the LLM may say "didn't catch that"
        if S.brain.unsure:
            log.info("unsure transcript (Whisper fell back to sampling)")
        S.brain.live_audio, self._live_pcm = self._live_pcm, None   # Talks with Gemini Live: it hears this
        by_voice = S.brain.voice_turn = self._voice_turn
        self._voice_turn = False
        reply = await S.brain.handle(text, on_sentence)
        # heard -> answer pairs in hub.log (before 2026-11-18 only the admin page's memory had the answers)
        log.info("reply [%s %.1fs] %r", S.brain.route, time.time() - t0, reply[:200])
        if by_voice and text and S.brain.route not in ("", "ignored") and reply != NOT_UNDERSTOOD:
            try:                       # the chat list on the PC and the phone shows it (pocket_chat "Hey Jarvis" chats)
                from routes import routes_chat
                routes_chat.chat().voice_turn(text, reply, S.brain.route, time.time() - t0)
            except Exception:
                log.exception("could not keep the voice turn in the chats")
        details = {"route": S.brain.route or "?", "secs": time.time() - t0}
        if S.brain.screen_reader:
            details["looked_at_screen"] = True
            if S.brain.route == "quick":
                details["source"] = S.brain.screen_reader
        if S.brain.silent:                 # typed text / pressed keys: no voice, no big overlay
            await self.send_all({"type": "toast", "text": reply, **details})
            return
        if S.brain.streamed:
            self.last_reply = reply
            await self.send_all({"type": "reply", "text": reply, **details})     # final text (history, phone)
        else:
            await self.say(S.routes_phone.done_only(reply), gen, **details)

    # ------------------------------------------------------------ dictation (type what I say)
    async def dictation(self, on: bool, first: str = "", replay: bool = False, discard: bool = False,
                        quiet: bool = False, lang: str | None = None) -> str:
        """Typing mode: everything said is typed at the cursor until "stop" (or the silence timeout).
        first: text that came with the command ("type hello" -> "hello"). replay: keep what was said
        while the command itself was being processed. discard: on stop, drop phrases not typed yet."""
        if on:      # "type in Arabic" -> Arabic until "stop"; plain "type" -> the default (English)
            S.voice.dict_lang = lang or S.settings.get("dictation_language", "en")
        S.voice.dict_timeout_min = float(S.settings.get("dictation_timeout_minutes", 10) or 0)
        if on:
            was = S.voice.state == "dictating"
            if not was:
                self._typed_last = ""
                await S.voice.start_dictation(replay=replay)
                spawn(self.cue(S.CHIME_WAV))
            if first:
                await self.type_phrase(first)
            in_ar = " in Arabic" if S.voice.dict_lang == "ar" else ""
            text = f"Typing what you say{in_ar}. Say “stop” when you're done." if not was else f"Still typing{in_ar}."
        else:
            was = S.voice.state == "dictating"
            await S.voice.stop_dictation(discard=discard)
            text = "Stopped typing." if was else "Typing was off."
        await self.send_all({"type": "toast", "text": text})
        await self.event("voice", text)
        if not on and was and not quiet:
            await self.speak("Stopped typing.")
        return text

    async def dictation_timed_out(self) -> None:
        mins = S.settings.get("dictation_timeout_minutes", 10)
        text = f"Typing stopped: nothing was said for {mins:g} minutes."
        await self.send_all({"type": "toast", "text": text})
        await self.event("voice", text)

    async def type_phrase(self, text: str) -> None:
        text = format_dictation(text)
        if not text:
            return
        out = text + " "
        await asyncio.to_thread(actions.type_text, out)
        self._typed_last = out
        await self.event("dictation", text)

    async def dictated(self, text: str) -> None:
        """One dictated phrase: a command ("stop", "new line", "scratch that", "Jarvis, ..."), or text typed
        where the cursor is."""
        await self.send_all({"type": "heard", "text": text, "dictation": True})
        if DICTATE_OFF.match(text) or (S.voice.dict_lang == "ar" and DICTATE_OFF_AR.match(text)):
            await self.dictation(False, discard=True)
            return
        if DICTATE_ENTER.match(text):
            await asyncio.to_thread(actions.hotkey, "enter")
            self._typed_last = ""
            await self.event("dictation", "↵ Enter")
            return
        if DICTATE_PARA.match(text):
            await asyncio.to_thread(actions.hotkey, "enter")
            await asyncio.to_thread(actions.hotkey, "enter")
            self._typed_last = ""
            await self.event("dictation", "↵↵ New paragraph")
            return
        if DICTATE_UNDO.match(text):
            n = len(getattr(self, "_typed_last", "") or "")
            if n:
                await asyncio.to_thread(actions.press_times, "backspace", n)
                await self.event("dictation", f"⌫ removed “{self._typed_last.strip()}”")
                self._typed_last = ""
            return
        if DICTATE_AGAIN.match(text):                  # "Hey Jarvis" / "type" while typing: not text
            log.info("dictation: not typed %r (typing is already on)", text)
            await self.send_all({"type": "toast", "text": "Still typing. Say “stop” when you're done."})
            return
        m = DICTATE_CMD.match(text)
        if m:                                          # "Jarvis, open Chrome": a command, typing ends
            cmd = m.group("cmd").strip()
            await self.dictation(False, discard=True, quiet=True)
            await self.heard(cmd)
            return
        await self.type_phrase(text)

    async def cue(self, wav: bytes) -> None:
        """A short sound where Jarvis speaks (no TTS): wake chime, typing started."""
        try:
            if S.settings.get("speaker", "pc") == "phone":
                wav = S.scale_wav(wav, S.voice_volume("phone") / 250)
                await self.send_all({"type": "audio", "data": base64.b64encode(wav).decode()})
            else:
                await asyncio.to_thread(S.play_chime_pc, wav)
        except Exception:
            log.exception("cue sound failed")

    async def say(self, text: str, gen: int | None = None, *, route: str = "", secs: float = 0.0,
                  source: str = "", looked_at_screen: bool = False) -> None:
        if gen is not None and gen != self._speech_gen:     # the user said "Jarvis" over this answer
            return
        if not text.startswith(("Sorry, I didn't catch", "I haven't said")):
            self.last_reply = text                          # "repeat that" says it again
        msg = {"type": "reply", "text": text}
        if route:
            msg.update(route=route, secs=secs)
        if source:
            msg["source"] = source
        if looked_at_screen:
            msg["looked_at_screen"] = True
        await self.send_all(msg)
        gen = self._speech_gen if gen is None else gen
        for part in tts.split_for_speech(text):             # the first clause plays while the rest is made
            if gen != self._speech_gen:                     # "Jarvis" said over it: the rest isn't said
                return
            await self.speak(part, gen)

    async def set_voice_volume(self, change: str = "", percent: int | None = None) -> str:
        """Jarvis's OWN loudness (not the PC volume): "speak louder", "lower your voice", "your volume to 300"."""
        where = S.settings.get("speaker", "pc")
        key = "voice_volume_phone" if where == "phone" else "voice_volume"
        cur = int(S.settings.get(key) or S.settings.get("voice_volume") or 250)
        new = int(percent) if percent else cur + (50 if change == "up" else -50 if change == "down" else 0)
        new = max(25, min(400, int(round(new / 25) * 25)))
        S.settings[key] = new
        S.save_settings(S.settings)
        await self.event("voice", f"Jarvis loudness on the {where}: {new}%")
        if new == cur:
            return "That's already my loudest." if new >= 400 else "That's already my quietest." if new <= 25 else "Okay."
        return f"Okay, I'm {'louder' if new > cur else 'quieter'} now."

    async def stop_speaking(self, why: str = "you said Jarvis") -> None:
        """Barge-in: "(Hey) Jarvis" while he talks. Silence at once on the PC and the phone; the rest of the
        answer being written is dropped too (speak/say compare the generation)."""
        self._speech_gen += 1
        self._speech_until = 0.0
        S.voice.talking_until = 0.0
        self.barged_at = time.time()     # brain: a short "stop" said right after this is about his voice
        if self._speech is not None:
            while not self._speech.empty():
                self._speech.get_nowait()
        await self.send_all({"type": "audio_stop"})
        try:
            S.pc_stop("speech", "chime")
        except Exception:
            log.exception("stopping PC speech failed")
        await self.event("voice", f"Stopped talking ({why})")

    async def wake_cue(self) -> None:
        """Short soft chime the moment "Hey Jarvis" is heard, so the user knows we're listening."""
        if S.live.on() and not S.call.active:          # his reply may be a quick line in the Gemini voice: open it now
            spawn(S.reader.warm())
        if not S.settings.get("wake_sound", True):
            return
        await self.cue(S.CHIME_WAV)

    async def answer_nothing(self) -> float:
        """Only "Hey Jarvis" was said: answer "Yes?" and return how long it takes, so voice listens right after."""
        await self.send_all({"type": "reply", "text": "Yes?"})
        return await self.speak("Yes?")

    async def speak(self, text: str, gen: int | None = None, kokoro: str | None = None) -> float:
        """Synthesize now, play after whatever is already queued (sentences stay in order).
        Returns seconds until this clip has finished playing (0 if nothing is played).
        gen: the speech generation the answer started in; "Jarvis" since then (stop_speaking) = don't say it.
        kokoro: a Kokoro voice just this once (AI models → Voice → Hear him). Not `voice`: that's the listener."""
        if S.voice.state == "dictating" or self._quiet or S.settings.get("talk_mode") == "type":
            return 0.0                              # typing what the mic hears / a quiet typed request / Type mode
        gen = self._speech_gen if gen is None else gen
        if gen != self._speech_gen:
            return 0.0
        where = self._reply_where or S.settings.get("speaker", "pc")
        if kokoro is None and (S.live.on() or S.call.active):  # Talks with Gemini: ONE voice, his too (gemini_live.Reader)
            try:
                pcm = await S.reader.read(text)
                if gen != self._speech_gen:
                    return 0.0
                loud = await asyncio.to_thread(gemini_live.louder, pcm, S.voice_volume(where) / 100)
                return await self._queue_wav(gemini_live.wav(loud), where, gen, barge="jarvis" not in text.lower())
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.info("Gemini voice couldn't say %r (%s): Kokoro says it", text[:60], str(e)[:120])
        try:
            wav = await asyncio.to_thread(tts.speak, text, S.voice_volume(where) / 100, kokoro)
            if gen != self._speech_gen:            # interrupted while Piper was synthesizing
                return 0.0
            return await self._queue_wav(wav, where, gen, barge="jarvis" not in text.lower())
        except Exception:
            log.exception("tts failed")
            return 0.0

    async def _queue_wav(self, wav: bytes, where: str, gen: int, barge: bool = True, stream: bool = False) -> float:
        """Play after whatever is already queued (Kokoro sentences and Gemini Live pieces share this queue).
        stream: a piece of Gemini Live's voice: on the PC it goes into the one open voice stream (gapless)."""
        with wave.open(io.BytesIO(wav)) as w:
            seconds = w.getnframes() / w.getframerate()
        now = time.time()
        self._speech_until = max(now, self._speech_until) + seconds
        S.voice.hold(self._speech_until - now + 1.0)       # don't wake on our own voice
        if barge:                                        # ..but "Jarvis" now stops it (barge-in), unless
            S.voice.talking_until = self._speech_until     # he says his own name (the phone mic hears him)
        if self._speech is None:
            self._speech = asyncio.Queue()
            spawn(self._speech_worker())
        await self._speech.put((wav, where, gen, stream))
        # The panel animates for queued speech on either output. audio_stop clears it on interruption.
        await self.send_all({"type": "talking", "ms": int((self._speech_until - now) * 1000)})
        return max(0.0, self._speech_until - time.time())

    async def play_pcm(self, pcm: bytes, rate: int, gen: int | None = None) -> float:
        """A piece of Gemini Live's voice (16-bit mono PCM), at Jarvis's loudness, where he speaks."""
        if S.voice.state == "dictating" or self._quiet or S.settings.get("talk_mode") == "type":
            return 0.0
        gen = self._speech_gen if gen is None else gen
        if gen != self._speech_gen:                  # "Jarvis" was said over it
            return 0.0
        where = self._reply_where or S.settings.get("speaker", "pc")
        loud = await asyncio.to_thread(gemini_live.louder, pcm, S.voice_volume(where) / 100)
        return await self._queue_wav(gemini_live.wav(loud, rate), where, gen, stream=True)

    async def _speech_worker(self) -> None:
        while True:
            wav, where, gen, stream = await self._speech.get()
            if gen != self._speech_gen:                 # interrupted: drop what was still queued
                continue
            try:
                if where == "phone":                    # the phone schedules pieces back to back (Web Audio)
                    if not stream:
                        log.info("spoke on phone (%d KB)", len(wav) // 1024)
                    await self.send_all({"type": "audio", "data": base64.b64encode(wav).decode()})  # phone queues it
                elif stream:                            # Gemini Live: into the open stream, no gap, no wait
                    await asyncio.to_thread(S.stream_on_pc, wav)
                else:
                    await asyncio.to_thread(S.pc_stream_drain)       # streamed voice before it plays first
                    await asyncio.to_thread(S.play_on_pc, wav)
            except Exception:
                log.exception("playback failed")
