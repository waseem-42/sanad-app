"""Tracks the state of every AI tool: Claude Code / Codex sessions (via hooks) and apps (via polling)."""
import asyncio
import logging
import time
from pathlib import PurePath

from aitools import agent_registry, aisync
import httpx

import httpssl
import psutil

from config import LMSTUDIO_URL, SESSION_STALE_SECONDS

log = logging.getLogger("agents")

# hook event -> state
EVENT_STATE = {
    "SessionStart": "idle",
    "UserPromptSubmit": "working",
    "PostToolUse": "working",
    "PermissionRequest": "waiting",
    "Stop": "done",
}


def _get(d: dict, *keys, default=""):
    for k in keys:
        if d.get(k):
            return d[k]
    return default


class Agents:
    def __init__(self, notify):
        self.notify = notify          # async callback(state_dict)
        self.on_alert = None          # async callback() when aialerts added a phone notification
        self.on_turn = None           # callback(account) when a session finished a turn (Quota.nudge: usage moved)
        self.sessions: dict[str, dict] = {}
        self.apps: dict[str, dict] = {
            "antigravity": {"name": "Antigravity", "on": False, "detail": ""},
            "lmstudio": {"name": "Bionic", "on": False, "detail": ""},
        }

    def snapshot(self) -> dict:
        sessions = sorted(self.sessions.values(), key=lambda s: -s["ts"])
        return {"sessions": sessions, "apps": list(self.apps.values())}

    async def hook_event(self, src: str, payload: dict) -> None:
        event = _get(payload, "hook_event_name", "hookEventName", "event")
        sid = _get(payload, "session_id", "sessionId", default="?")
        key = f"{src}:{sid}"
        if PurePath(_get(payload, "cwd") or ".").name == ".jarvis":
            return   # Jarvis's own helper calls, not a user session
        log.info("hook %s %s %s", src, event, sid[:8])
        try:                    # the user's phone hears when the AI asks something (aialerts.py, 2026-12-05)
            from aitools import aialerts
            if aialerts.on_hook(src, payload) and self.on_alert:
                await self.on_alert()
        except Exception as e:
            log.warning("ai alert: %r", e)

        if event == "Stop" and self.on_turn:
            self.on_turn(aisync.account_of(src))

        if event in ("SessionEnd",):
            if self.sessions.pop(key, None) is not None:
                await self.notify()
            return

        if event == "Notification":
            msg = (_get(payload, "message") or "").lower()
            ntype = _get(payload, "notification_type")
            if ntype == "permission_prompt" or "permission" in msg:
                state = "waiting"
            else:
                return  # idle reminders etc. don't change state
        else:
            state = EVENT_STATE.get(event)
            if state is None:
                return

        cwd = _get(payload, "cwd")
        s = self.sessions.get(key) or {
            "key": key,
            "kind": src if src in agent_registry.NAMES else "claude",
            "agent_name": agent_registry.label(src),
            "profile": src,
            "account": aisync.account_of(src),     # the same key as its row in AI Usage (quota.py)
            "project": PurePath(cwd).name if cwd else "",
        }
        if cwd:
            s["project"] = PurePath(cwd).name
        s["state"] = state
        s["ts"] = time.time()
        if event == "UserPromptSubmit":
            prompt = (_get(payload, "prompt") or "").strip()
            if prompt and not prompt.startswith("<"):   # skip system/task notifications
                s["prompt"] = " ".join(prompt.split())[:80]
        self.sessions[key] = s
        await self.notify()

    async def forget(self, accounts) -> bool:
        """An account stopped being followed (aisync.track): its open sessions go now, not after 30 minutes."""
        gone = [k for k, s in self.sessions.items() if s.get("account") in set(accounts)]
        for k in gone:
            del self.sessions[k]
        if gone:
            await self.notify()
        return bool(gone)

    async def poll_loop(self) -> None:
        async with httpx.AsyncClient(verify=httpssl.SSL, timeout=2) as client:
            while True:
                changed = False

                # stale sessions
                now = time.time()
                for k in [k for k, s in self.sessions.items() if now - s["ts"] > SESSION_STALE_SECONDS]:
                    del self.sessions[k]
                    changed = True

                # Antigravity process
                try:
                    on = any((p.info["name"] or "").lower() == "antigravity.exe"
                             for p in psutil.process_iter(["name"]))
                except Exception:
                    on = False
                changed |= self._set_app("antigravity", on, "")

                # LM Studio server + loaded models
                on, detail = False, ""
                try:
                    r = await client.get(f"{LMSTUDIO_URL}/api/v1/models")      # shows what is really loaded
                    if r.status_code == 200:
                        on = True
                        ids = [i["id"].split("/")[-1] for m in r.json().get("models", []) if m.get("type") == "llm"
                               for i in m.get("loaded_instances") or []]
                        detail = ", ".join(ids) if ids else "model unloaded"
                    else:
                        r = await client.get(f"{LMSTUDIO_URL}/v1/models")
                        if r.status_code == 200:
                            on = True
                            ids = [m["id"].split("/")[-1] for m in r.json().get("data", []) if "embed" not in m["id"]]
                            detail = ", ".join(ids) if ids else "no model"
                except Exception:
                    pass
                changed |= self._set_app("lmstudio", on, detail)

                if changed:
                    await self.notify()
                await asyncio.sleep(5)

    def _set_app(self, key: str, on: bool, detail: str) -> bool:
        a = self.apps[key]
        if a["on"] == on and a["detail"] == detail:
            return False
        a["on"], a["detail"] = on, detail
        return True
