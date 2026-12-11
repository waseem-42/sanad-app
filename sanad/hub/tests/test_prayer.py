from datetime import datetime, timedelta

from jarvis import prayer


def test_admin_schedule_after_isha_and_after_midnight():
    now = datetime(2026, 11, 24, 23, 59)
    tomorrow = now.date() + timedelta(days=1)
    fajr = dict(prayer.times(tomorrow))["Fajr"]
    isha = dict(prayer.times(now.date()))["Isha"]
    late = prayer.admin_schedule(now)
    early = prayer.admin_schedule(datetime(2026, 11, 25, 0, 0))

    assert late["date"] == "2026-11-24"
    assert all(row["passed"] and not row["next"] for row in late["today"])
    assert late["next_prayer"] == {"name": "Fajr", "ar": prayer.ARABIC["Fajr"],
                                   "time": prayer.clock(fajr), "at": int(fajr.timestamp() * 1000),
                                   "tomorrow": True, "previous_at": int(isha.timestamp() * 1000)}
    assert early["date"] == "2026-11-25"
    assert early["next_prayer"] == dict(late["next_prayer"], tomorrow=False)
    assert next(row for row in early["today"] if row["next"])["at"] == late["next_prayer"]["at"]


def test_admin_schedule_skips_sunrise_and_marks_friday_prayer():
    now = datetime(2026, 11, 27, 8)
    schedule = prayer.admin_schedule(now)
    fajr = dict(prayer.times(now.date()))["Fajr"]

    assert schedule["next_prayer"]["name"] == "Jumu'ah"
    assert schedule["next_prayer"]["previous_at"] == int(fajr.timestamp() * 1000)
    assert not schedule["next_prayer"]["tomorrow"]
    assert next(row for row in schedule["today"] if row["name"] == "Sunrise")["passed"]
