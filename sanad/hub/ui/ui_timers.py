"""Timed alerts (UIHub, split out of server.py, review step 3.2): timers, reminders at a clock time
(reminders.py; loops.reminders_loop calls reminder_due), the prayer alert + adhan.
A mixin of server.UIHub. Server's state is reached as S.<name> at call time (never a copy), so tests that
patch `server.X` still apply; importing this module runs nothing (import server, not this module)."""
import asyncio
import logging
import time
from datetime import datetime
from urllib.parse import quote

from jarvis import prayer
from jarvis import reminders
from background import spawn
import server as S

log = logging.getLogger("hub")


class TimersMixin:
    async def prayer_alert(self, name: str, at: datetime, test: bool = False) -> None:
        """Prayer time: full-screen card on the phone + the adhan (PC or phone)."""
        p = S.settings["prayer"]
        where = p.get("adhan", "pc")
        path = S.adhan_path() if where in ("pc", "phone") else None
        seconds = 0.0
        try:
            if path and where == "pc":
                seconds = await asyncio.to_thread(S.play_adhan_pc, path, float(p.get("volume", 100)))
            elif path:
                seconds = len(await asyncio.to_thread(S.decode_audio, path)) / S.ADHAN_RATE
        except Exception:
            log.exception("adhan playback failed")
        if seconds:
            S.adhan_until = time.time() + seconds
            S.voice.hold(seconds + 2)                 # the adhan must not trigger "Hey Jarvis"
        audio = f"/adhan/{quote(path.name)}" if path and where == "phone" else ""
        await self.send_all({"type": "prayer", "name": prayer.spoken(name), "ar": prayer.ARABIC.get(name, ""),
                             "time": prayer.clock(at), "audio": audio, "seconds": round(seconds)})
        await self.event("prayer", f"{prayer.spoken(name)} {prayer.clock(at)}{' (test)' if test else ''}"
                                   + (f": adhan on {where}" if seconds else ""))
        log.info("prayer alert %s %s (adhan %s, %.0fs)", name, prayer.clock(at), where, seconds)
        await self.push_settings()                  # next prayer in the phone header

    async def stop_adhan(self) -> None:
        S.pc_stop("adhan")
        S.adhan_until = 0.0
        S.voice.hold(0)
        S.voice._cooldown_until = time.time() + 0.5
        await self.send_all({"type": "prayer_done"})

    # ------------------------------------------------------------ timers ("set a timer for 10 minutes")
    def timers_list(self) -> list:
        return [[t["label"], int(t["at"] * 1000)] for t in sorted(self.timers, key=lambda t: t["at"])]

    async def add_timer(self, seconds: float, label: str = "") -> str:
        seconds = max(5, min(float(seconds), 24 * 3600))
        t = {"id": next(self._ids), "at": time.time() + seconds, "label": label.strip()[:40], "secs": seconds}
        self.timers.append(t)
        spawn(self._timer_wait(t))
        await self.push_settings()
        await self.event("timer", f"Timer {S.fmt_duration(seconds)}" + (f": {t['label']}" if t["label"] else ""))
        return f"Timer set for {S.fmt_duration(seconds)}" + (f" for {t['label']}." if t["label"] else ".")

    async def cancel_timers(self) -> str:
        n = len(self.timers)
        self.timers.clear()
        await self.push_settings()
        return "Timer cancelled." if n == 1 else f"{n} timers cancelled." if n else "There's no timer running."

    def timer_left(self) -> str:
        if not self.timers:
            return "There's no timer running."
        t = min(self.timers, key=lambda x: x["at"])
        return f"{S.fmt_duration(t['at'] - time.time())} left" + (f" on {t['label']}." if t["label"] else ".")

    async def _timer_wait(self, t: dict) -> None:
        await asyncio.sleep(max(0, t["at"] - time.time()))
        if t not in self.timers:                       # cancelled
            return
        self.timers.remove(t)
        await self.push_settings()
        text = f"Time's up: {t['label']}." if t["label"] else f"Time's up. Your {S.fmt_duration(t['secs'])} timer is done."
        await self.event("timer", text)
        await self.cue(S.CHIME_WAV)
        await asyncio.sleep(0.4)
        await self.say(text)

    # ------------------------------------------------------------ reminders at a clock time (hub/jarvis/reminders.py)
    async def reminders_changed(self) -> None:
        await self.push_settings()

    async def reminder_due(self, r: dict, now: float) -> None:
        if now - r["at"] > reminders.MISSED_KEEP_H * 3600:
            log.info("reminder dropped, %.1f h late: %r", (now - r["at"]) / 3600, r.get("label"))
            return
        text = reminders.due_text(r, now)
        log.info("reminder due (%.0f s late): %s", now - r["at"], text)
        await self.event("timer", text)
        await self.cue(S.CHIME_WAV)
        await asyncio.sleep(0.4)
        await self.say(text)
