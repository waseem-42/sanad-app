"""Weather from Open-Meteo (free, no API key) for the location in settings["prayer"] (Riyadh by default)."""
import logging
import time

import httpx

from jarvis import prayer

log = logging.getLogger("weather")
CITY = "Riyadh"          # set by server.py with the prayer location
_cache: dict = {"at": 0.0, "key": None, "data": None}

WMO = {0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "cloudy", 45: "foggy", 48: "foggy",
       51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 61: "light rain", 63: "rain", 65: "heavy rain",
       66: "freezing rain", 67: "freezing rain", 71: "light snow", 73: "snow", 75: "heavy snow", 80: "rain showers",
       81: "rain showers", 82: "heavy rain showers", 95: "thunderstorms", 96: "thunderstorms with hail",
       99: "thunderstorms with hail"}


def _fetch() -> dict:
    key = (round(prayer.LAT, 3), round(prayer.LON, 3))
    if _cache["data"] and _cache["key"] == key and time.time() - _cache["at"] < 600:
        return _cache["data"]
    r = httpx.get("https://api.open-meteo.com/v1/forecast", timeout=10, params={
        "latitude": prayer.LAT, "longitude": prayer.LON, "timezone": "auto", "forecast_days": 2,
        "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m,relative_humidity_2m",
        "daily": "temperature_2m_max,temperature_2m_min,weather_code,precipitation_probability_max"})
    r.raise_for_status()
    _cache.update(at=time.time(), key=key, data=r.json())
    return _cache["data"]


def report(when: str = "now") -> str:
    """One or two short spoken sentences."""
    try:
        d = _fetch()
    except Exception as e:
        log.warning("weather failed: %s", e)
        return "I couldn't get the weather right now."
    day = d["daily"]
    i = 1 if when == "tomorrow" else 0
    hi, lo = round(day["temperature_2m_max"][i]), round(day["temperature_2m_min"][i])
    rain = day.get("precipitation_probability_max", [None, None])[i]
    sky = WMO.get(day["weather_code"][i], "")
    rain_txt = f", {rain}% chance of rain" if rain and rain >= 20 else ""
    if when == "tomorrow":
        return f"Tomorrow in {CITY}: {sky}, high {hi}, low {lo}{rain_txt}."
    c = d["current"]
    now = round(c["temperature_2m"])
    feels = round(c["apparent_temperature"])
    feels_txt = f", feels like {feels}" if abs(feels - now) >= 3 else ""
    return (f"It's {now} degrees and {WMO.get(c['weather_code'], 'clear')} in {CITY}{feels_txt}. "
            f"Today: high {hi}, low {lo}{rain_txt}.")
