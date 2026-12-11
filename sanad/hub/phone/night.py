"""Night mode: the phone panel rests while the user sleeps (2026-11-18).

Two styles:
  off = phone screen off (no light, no AMOLED wear; the phone mic pauses, so "Hey Jarvis" sleeps too)
  dim = black screen with a small, very dim drifting clock at minimum brightness ("Hey Jarvis" keeps working)
Turned on by a schedule (start time -> end time, the end can be "fajr" or "sunrise"), by voice
("good night" / "good morning"), or from /admin. A manual "good night" lasts until the next end time.
This module only decides WHEN; the hub (ui_power.py) does the screen work through the callbacks.
"""
import logging
import re
from datetime import datetime, timedelta

from jarvis import prayer

log = logging.getLogger("night")

GOOD_NIGHT = re.compile(
    r"^\W*(?:(?:hey |ok |okay )?jarvis\W+)?(?:good\s?night|night mode(?: on)?|(?:turn on|start|enable|activate) "
    r"(?:the )?night mode|(?:i'?m|i am) going to (?:sleep|bed)|going to (?:sleep|bed)|time (?:to|for) (?:sleep|bed)|"
    r"sleep mode|تصبح على خير|تصبحون على خير|بنام|رايح انام|بروح انام|بروح أنام|ابي انام|أبي أنام|"
    r"ابغى انام|أبغى أنام|وضع الليل|وضع النوم)(?:\W+jarvis)?\W*$", re.I)
GOOD_MORNING = re.compile(
    r"^\W*(?:(?:hey |ok |okay )?jarvis\W+)?(?:good\s?morning|morning|night mode off|(?:turn off|stop|end|disable|exit) "
    r"(?:the )?night mode|(?:i'?m|i am) (?:awake|up)|صباح الخير|صباح النور|صحيت|صحيت من النوم|"
    r"صبحك الله بالخير)(?:\W+jarvis)?\W*$", re.I)


def _hhmm(spec: str) -> tuple[int, int] | None:
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", spec or "")
    if not m or int(m[1]) > 23 or int(m[2]) > 59:
        return None
    return int(m[1]), int(m[2])


def at_on(day, spec: str) -> datetime | None:
    """The moment `spec` ("HH:MM", "fajr", "sunrise") happens on `day`."""
    s = (spec or "").strip().lower()
    if s in ("fajr", "sunrise"):
        for name, t in prayer.times(day):
            if name.lower() == s:
                return t
        return None
    hm = _hhmm(s)
    return datetime(day.year, day.month, day.day, *hm) if hm else None


def next_at(spec: str, after: datetime) -> datetime | None:
    for d in range(0, 3):
        t = at_on((after + timedelta(days=d)).date(), spec)
        if t and t > after:
            return t
    return None


def window(cfg: dict, now: datetime) -> tuple[datetime, datetime] | None:
    """The scheduled night that contains `now` (start, end), else None."""
    for back in (0, 1):
        start = at_on((now - timedelta(days=back)).date(), cfg.get("start", "00:30"))
        if not start or start > now:
            continue
        end = next_at(cfg.get("end", "07:00"), start)
        if end and now < end:
            return start, end
    return None


class Night:
    def __init__(self, get_cfg, on_enter, on_leave):
        """get_cfg() -> settings["night"]; on_enter(style) / on_leave() are async (screen work)."""
        self.get_cfg = get_cfg
        self.on_enter, self.on_leave = on_enter, on_leave
        self.active = False
        self.style = "off"
        self.until: datetime | None = None    # when this night ends by itself
        self.since: datetime | None = None
        self._was_in_window: bool | None = None

    # ------------------------------------------------------------ voice
    @staticmethod
    def handle_phrase(text: str) -> bool:
        return bool(GOOD_NIGHT.match(text) or GOOD_MORNING.match(text))

    # ------------------------------------------------------------ state
    def end_time(self, now: datetime | None = None) -> datetime | None:
        now = now or datetime.now()
        return next_at(self.get_cfg().get("end", "07:00"), now)

    async def enter(self, reason: str, until: datetime | None = None) -> None:
        cfg = self.get_cfg()
        self.style = cfg.get("style", "off")
        self.until = until or self.end_time()
        self.since = datetime.now()
        was = self.active
        self.active = True
        log.info("night mode on (%s, %s) until %s", reason, self.style, self.until and self.until.strftime("%H:%M"))
        await self.on_enter(self.style, was)

    async def leave(self, reason: str) -> None:
        if not self.active:
            return
        self.active, self.until, self.since = False, None, None
        log.info("night mode off (%s)", reason)
        await self.on_leave()

    async def tick(self) -> None:
        """Every ~30 s: follow the schedule (only at its edges, so a manual change sticks) and the end time."""
        cfg = self.get_cfg()
        now = datetime.now()
        w = window(cfg, now) if cfg.get("enabled") else None
        inside = w is not None
        if self._was_in_window is None or inside != self._was_in_window:
            first = self._was_in_window is None
            self._was_in_window = inside
            if inside and not self.active:
                await self.enter("schedule" + (" (hub started at night)" if first else ""), until=w[1])
            elif not inside and self.active and not first and self.until is None:
                await self.leave("schedule")
        if self.active and self.until and now >= self.until:
            await self.leave("end time")

    def status(self) -> dict:
        cfg = self.get_cfg()
        now = datetime.now()
        nxt = None
        if cfg.get("enabled") and not self.active:
            s = next_at(cfg.get("start", "00:30"), now)
            nxt = s.strftime("%H:%M") if s else None
        return {"active": self.active, "style": self.style if self.active else cfg.get("style", "off"),
                "until": self.until.strftime("%H:%M") if self.until else None,
                "since": self.since.strftime("%H:%M") if self.since else None, "next_start": nxt}
