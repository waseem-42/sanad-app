"""Talks with: Gemini Live + live calls (UIHub, split out of server.py, review step 3.2): set_talk_with,
start_call / end_call, screen share in a call, call turns into the chat.
A mixin of server.UIHub. Server's state is reached as S.<name> at call time (never a copy), so tests that
patch `server.X` still apply; importing this module runs nothing (import server, not this module)."""
import logging
import time

from jarvis import gemini_live
from jarvis import journal
from background import spawn
import server as S

log = logging.getLogger("hub")


class CallMixin:
    async def set_talk_with(self, engine: str, gvoice: str = "", model: str = "") -> str:
        """Voice / AI models page: Jarvis talks through Gemini Live, or with Sanad's own brains + Kokoro."""
        g = S.settings.setdefault("gemini", dict(gemini_live.DEFAULTS))
        if gvoice:
            match = next((v for v in gemini_live.VOICE_NAMES if v.lower() == gvoice.strip().lower()), "")
            if not match:
                return "I don't know a Gemini voice called " + gvoice + ". Pick one in Jarvis → Settings → Voice."
            g["voice"] = match
        if model in gemini_live.MODEL_IDS:
            g["model"] = model
        if engine == "gemini":
            if not gemini_live.ready():
                S.save_settings(S.settings)
                return "Gemini Live needs its key first: Home → Setup → Gemini key, or put it in sanad/data/gemini.key."
            g["talk"] = True
        elif engine == "sanad":
            g["talk"] = False
        S.save_settings(S.settings)
        await S.live.close()                              # the next turn opens a session with the new choice
        await S.reader.close()
        await self.push_settings()
        await self.event("brain", "Talks with: " + ("Gemini Live (" + g["voice"] + ")" if g.get("talk") else "Sanad voice"))
        if engine == "gemini":
            return f"Okay, I'm talking through Gemini Live now, with the {g['voice']} voice."
        if engine == "sanad":
            return "Okay, back to my own voice and brains."
        return "Okay, Gemini's voice is " + g["voice"] + " now." if gvoice else "Okay."

    # ------------------------------------------------------------ live call with Gemini (gemini_live.LiveCall)
    async def start_call(self) -> str:
        """"Hey Jarvis, live": from now on everything said goes to Gemini Live, no wake word, until bye."""
        if S.call.active:
            return "We're already on a live call. Just talk."
        if not S.voice.enabled or S.voice.state in ("off", "loading") or S.settings.get("talk_mode") == "type":
            return "Turn on Jarvis listening first, then say: Hey Jarvis, live."
        if not gemini_live.ready():
            return "A live call needs a Gemini key first: Home → Setup → Gemini Live voice."
        if S.voice.state == "dictating":
            await self.dictation(False, quiet=True)
        try:
            await S.call.start()
        except gemini_live.Failed as e:
            log.warning("live call: %s", e)
            await self.event("voice", "Live call failed: " + str(e)[:160])
            return "I couldn't start the live call: " + str(e)[:160]
        S.voice.talking_until = max(S.voice.talking_until, time.time() + 0.6)   # the chime (+ his voice) isn't sent
        await S.voice.start_call()
        spawn(self.cue(S.CHIME_WAV))
        text = f"Live call with Gemini ({S.live.voice()} voice). Just talk; say bye to hang up."
        await self.send_all({"type": "toast", "text": text})
        await self.event("voice", "Live call with Gemini started")
        return text

    async def share_screen(self, on: bool) -> str:
        """share_screen skill: Gemini sees the PC screen in the live call (gemini_live.LiveCall.share). Off a call,
        "share my screen" starts the call first. Only ever because the user asked; ends with the call."""
        if on and not S.call.active:
            text = await self.start_call()
            if not S.call.active:
                return text
            said = await S.call.share(True)
            await self.send_all({"type": "toast", "text": "Live call with Gemini: sharing your screen. "
                                                          "Say 'stop sharing' or 'bye'."})
            await self.event("screen", "Sharing the screen with Gemini (live call)")
            return text if said.startswith("Sharing") else said
        said = await S.call.share(on)
        if on and said.startswith("Sharing"):
            await self.send_all({"type": "toast", "text": "Sharing your screen with Gemini. Say 'stop sharing'."})
            await self.event("screen", "Sharing the screen with Gemini (live call)")
        elif not on and said.startswith("Stopped"):
            await self.send_all({"type": "toast", "text": "Stopped sharing your screen."})
        return said

    async def end_call(self) -> str:
        if not S.call.active:
            return "There's no live call right now."
        await S.call.stop("hung up")
        return "Call ended."

    async def call_ended(self, why: str = "") -> None:
        """LiveCall stopped (bye, hang up, quiet, Gemini dropped it): the mic goes back to "Hey Jarvis"."""
        await S.voice.stop_call()
        text = "Live call ended" + (f" ({why})" if why and why != "hung up" else "") + "."
        await self.send_all({"type": "toast", "text": text})
        await self.event("voice", text)
        if why.startswith("Gemini dropped"):
            await self.say("Sorry, Gemini dropped the call.")
        elif why != "you said bye":            # bye: his goodbye is still playing; else a chime says it's over
            spawn(self.cue(S.CHIME_WAV))

    async def call_interrupted(self) -> None:
        await self.stop_speaking("you talked over Gemini")

    async def call_turn(self, user: str, reply: str, secs: float) -> None:
        """One exchange of a live call: shown on the phone and /admin, kept in the chats, memory and diary like a
        spoken turn (Gemini already said it out loud)."""
        if user:
            await self.send_all({"type": "heard", "text": user})
        log.info("reply [gemini call %.1fs] %r -> %r", secs, user[:120], reply[:200])
        if reply:
            self.last_reply = reply
            await self.send_all({"type": "reply", "text": reply, "route": "gemini", "secs": secs})
        if not (user and reply):
            return
        try:
            S.brain.remember(user[:1000], reply[:1500])
            journal.add(user, reply, "gemini")
            from routes import routes_chat
            routes_chat.chat().voice_turn(user, reply, "gemini", secs)
        except Exception:
            log.exception("could not keep the call turn")
