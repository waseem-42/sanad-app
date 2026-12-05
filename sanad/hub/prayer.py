"""Prayer times, offline: Umm al-Qura method (Fajr 18.5°, Isha 90 min after Maghrib, 120 in Ramadan),
Asr standard (shadow = 1×). Sun position math from PrayTimes.org. Location comes from settings ("prayer")."""
import math
from datetime import date, datetime, timedelta

from hijridate import Gregorian

# set by server.py from settings["prayer"]
LAT, LON, TZ = 24.7136, 46.6753, 3.0          # Riyadh, UTC+3

NAMES = ["Fajr", "Sunrise", "Dhuhr", "Asr", "Maghrib", "Isha"]
PRAYERS = ["Fajr", "Dhuhr", "Asr", "Maghrib", "Isha"]          # the ones with an adhan
ARABIC = {"Fajr": "الفجر", "Sunrise": "الشروق", "Dhuhr": "الظهر", "Jumuah": "الجمعة", "Asr": "العصر",
          "Maghrib": "المغرب", "Isha": "العشاء"}

_d2r, _r2d = math.pi / 180, 180 / math.pi
_sin = lambda d: math.sin(d * _d2r)
_cos = lambda d: math.cos(d * _d2r)
_tan = lambda d: math.tan(d * _d2r)
_asin = lambda x: math.asin(x) * _r2d
_acos = lambda x: math.acos(max(-1.0, min(1.0, x))) * _r2d
_atan2 = lambda y, x: math.atan2(y, x) * _r2d
_fix = lambda a, b: a - b * math.floor(a / b)


def _julian(y: int, m: int, d: int) -> float:
    if m <= 2:
        y -= 1
        m += 12
    a = y // 100
    return math.floor(365.25 * (y + 4716)) + math.floor(30.6001 * (m + 1)) + d + (2 - a + a // 4) - 1524.5


def _sun(jd: float) -> tuple[float, float]:
    """(declination, equation of time in hours)"""
    d = jd - 2451545.0
    g = _fix(357.529 + 0.98560028 * d, 360)
    q = _fix(280.459 + 0.98564736 * d, 360)
    lam = _fix(q + 1.915 * _sin(g) + 0.020 * _sin(2 * g), 360)
    e = 23.439 - 0.00000036 * d
    ra = _fix(_atan2(_cos(e) * _sin(lam), _cos(lam)) / 15, 24)
    return _asin(_sin(e) * _sin(lam)), q / 15 - ra


def _raw_times(day: date) -> dict[str, float]:
    """Local clock hours (float) for each name in NAMES."""
    jd = _julian(day.year, day.month, day.day) - LON / (15 * 24)

    def noon(t):
        return _fix(12 - _sun(jd + t)[1], 24)

    def angle_time(angle, t, before_noon):
        decl = _sun(jd + t)[0]
        x = _acos((-_sin(angle) - _sin(decl) * _sin(LAT)) / (_cos(decl) * _cos(LAT))) / 15
        return noon(t) + (-x if before_noon else x)

    def asr_time(t):
        decl = _sun(jd + t)[0]
        a = -math.atan(1 / (1 + _tan(abs(LAT - decl)))) * _r2d
        return angle_time(a, t, False)

    t = {"Fajr": 5, "Sunrise": 6, "Dhuhr": 12, "Asr": 13, "Maghrib": 18}
    for _ in range(2):                      # refine: second pass uses the first estimates
        f = {k: v / 24 for k, v in t.items()}
        t = {"Fajr": angle_time(18.5, f["Fajr"], True), "Sunrise": angle_time(0.833, f["Sunrise"], True),
             "Dhuhr": noon(f["Dhuhr"]), "Asr": asr_time(f["Asr"]), "Maghrib": angle_time(0.833, f["Maghrib"], False)}
    shift = TZ - LON / 15
    out = {k: v + shift for k, v in t.items()}
    out["Isha"] = out["Maghrib"] + (120 if is_ramadan(day) else 90) / 60
    return out


def is_ramadan(day: date) -> bool:
    try:
        return Gregorian(day.year, day.month, day.day).to_hijri().month == 9
    except Exception:
        return False


def hijri(day: date) -> str:
    try:
        h = Gregorian(day.year, day.month, day.day).to_hijri()
        return f"{h.day} {h.month_name('ar')} {h.year}"
    except Exception:
        return ""


def times(day: date) -> list[tuple[str, datetime]]:
    """[(name, local datetime)] in order, rounded to the minute (like printed timetables)."""
    base = datetime(day.year, day.month, day.day)
    out = []
    for name, h in _raw_times(day).items():
        dt = base + timedelta(minutes=round(h * 60))
        out.append(("Jumuah" if name == "Dhuhr" and day.weekday() == 4 else name, dt))
    order = {n: i for i, n in enumerate(NAMES)}
    return sorted(out, key=lambda x: order.get("Dhuhr" if x[0] == "Jumuah" else x[0], 0))


def upcoming(now: datetime | None = None, n: int = 6, include_sunrise: bool = False) -> list[tuple[str, datetime]]:
    now = now or datetime.now()
    out = []
    for k in range(3):
        for name, dt in times((now + timedelta(days=k)).date()):
            if dt > now and (include_sunrise or name != "Sunrise"):
                out.append((name, dt))
    return out[:n]


def clock(dt: datetime) -> str:
    return dt.strftime("%I:%M %p").lstrip("0")


def until(dt: datetime, now: datetime | None = None) -> str:
    mins = max(0, math.ceil(((dt - (now or datetime.now())).total_seconds()) / 60))
    h, m = divmod(mins, 60)
    if h and m:
        return f"{h} hour{'s' * (h > 1)} {m} minute{'s' * (m > 1)}"
    if h:
        return f"{h} hour{'s' * (h > 1)}"
    return f"{m} minute{'s' * (m != 1)}"


def spoken(name: str) -> str:
    return "Jumu'ah" if name == "Jumuah" else name


def admin_schedule(now: datetime) -> dict:
    day = now.date()
    next_name, next_at = upcoming(now, 1)[0]
    today = times(day)
    yesterday = times(day - timedelta(days=1))
    previous_at = max(at for name, at in yesterday + today if name != "Sunrise" and at <= now)

    def row(name, at):
        return {"name": spoken(name), "ar": ARABIC.get(name, ""), "time": clock(at),
                "at": int(at.timestamp() * 1000)}

    return {"date": day.isoformat(), "hijri": hijri(day), "ramadan": is_ramadan(day),
            "today": [dict(row(name, at), passed=at <= now, next=(name, at) == (next_name, next_at))
                      for name, at in today],
            "next": next_text(now),
            "next_prayer": dict(row(next_name, next_at), tomorrow=next_at.date() > day,
                                previous_at=int(previous_at.timestamp() * 1000))}


def next_text(now: datetime | None = None) -> str:
    now = now or datetime.now()
    name, dt = upcoming(now, 1)[0]
    return f"{spoken(name)} is in {until(dt, now)}."          # just the time left (user preference)


def one_text(which: str, now: datetime | None = None) -> str:
    """'when is maghrib' -> today's (or tomorrow's, if it passed) time of that prayer."""
    now = now or datetime.now()
    want = "Dhuhr" if which in ("Dhuhr", "Jumuah") else which
    for name, dt in upcoming(now, 12, include_sunrise=True):
        if name == want or (want == "Dhuhr" and name == "Jumuah"):
            return f"{spoken(name)} is in {until(dt, now)}."
    return next_text(now)


def today_text(now: datetime | None = None) -> str:
    now = now or datetime.now()
    parts = [f"{spoken(n)} {clock(t)}" for n, t in times(now.date()) if n != "Sunrise"]
    return "Today: " + ", ".join(parts) + ". " + next_text(now)


# spoken names Whisper / the user may use -> canonical
SPOKEN = {
    "fajr": "Fajr", "fajir": "Fajr", "fajer": "Fajr", "dawn": "Fajr", "sunrise": "Sunrise", "shuruq": "Sunrise",
    "dhuhr": "Dhuhr", "duhr": "Dhuhr", "zuhr": "Dhuhr", "zohr": "Dhuhr", "thuhr": "Dhuhr", "noon": "Dhuhr",
    "jumuah": "Jumuah", "jummah": "Jumuah", "juma": "Jumuah", "friday prayer": "Jumuah",
    "asr": "Asr", "asir": "Asr", "aser": "Asr", "maghrib": "Maghrib", "magrib": "Maghrib", "sunset": "Maghrib",
    "isha": "Isha", "ishaa": "Isha", "esha": "Isha",
    "الفجر": "Fajr", "الشروق": "Sunrise", "الظهر": "Dhuhr", "الجمعة": "Jumuah", "العصر": "Asr", "المغرب": "Maghrib",
    "العشاء": "Isha",
}
