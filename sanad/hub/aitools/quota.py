"""AI usage (5-hour and weekly limits) per signed-in account (idea taken from PhoneBox). Off unless
settings.quota.enabled is true.

Which accounts: aidetect.usage_accounts() (Check for AI, 2026-12-10), the same list AI Sessions follows (aisync.py):
every signed-in AI with a usage reader, added
automatically (quota.auto) or with one click in /admin -> Setup -> AI on this PC. Readers (READERS):
  claude  each Claude Code profile's OAuth token from <profile>/.credentials.json (read only: NEVER refreshed here,
          Claude Code refreshes it itself) -> api.anthropic.com/api/oauth/usage, the endpoint behind Claude Code's
          /usage. Rate limited per account: each profile is asked at most every 5 minutes, a 429 waits for
          Retry-After. A profile signed in without a token on disk (~/.claude, used by the Claude desktop app) shows a
          note instead of an error: its usage is in the app.
  codex   Codex's own session logs (CODEX_HOME/sessions/**/rollout-*.jsonl): every turn Codex writes its rate limits
          there, so this is local and costs nothing; it is as fresh as the last Codex turn.
A new AI with readable limits = a reader here + `usage="<reader>"` on its aidetect.CATALOG entry.
"""
import asyncio
import json
import logging
import time
from datetime import datetime
from pathlib import Path

import httpx

from aitools import aidetect
import httpssl

log = logging.getLogger("quota")

URL = "https://api.anthropic.com/api/oauth/usage"
EVERY = 300            # seconds between two readings of one account
ON_REFUSED = 1800      # token refused (401): look again after this long (or when the file changes)
READERS = ("claude", "codex")   # aidetect.CATALOG usage= values this file can read
CODEX_TAIL = 512 * 1024   # bytes read from the end of a Codex session log
plan_label = aidetect.plan_label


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


def _window_label(minutes) -> str:
    try:
        m = int(minutes)
    except (TypeError, ValueError):
        return "Limit"
    return {300: "5h", 10080: "Week"}.get(m) or (f"{m // 1440}d" if m % 1440 == 0 else f"{round(m / 60)}h")


def parse_codex(rl: dict, now: float) -> list[dict]:
    """Codex's rate_limits {primary|secondary: {used_percent, window_minutes, resets_at (s) | resets_in_seconds}}.
    A window whose reset time has passed is back to 0 %."""
    out = []
    for key in ("primary", "secondary"):
        w = rl.get(key)
        if not isinstance(w, dict) or w.get("used_percent") is None:
            continue
        resets = w.get("resets_at")                         # resets_in_seconds (older Codex) has no base time: left out
        resets = float(resets) if isinstance(resets, (int, float)) else None
        pct = float(w.get("used_percent") or 0)
        if resets and resets <= now:
            pct, resets = 0.0, None
        out.append({"label": _window_label(w.get("window_minutes")), "pct": pct,
                    "resets": int(resets * 1000) if resets else None, "severity": "normal"})
    return out


def codex_limits(home: str, now: float | None = None) -> tuple[list[dict], float]:
    """(limits, when Codex wrote them) from the newest session log that has them; ([], 0) when none has."""
    now = now or time.time()
    logs = sorted(Path(home, "sessions").glob("*/*/*/rollout-*.jsonl"), reverse=True)[:8]
    for f in logs:
        try:
            with open(f, "rb") as fh:
                fh.seek(0, 2)
                size = fh.tell()
                fh.seek(max(0, size - CODEX_TAIL))
                lines = fh.read().decode("utf-8", "replace").splitlines()
            mtime = f.stat().st_mtime
        except OSError:
            continue
        for line in reversed(lines):
            if '"rate_limits"' not in line:
                continue
            try:
                rl = _find_key(json.loads(line), "rate_limits")
            except ValueError:
                continue
            limits = parse_codex(rl, now) if isinstance(rl, dict) else []
            if limits:
                return limits, mtime
    return [], 0.0


def _find_key(o, key):
    if isinstance(o, dict):
        if key in o and o[key]:
            return o[key]
        for v in o.values():
            found = _find_key(v, key)
            if found:
                return found
    return None


class Quota:
    def __init__(self, notify, conf=lambda: {}):
        self.notify = notify                      # async callback()
        self.conf = conf                          # () -> settings["quota"] (auto / added / removed)
        self.data: dict[str, dict] = {}           # account id -> {"label", "ai", "plan", "limits", "error", "note", "ts"}
        self._next: dict[str, float] = {}
        self._refused: dict[str, tuple[float, float]] = {}   # profile -> (file mtime, when)
        self.enabled = False

    def snapshot(self) -> list[dict]:
        """"profile" is the row's label (a Claude profile name, or the AI's name)."""
        return [{"profile": d.get("label") or p, "id": p, **d} for p, d in self.data.items()
                if d.get("limits") or d.get("error") or d.get("note")]

    def rescan(self) -> None:
        """Read every account again right away (after Check for AI or an Add / Remove click)."""
        self._next.clear()
        self._refused.clear()

    def nudge(self, account: str) -> None:
        """A session of this account finished a turn (Agents.on_turn): its usage moved. Codex is read from its own
        local logs, so read it on the next tick; Claude keeps its 5-minute pace (Anthropic's usage server rate-limits
        each account, see _read)."""
        if (self.data.get(account) or {}).get("ai") == "codex":
            self._next[account] = 0

    def summary(self) -> str:
        """One spoken line per profile, for Jarvis ("how much Claude do I have left?")."""
        parts = []
        for p in self.snapshot():
            if not p.get("limits"):
                continue
            lim = ", ".join(f"{'five hour' if l['label'] == '5h' else l['label'].lower()} {round(l['pct'])}%"
                            for l in p["limits"][:2])
            parts.append(f"{p['profile']}: {lim}")
        return "AI usage: " + "; ".join(parts) + "." if parts else "No AI usage data yet."

    async def loop(self) -> None:
        async with httpx.AsyncClient(verify=httpssl.SSL, timeout=15) as client:
            while True:
                if self.enabled:
                    try:
                        changed = await self.tick(client)
                    except Exception:                 # one bad file must never stop the loop
                        log.exception("usage")
                        changed = False
                    if changed:
                        await self.notify()
                await asyncio.sleep(15)

    async def tick(self, client: httpx.AsyncClient) -> bool:
        accounts = await asyncio.to_thread(aidetect.usage_accounts, self.conf() or {})
        ids = {a["id"] for a in accounts}
        changed = False
        for gone in [k for k in self.data if k not in ids]:          # removed from Usage, or signed out
            self.data.pop(gone)
            changed = True
        for a in accounts:
            if time.time() >= self._next.get(a["id"], 0):
                changed |= await self._read_account(client, a)
        return changed

    async def _read_account(self, client: httpx.AsyncClient, a: dict) -> bool:
        if a["usage"] == "codex":
            return await self._read_codex(a)
        if a["usage"] == "claude":
            name = a["id"]
            self.data.setdefault(name, {"plan": "", "limits": [], "error": "", "ts": 0})
            self.data[name].update(label=a["label"], ai=a["ai"])
            if a.get("login") == "app":
                d = self.data[name]
                self._next[name] = time.time() + EVERY
                note = "signed in · usage in the Claude app" if "Claude app" in a["how"] else a["how"]
                changed = d.get("note") != note or bool(d.get("limits") or d.get("error"))
                d.update(limits=[], error="", plan="", note=note)
                return changed
            return await self._read(client, name, Path(a["home"]) / ".credentials.json")
        return False

    async def _read_codex(self, a: dict) -> bool:
        name = a["id"]
        self._next[name] = time.time() + 60                          # a local file: cheap to look at every minute
        limits, when = await asyncio.to_thread(codex_limits, a["home"])
        d = self.data.setdefault(name, {"plan": "", "limits": [], "error": "", "ts": 0})
        before = (d.get("limits"), d.get("note"))
        d.update(label=a["label"], ai=a["ai"], error="", limits=limits, ts=when,
                 note="" if limits else "no data until you use Codex")
        return (d["limits"], d["note"]) != before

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
        d["plan"], d["note"] = plan_label(o.get("subscriptionType")), ""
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
            if d.get("limits"):
                return False                      # keep showing the last numbers
            # a new account the server hasn't answered for yet: show it anyway (snapshot hides rows with nothing)
            d["error"] = ""
            d["note"] = "signed in · usage server busy, next try " + time.strftime("%H:%M", time.localtime(self._next[name]))
            return True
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
