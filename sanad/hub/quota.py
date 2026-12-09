"""Claude subscription usage (5-hour and weekly limits) per Claude Code profile (idea taken from PhoneBox).

Reads each profile's OAuth token from <profile dir>/.credentials.json (read only: it is NEVER refreshed here,
Claude Code refreshes it itself) and asks api.anthropic.com/api/oauth/usage, the endpoint behind Claude Code's
/usage. That endpoint is rate limited per account, so each profile is asked at most every 5 minutes and a 429
waits for Retry-After. Off unless settings.quota.enabled is true.
"""
import asyncio
import json
import logging
import time
from datetime import datetime

import httpx

import httpssl

from config import CLAUDE_PROFILES

log = logging.getLogger("quota")

URL = "https://api.anthropic.com/api/oauth/usage"
EVERY = 300            # seconds between two readings of one profile
ON_REFUSED = 1800      # token refused (401): look again after this long (or when the file changes)


def _iso_ms(s) -> int | None:
    if not s:
        return None
    try:
        return int(datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        return None


def parse_limits(body: dict) -> list[dict]:
    """Both reply formats: `limits` [{kind, percent, resets_at}] and the older five_hour / seven_day."""
    out = []
    for lim in body.get("limits") or []:
        kind = lim.get("kind")
        model = ((lim.get("scope") or {}).get("model") or {}).get("display_name")
        label = {"session": "5h", "weekly_all": "Week"}.get(kind) or (f"Week · {model}" if kind == "weekly_scoped" else kind or "Limit")
        out.append({"label": label, "pct": float(lim.get("percent") or 0), "resets": _iso_ms(lim.get("resets_at")),
                    "severity": lim.get("severity") or "normal"})
    if not out:
        for key, label in (("five_hour", "5h"), ("seven_day", "Week"), ("seven_day_opus", "Week · Opus")):
            o = body.get(key)
            if isinstance(o, dict) and o.get("utilization") is not None:
                out.append({"label": label, "pct": float(o.get("utilization") or 0), "resets": _iso_ms(o.get("resets_at")),
                            "severity": "normal"})
    return out


def plan_label(sub: str | None) -> str:
    return {"max": "Max", "pro": "Pro", "team": "Team", "enterprise": "Enterprise"}.get((sub or "").lower(), sub or "")


class Quota:
    def __init__(self, notify):
        self.notify = notify                      # async callback()
        self.data: dict[str, dict] = {}           # profile -> {"plan", "limits", "error", "ts"}
        self._next: dict[str, float] = {}
        self._refused: dict[str, tuple[float, float]] = {}   # profile -> (file mtime, when)
        self.enabled = False

    def snapshot(self) -> list[dict]:
        return [{"profile": p, **d} for p, d in self.data.items() if d.get("limits") or d.get("error")]

    def summary(self) -> str:
        """One spoken line per profile, for Jarvis ("how much Claude do I have left?")."""
        parts = []
        for p in self.snapshot():
            if not p.get("limits"):
                continue
            lim = ", ".join(f"{'five hour' if l['label'] == '5h' else l['label'].lower()} {round(l['pct'])}%"
                            for l in p["limits"][:2])
            parts.append(f"{p['profile']}: {lim}")
        return "Claude usage: " + "; ".join(parts) + "." if parts else "No Claude usage data yet."

    async def loop(self) -> None:
        async with httpx.AsyncClient(verify=httpssl.SSL, timeout=15) as client:
            while True:
                if self.enabled:
                    changed = False
                    for name, folder in CLAUDE_PROFILES.items():
                        if time.time() >= self._next.get(name, 0):
                            changed |= await self._read(client, name, folder / ".credentials.json")
                    if changed:
                        await self.notify()
                await asyncio.sleep(15)

    async def _read(self, client: httpx.AsyncClient, name: str, path) -> bool:
        now = time.time()
        self._next[name] = now + EVERY
        try:
            mtime = path.stat().st_mtime
            o = json.loads(path.read_text(encoding="utf-8")).get("claudeAiOauth") or {}
        except FileNotFoundError:
            return self.data.pop(name, None) is not None
        except (OSError, ValueError):
            self._next[name] = now + 30           # Claude Code may be rewriting the file
            return False
        token = o.get("accessToken") or ""
        d = self.data.setdefault(name, {"plan": "", "limits": [], "error": "", "ts": 0})
        d["plan"] = plan_label(o.get("subscriptionType"))
        refused = self._refused.get(name)
        if not token:
            d["error"] = "not signed in"
            return True
        if refused and refused[0] == mtime and now - refused[1] < ON_REFUSED:
            return False                          # same token the server refused: wait for a new sign-in
        exp = (o.get("expiresAt") or 0) / 1000
        if exp and exp - now < 60:
            d["error"] = "token expired (Claude Code renews it when it runs)"
            self._next[name] = now + 60
            return True
        try:
            r = await client.get(URL, headers={"Authorization": f"Bearer {token}", "anthropic-beta": "oauth-2025-04-20"})
        except httpx.HTTPError as e:
            log.info("%s: %s", name, e)
            self._next[name] = now + 60
            return False
        if r.status_code in (429, 503):
            try:
                wait = int(r.headers.get("retry-after") or 600)
            except ValueError:
                wait = 600
            self._next[name] = now + max(wait, EVERY)
            log.info("%s: rate limited, next try in %d s", name, max(wait, EVERY))
            return False
        if r.status_code == 401:
            self._refused[name] = (mtime, now)
            d["error"] = "sign in again in Claude Code"
            return True
        if r.status_code != 200:
            d["error"] = f"HTTP {r.status_code}"
            return True
        limits = parse_limits(r.json())
        if not limits:
            d["error"] = "unknown reply format"
            return True
        d.update(limits=limits, error="", ts=now)
        return True
