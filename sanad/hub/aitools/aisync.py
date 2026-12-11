"""AI Usage + AI Sessions follow ONE account list (2026-12-11, user: "combine AI usage and AI session so they stay in
sync").

Before: Usage (quota.py) followed the accounts in settings.quota (auto / added / removed), while AI Sessions (agents.py)
showed whichever tool had Sanad's hooks in its own settings file (install_hooks.py). Two switches and two names for one
account ("claude:work" in Usage, "work" in hook events). A new Claude account joined Usage by itself but not AI
Sessions until someone clicked (arabdesert, 2026-12-11); removing one from Usage left its hooks in place.

Now settings.quota is the source of truth for both, for the AIs that have both a usage reader and per-account hooks
(Claude Code profiles, Codex: linked()):
  - followed = aidetect.in_usage(): signed in, and added (or auto on), and not removed.
  - track(): one Add / Remove for both. The hooks change FIRST, then the list. An account whose settings file can't be
    edited keeps its old state in both, and the caller says so (never "in Usage but not in AI Sessions").
  - reconcile(): brings the hooks in line with the list: at hub start, every minute (loop) and on Check for AI. New
    signed-in accounts get hooks when auto is on; removed ones lose them. A failed edit is kept per account (shown in
    Check for AI as `sync_error`) and tried again after RETRY seconds, or right away on Check for AI.
  - keep_followed(): switching "Add new ones automatically" off keeps what is followed now (it only stops NEW ones).
  - account_of(): every session carries its account id, the same key as its Usage row, so the two join; Remove drops
    the account's open sessions at once (Agents.forget) and a finished Codex turn re-reads Codex usage (Quota.nudge).
A signed-out account is left as it is (its hooks stay; it has no usage and runs no sessions). Usage's own on/off
switch (quota.enabled) only hides the numbers on the phone: sessions keep showing.
Other AIs with session hooks but no usage reader (Antigravity, Copilot) keep their own "Add to AI Sessions" button.
"""
import asyncio
import logging
import subprocess
import threading
import time

from aitools import agent_registry, aidetect

log = logging.getLogger("aisync")

LINKED = ("claude", "codex")     # aidetect row "sessions" values whose hooks are per account (install_hooks --only)
RETRY = 1800                     # seconds before a failed hook edit is tried again by itself
EVERY = 60                       # seconds between two reconcile passes (scan() itself is cached up to 10 minutes)

_lock = threading.Lock()
_failed: dict[str, tuple[str, float]] = {}       # account id -> (error, when)


def account_of(src: str) -> str:
    """Hook event source ("work", "default", "codex") -> account id ("claude:work", "codex")."""
    if src in agent_registry.NAMES and src != "claude":
        return src
    return "claude:" + (src or "default")


def src_of(account: str) -> str:
    return account.split(":", 1)[1] if account.startswith("claude:") else account


def linked(row: dict) -> bool:
    return bool(row.get("usage")) and row.get("sessions") in LINKED


def wanted(row: dict, conf: dict) -> bool | None:
    """Should this account have Sanad's hooks? None = leave it as it is (not linked, or signed out)."""
    if not linked(row):
        return None
    if aidetect.in_usage(row, conf):
        return True
    if row["id"] in (conf.get("removed") or []):
        return False
    return False if row.get("signed_in") else None


def _set_hooks(row: dict, on: bool) -> str:
    """"" when done, else why not."""
    try:
        agent_registry.hook_account(src_of(row["id"]), on)
    except (ValueError, OSError, subprocess.SubprocessError) as e:
        return str(e) or type(e).__name__
    return ""


def reconcile(conf: dict, force: bool = False) -> dict[str, str]:
    """Hooks in line with the followed accounts. {account: "added" | "removed" | error}; {} = nothing to do.
    force = look at this PC again now and retry failed accounts (Check for AI)."""
    with _lock:
        rows = aidetect.scan(0 if force else aidetect.MAX_AGE)
        now, done = time.time(), {}
        for r in rows:
            want = wanted(r, conf)
            if want is None or want == r["connected"]:
                _failed.pop(r["id"], None)
                continue
            fail = _failed.get(r["id"])
            if fail and not force and now - fail[1] < RETRY:
                continue
            err = _set_hooks(r, want)
            if err:
                _failed[r["id"]] = (err, now)
                done[r["id"]] = err
                log.warning("%s: could not %s its hooks: %s", r["id"], "add" if want else "remove", err)
            else:
                _failed.pop(r["id"], None)
                done[r["id"]] = "added" if want else "removed"
                log.info("%s: hooks %s (follows Usage)", r["id"], done[r["id"]])
        if any(v in ("added", "removed") for v in done.values()):
            aidetect.scan(0)                      # "connected" changed: no stale rows for the next caller
        return done


def track(conf: dict, rows: list[dict], on: bool) -> tuple[dict, list[dict], list[tuple[dict, str]]]:
    """Follow (on) or stop following these accounts in Usage AND AI Sessions. Hooks first, then the list.
    Returns (the new quota settings, the rows done, [(row, error)] for the ones that kept their old state)."""
    ok, failed, edited = [], [], False
    with _lock:
        for r in rows:
            if linked(r) and r.get("connected") != on:
                err = _set_hooks(r, on)
                if err:
                    _failed[r["id"]] = (err, time.time())
                    failed.append((r, err))
                    continue
                edited = True
            _failed.pop(r["id"], None)
            conf = aidetect.set_usage(conf, r["id"], on)
            ok.append(r)
        if edited:
            aidetect.scan(0)
    return conf, ok, failed


def keep_followed(before: dict, after: dict) -> dict:
    """"Add new ones automatically" switched off: what auto followed until now stays followed (added), so the switch
    only stops new accounts and never takes anything out of Usage or AI Sessions."""
    if not before.get("auto", True) or after.get("auto", True):
        return after
    keep = [r["id"] for r in aidetect.scan() if aidetect.in_usage(r, before)]
    return {**after, "added": sorted(set(after.get("added") or []) | set(keep))}


def report(conf: dict) -> list[dict]:
    """Check for AI rows + `linked` and `sync_error` (why its hooks couldn't follow the list)."""
    return [{**r, "linked": linked(r), "sync_error": (_failed.get(r["id"]) or ("",))[0]} for r in aidetect.report(conf, aidetect.scan())]


async def loop(conf, on_change) -> None:
    """Every EVERY seconds: reconcile(conf()). on_change() (async) when an account's hooks changed."""
    while True:
        try:
            done = await asyncio.to_thread(reconcile, conf() or {})
            if done:
                await on_change()
        except Exception:                         # one bad settings file must never stop the loop
            log.exception("ai sync")
        await asyncio.sleep(EVERY)
