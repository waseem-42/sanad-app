"""Groq: a fast cloud brain for Jarvis (2026-12-03). OpenAI-compatible chat API with tool calls, ~1 s per answer.

The key lives in sanad/data/groq.key (gitignored; encrypted for this Windows user, secret_file.py). It is only read here and only sent to api.groq.com: never logged,
never put in settings.json, never sent to a page (/admin only learns whether there is one).

Free-tier limits, read from Groq's response headers on 2026-12-03: 8,000 tokens per minute and 1,000 requests per
day, PER MODEL. One Jarvis round is ~4.2k prompt tokens (rules + tools) plus max_tokens, so one model can take
about one round every 30 s. order() hands out the user's model first and the other models while it waits out its
minute. A 429 marks that model busy until Groq says it's free again; when every model is busy, the brain falls back
(the local model if Bionic is up, else Claude).
"""
import logging
import re
import time

import secret_file
from config import GROQ_KEY_FILE

log = logging.getLogger("groq")

URL = "https://api.groq.com/openai/v1/chat/completions"
KEY_FILE = GROQ_KEY_FILE
# id -> (name, extra request fields). gpt-oss always reasons: "low" keeps it to a few tokens, and the reasoning
# isn't sent back. Qwen can skip it ("none").
MODELS = {
    "openai/gpt-oss-120b": ("GPT-OSS 120B", {"reasoning_effort": "low", "include_reasoning": False}),
    "qwen/qwen3.8-27b": ("Qwen 3.8 27B", {"reasoning_effort": "none"}),
    "openai/gpt-oss-20b": ("GPT-OSS 20B", {"reasoning_effort": "low", "include_reasoning": False}),
}
DEFAULT = "openai/gpt-oss-120b"
MAX_TOKENS = 500       # counts against the per-minute budget too (Jarvis says 1-3 sentences)
BUSY_DEFAULT_S = 30.0

_busy: dict[str, float] = {}     # model -> time.monotonic() when it may be used again


class Busy(Exception):
    """Every Groq model is out of its per-minute (or daily) budget, or there is no key."""


def key() -> str:
    return secret_file.read_protecting(KEY_FILE, "Sanad Groq key")


def ready() -> bool:
    return key().startswith("gsk_")


def headers() -> dict:
    return {"Authorization": "Bearer " + key()}


def name(model: str) -> str:
    return MODELS.get(model, (model.split("/")[-1], {}))[0]


def extra(model: str) -> dict:
    return dict(MODELS.get(model, ("", {}))[1])


def order(picked: str) -> list[str]:
    """The picked model first, then the others; models still waiting out a rate limit are left out."""
    now = time.monotonic()
    first = picked if picked in MODELS else DEFAULT
    return [m for m in [first] + [m for m in MODELS if m != first] if _busy.get(m, 0) <= now]


def busy_for(model: str) -> float:
    """Seconds until this model may be used again (0 = now)."""
    return max(0.0, _busy.get(model, 0) - time.monotonic())


def _seconds(text: str) -> float | None:
    """Groq's durations: "7.5s", "577ms", "2m52.8s", "1h2m3s"."""
    m = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m(?!s))?(?:([\d.]+)s)?(?:([\d.]+)ms)?", (text or "").strip())
    if not m or not any(m.groups()):
        try:
            return float(text)
        except (TypeError, ValueError):
            return None
    h, mi, s, ms = m.groups()
    return int(h or 0) * 3600 + int(mi or 0) * 60 + float(s or 0) + float(ms or 0) / 1000


def mark_busy(model: str, resp_headers, body: str = "") -> float:
    """A 429 from Groq: this model rests until Groq says. Returns the seconds."""
    secs = _seconds(resp_headers.get("retry-after", "")) if resp_headers else None
    if secs is None:
        m = re.search(r"try again in ((?:\d+h)?(?:\d+m)?(?:[\d.]+s)?(?:[\d.]+ms)?)", body or "")
        secs = _seconds(m.group(1)) if m else None
    secs = min(max(secs if secs is not None else BUSY_DEFAULT_S, 1.0), 24 * 3600)
    _busy[model] = time.monotonic() + secs
    daily = "per day" in (body or "") or "RPD" in (body or "") or "TPD" in (body or "")
    log.info("Groq %s is rate-limited (%s) for %.0f s", name(model), "daily" if daily else "per minute", secs)
    return secs
