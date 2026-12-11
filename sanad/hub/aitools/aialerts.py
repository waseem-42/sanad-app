"""Phone notifications when an AI needs the user (2026-12-05, user: "if the AI working and they ask me for something
I get notification on my phone from Sanad").

Claude Code / Codex hooks already reach the hub (/api/agent-event -> agents.Agents.hook_event). From those events
this keeps a short list of alerts:
  - "permission": a PermissionRequest (the AI wants to run a command, edit a file, ...) or a permission_prompt
    Notification;
  - "question": a PermissionRequest for AskUserQuestion (the AI asks the user something; the question is in it);
  (an idle_prompt "waiting for your input" = the AI just finished its turn: no notification, the user asked for
  only real questions / permissions.)
Any later event of the same session (the user answered on the PC, the AI went on) adds a "clear" alert, so the
phone removes that session's notification.

Sanad Pocket (the S22) reads them with a long poll: GET /api/pocket/alerts?after=<id>&wait=<s> (routes_share.py),
from its own background service (android/AlertService.java), and shows an Android notification. Only LAN /
Tailscale clients reach the hub (server.LanOnly), like everything else; nothing goes through a push service.
The texts are short (a command's first line, a file name), never a file's contents.
settings.approvals.phone_alerts (default true) turns it off; Jarvis tool `phone_alerts`.

Answering from the phone (2026-12-05, user: "if Claude needs an answer, I can answer it from my phone and he can keep
working"): the blocking PermissionRequest hook (/api/hooks/permission, approvals.py) calls `attach()` while it waits,
which sends the same notification again with the request's id `aid` (+ the question's options): Pocket shows
Allow / Deny / Always, or the answers, as notification buttons and posts the choice to /api/approval/<aid>/...
Claude Code shows its own prompt on the PC at the same time; whichever answer comes first wins.
"""
from __future__ import annotations

from aitools import agent_registry
import asyncio
import secrets
import time
from collections import deque
from pathlib import PurePath

KEEP = 60                       # alerts kept for late pollers
DEDUPE_S = 20                   # the same session + kind again within this = one notification
BOOT = secrets.token_hex(4)     # a new hub run: the phone starts counting again

_alerts: deque = deque(maxlen=KEEP)
_seq = 0
_open: dict[str, dict] = {}     # session key -> its alert the phone still shows
_event: asyncio.Event | None = None
_get_settings = None
_last_poll = 0.0                # when Sanad Pocket's background service last asked (it asks again every ~50 s)
LISTEN_S = 130                  # no poll for this long = no phone to answer on


def configure(get_settings) -> None:
    global _get_settings
    _get_settings = get_settings


def enabled() -> bool:
    try:
        return (_get_settings() if _get_settings else {}).get("approvals", {}).get("phone_alerts", True) is not False
    except Exception:
        return True


def _wake() -> None:
    global _event
    if _event is not None:
        _event.set()
    _event = None


def _push(alert: dict) -> dict:
    global _seq
    _seq += 1
    alert = dict(alert, id=_seq, ts=round(time.time(), 1))
    _alerts.append(alert)
    _wake()
    return alert


def _short(text: str, n: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def _question(ti: dict) -> str:
    qs = ti.get("questions") if isinstance(ti, dict) else None
    if isinstance(qs, list) and qs and isinstance(qs[0], dict):
        return str(qs[0].get("question") or qs[0].get("header") or "")
    return str((ti or {}).get("question") or "")


def _detail(tool: str, ti: dict) -> str:
    """One short line about what it wants to do: the command's first line, the file's name, the URL's host."""
    ti = ti if isinstance(ti, dict) else {}
    if ti.get("command"):
        return str(ti["command"]).strip().splitlines()[0] if str(ti["command"]).strip() else ""
    for k in ("file_path", "notebook_path", "path"):
        if ti.get(k):
            return PurePath(str(ti[k])).name
    if ti.get("url"):
        from urllib.parse import urlparse
        return urlparse(str(ti["url"])).netloc
    return ti.get("description") or ""


def on_hook(src: str, payload: dict) -> dict | None:
    """Called for every agent hook event (agents.hook_event). Returns the alert it added, if any."""
    if not isinstance(payload, dict):
        return None
    event = payload.get("hook_event_name") or payload.get("hookEventName") or payload.get("event") or ""
    sid = str(payload.get("session_id") or payload.get("sessionId") or "?")
    key = f"{src}:{sid}"
    cwd = str(payload.get("cwd") or "")
    if PurePath(cwd or ".").name == ".jarvis":
        return None                                        # Jarvis's own helper calls
    project = PurePath(cwd).name if cwd else ""
    who = agent_registry.label(src)
    kind = title = text = ""
    if event == "PermissionRequest":
        tool = str(payload.get("tool_name") or "")
        ti = payload.get("tool_input") or {}
        if tool == "AskUserQuestion":
            kind, title, text = "question", f"{who} asks you", _question(ti) or "It has a question for you."
        else:
            from aitools import approvals
            kind = "permission"
            title = f"{who} wants to {approvals.tool_title(tool).lower() if tool else 'do something'}"
            text = _detail(tool, ti) or "It needs your OK on the PC."
    elif event == "Notification":
        ntype = str(payload.get("notification_type") or "")
        msg = str(payload.get("message") or "")
        if ntype == "permission_prompt" or "permission" in msg.lower():
            kind, title, text = "permission", f"{who} needs your OK", msg or "It needs your permission on the PC."
        elif ntype == "elicitation_dialog":            # a tool asks the user to fill something in: needs an answer
            kind, title, text = "question", f"{who} asks you", msg or "It needs your answer on the PC."
        else:
            # idle_prompt ("Claude is waiting for your input": it finished its turn) is NOT a question for the user:
            # no phone notification (user, 2026-12-05: "I want only the notification when Claude needs an answer
            # from me ... other than that I don't need any notifications")
            return None
    elif event in ("UserPromptSubmit", "PostToolUse", "Stop", "SessionEnd", "SessionStart"):
        old = _open.pop(key, None)                          # answered / moved on: the phone drops it
        if old is not None and enabled():
            return _push({"kind": "clear", "key": key, "project": project})
        return None
    else:
        return None
    if not enabled():
        return None
    old = _open.get(key)
    if old and old["kind"] in (kind, "question" if kind == "permission" else "") and time.time() - old["ts"] < DEDUPE_S:
        return None                                         # PermissionRequest + its permission_prompt = one
    alert = _push({"kind": kind, "key": key, "project": project, "src": src,
                   "title": _short(title + (f" · {project}" if project else ""), 90), "text": _short(text, 240)})
    _open[key] = alert
    return alert


def polled() -> None:
    global _last_poll
    _last_poll = time.monotonic()


def phone_listening() -> bool:
    """A phone (Sanad Pocket) is waiting for alerts right now, and alerts are on."""
    return enabled() and _last_poll > 0 and time.monotonic() - _last_poll < LISTEN_S


def key_of(src: str, payload: dict) -> str:
    return f"{src}:{payload.get('session_id') or payload.get('sessionId') or '?'}"


def questions_of(ti: dict) -> list[dict]:
    """AskUserQuestion's questions, trimmed for a notification: [{question, header, multi, options: [label]}]."""
    out = []
    for q in (ti.get("questions") if isinstance(ti, dict) else None) or []:
        if isinstance(q, dict) and q.get("question"):
            out.append({"question": str(q["question"]), "header": _short(q.get("header") or "", 30),
                        "multi": bool(q.get("multiSelect")),
                        "options": [_short(o.get("label") if isinstance(o, dict) else o, 60)
                                    for o in (q.get("options") or [])][:6]})
    return out


def attach(src: str, payload: dict, info: dict) -> dict | None:
    """The blocking hook waits for an answer: send the notification again, now answerable (aid + options)."""
    if not enabled():
        return None
    key = key_of(src, payload)
    cwd = str(payload.get("cwd") or "")
    project = PurePath(cwd).name if cwd else ""
    who = agent_registry.label(src)
    ti = payload.get("tool_input") or {}
    if info.get("kind") == "question":
        qs = questions_of(ti)
        title = f"{who} asks you"
        text = qs[0]["question"] if len(qs) == 1 else f"{len(qs)} questions: " + " / ".join(q["question"] for q in qs)
        alert = {"kind": "question", "questions": qs}
    else:
        title = f"{who} wants to {str(info.get('title') or 'do something').lower()}"
        text = _detail(str(payload.get("tool_name") or ""), ti) or "It needs your OK."
        alert = {"kind": "permission", "always": info.get("always") or ""}
    alert = _push(dict(alert, key=key, project=project, src=src, aid=info["id"],
                       title=_short(title + (f" · {project}" if project else ""), 90), text=_short(text, 240)))
    _open[key] = alert
    return alert


def done(src: str, payload: dict, how: str = "") -> None:
    """The hook got its answer (phone or PC) or gave up: the phone drops that notification."""
    key = key_of(src, payload)
    if _open.pop(key, None) is not None:
        _push({"kind": "clear", "key": key, "how": how})


def since(after: int, boot: str = "") -> list[dict]:
    if boot and boot != BOOT:
        after = 0                                           # the hub restarted: its ids start again
    return [a for a in _alerts if a["id"] > after]


async def wait(after: int, boot: str = "", timeout: float = 25) -> list[dict]:
    """The new alerts, waiting up to `timeout` seconds for one (a long poll: the phone asks again right away)."""
    global _event
    end = time.monotonic() + max(0.0, min(timeout, 55))
    while True:
        got = since(after, boot)
        left = end - time.monotonic()
        if got or left <= 0:
            return got
        if _event is None:
            _event = asyncio.Event()
        try:
            await asyncio.wait_for(_event.wait(), left)
        except asyncio.TimeoutError:
            return since(after, boot)


def state() -> dict:
    return {"boot": BOOT, "last": _seq, "on": enabled(), "open": len(_open)}


def status() -> str:
    """Jarvis's phone_alerts tool without on/off: what it does now."""
    return ("I tell your phone (Sanad on the S22) when Claude Code or Codex asks you something. "
            if enabled() else "Phone notifications for AI requests are off. ") + \
        (f"{len(_open)} waiting for you now." if _open else "Nothing is waiting for you now.")
