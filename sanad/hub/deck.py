"""Buttons (stream deck) logic: folders, multi-step buttons, two-state buttons, long press, live values in labels.
Ideas taken from Macro Deck (github.com/Macro-Deck-App, no code copied). Kept free of server.py so the tests
can import it (server.py opens hub.log, audio and adb at import).

buttons.json is a list of buttons. Only id/label/icon/action/args were there before 2026-11-23; every other
field is optional, so an old file loads unchanged:
  {"id", "label", "icon", "action", "args", "say",
   "color": "blue",                      tile tint, one of COLORS (dim, AMOLED-safe)
   "buttons": [...],                     action "folder": the buttons inside (same schema, nested)
   "hold": {"action", "args"},           a long press runs this instead of the tap action
   "state": "toggle" | "webcam" | ...,   two states: "toggle" = the hub flips it on every tap (kept in
                                         button_states.json), else read live from the hub (LIVE_STATES)
   "on": {"label", "icon", "color"},     how the tile looks while the state is on (empty = same, lit green)
   "on_action": {"action", "args"}}      a tap while on runs this (none = the normal action)
Action "steps": args {"steps": [{"action", "args"}, ...]} runs like a My command (wait, say, jarvis, button,
command and every button action), stopping at the first step that fails.
Labels can hold live values: "CPU {cpu}%", "{time}". HUB_VARS come from the hub (`vars` message), PHONE_VARS
the phone page works out itself.
"""
import json
import logging
import re
import threading
from pathlib import Path

log = logging.getLogger("deck")

COLORS = ("blue", "green", "orange", "red", "purple", "teal", "pink", "gray")
LIVE_STATES = {                                   # state name -> what "on" means (shown in /admin)
    "webcam": "Webcam mode is on",
    "dictation": "Typing mode is on",
    "pc_sound": "PC sound plays on the phone",
    "playing": "Media is playing on the PC",
    "muted": "PC sound is muted",
    "night": "Night mode is on",
    "listening": "Jarvis is listening",
    "discord_muted": "Discord mic is muted",
}
HUB_VARS = ("cpu", "ram", "gpu", "gpu_temp", "vram", "volume", "playing", "artist")
PHONE_VARS = ("time", "date", "day", "timer", "prayer", "prayer_in", "battery")
BUTTON_ONLY = ("folder", "steps")                 # button actions that aren't PC actions (no voice tool, no step)
STEP_HUB = ("wait", "say", "jarvis", "button")   # = commands.HUB_STEPS
MAX_DEPTH = 4                                     # folders inside folders
MAX_STEPS = 20
LABEL_MAX = 24
VAR_RE = re.compile(r"\{([a-z_]+)\}")


class BadButtons(ValueError):
    """buttons.json from /admin that can't be saved (the message says why)."""


# ---------------------------------------------------------------- the tree
def walk(buttons: list, depth: int = 0):
    """Every button, folders first then what's inside them, in order."""
    for b in buttons or []:
        if not isinstance(b, dict):
            continue
        yield b
        if b.get("action") == "folder" and depth < MAX_DEPTH:
            yield from walk(b.get("buttons") or [], depth + 1)


def find(buttons: list, bid: str) -> dict | None:
    if not isinstance(bid, str) or not bid:          # a My command step / request with no id or a non-text one
        return None
    return next((b for b in walk(buttons) if b.get("id") == bid), None)


def path_to(buttons: list, bid: str) -> list[str] | None:
    """Folder ids from the top down to the button ([] = on the first screen), None = no such button."""
    for b in buttons or []:
        if not isinstance(b, dict):
            continue
        if b.get("id") == bid:
            return []
        if b.get("action") == "folder":
            sub = path_to(b.get("buttons") or [], bid)
            if sub is not None:
                return [b["id"]] + sub
    return None


def vars_used(buttons: list) -> set[str]:
    """Live value names written in any label ({cpu}, {time}...)."""
    out = set()
    for b in walk(buttons):
        for text in (b.get("label") or "", (b.get("on") or {}).get("label") or ""):
            out.update(VAR_RE.findall(text))
    return out


def fill(text: str, values: dict) -> str:
    """Puts live values into a label (same rule as the phone's fillVars): unknown names stay as written."""
    def one(m):
        k = m.group(1)
        if k not in values:
            return m.group(0)
        v = values[k]
        return "–" if v is None or v == "" else str(v)
    return VAR_RE.sub(one, text or "")


# ---------------------------------------------------------------- saving from /admin
def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9_-]", "", (text or "").lower())


def _action(raw, allowed: set, where: str) -> dict:
    """{"action", "args"} for hold / on_action / one step; raises BadButtons."""
    if not isinstance(raw, dict) or not raw.get("action"):
        raise BadButtons(f"{where}: no action")
    a = str(raw["action"])
    args = raw.get("args") if isinstance(raw.get("args"), dict) else {}
    if a == "steps":
        return {"action": "steps", "args": {"steps": _steps(args.get("steps"), allowed, where)}}
    if a not in allowed:
        raise BadButtons(f"{where}: action not allowed: {a}")
    return {"action": a, "args": args}


def _steps(raw, allowed: set, where: str) -> list[dict]:
    if not isinstance(raw, list) or not raw:
        raise BadButtons(f"{where}: add at least one step")
    if len(raw) > MAX_STEPS:
        raise BadButtons(f"{where}: keep at most {MAX_STEPS} steps")
    out = []
    for i, s in enumerate(raw):
        a = str((s or {}).get("action") or "") if isinstance(s, dict) else ""
        if a not in allowed and a not in STEP_HUB:
            raise BadButtons(f"{where}, step {i + 1}: action not allowed: {a or 'none'}")
        out.append({"action": a, "args": s.get("args") if isinstance(s.get("args"), dict) else {}})
    return out


def clean(items, allowed, depth: int = 0, seen: set | None = None) -> list[dict]:
    """What /admin sent → what buttons.json keeps. `allowed` = PC / hub actions (routes_admin.ADMIN_ACTIONS).
    Ids stay unique across all folders (a voice phrase or a My command step finds a button by id)."""
    if not isinstance(items, list):
        raise BadButtons("Not a list of buttons")
    allowed = set(allowed)
    seen = set() if seen is None else seen
    out = []
    for i, b in enumerate(items):
        if not isinstance(b, dict):
            raise BadButtons(f"Button {i + 1} is not an object")
        action = b.get("action")
        name = str(b.get("label") or b.get("id") or f"Button {i + 1}")[:LABEL_MAX]
        if action not in allowed and action not in BUTTON_ONLY:
            raise BadButtons(f"Action not allowed: {action}")
        bid = _slug(b.get("id") or b.get("label") or f"b{i}") or f"b{i}"
        while bid in seen:
            bid += "_"
        seen.add(bid)
        item = {"id": bid, "label": str(b.get("label", ""))[:LABEL_MAX], "icon": str(b.get("icon") or "dot"),
                "action": action, "args": b.get("args") if isinstance(b.get("args"), dict) else {}}
        if str(b.get("say") or "").strip():
            item["say"] = str(b["say"]).strip()[:200]
        if b.get("color") in COLORS:
            item["color"] = b["color"]
        if action == "folder":
            if depth >= MAX_DEPTH:
                raise BadButtons(f"{name}: folders go {MAX_DEPTH} deep at most")
            item["args"] = {}
            item["buttons"] = clean(b.get("buttons") or [], allowed, depth + 1, seen)
        elif action == "steps":
            item["args"] = {"steps": _steps((b.get("args") or {}).get("steps"), allowed, name)}
        if b.get("hold") and action != "folder":
            item["hold"] = _action(b["hold"], allowed, f"{name} (long press)")
        st = b.get("state")
        if st and action != "folder":
            if st != "toggle" and st not in LIVE_STATES:
                raise BadButtons(f"{name}: unknown state {st}")
            item["state"] = st
            on = b.get("on") if isinstance(b.get("on"), dict) else {}
            look = {}
            if str(on.get("label") or "").strip():
                look["label"] = str(on["label"])[:LABEL_MAX]
            if on.get("icon"):
                look["icon"] = str(on["icon"])
            if on.get("color") in COLORS:
                look["color"] = on["color"]
            if look:
                item["on"] = look
            if b.get("on_action"):
                item["on_action"] = _action(b["on_action"], allowed, f"{name} (tap while on)")
        out.append(item)
    return out


# ---------------------------------------------------------------- pressing
def pick(b: dict, on: bool = False, hold: bool = False) -> dict:
    """The {"action", "args"} a press runs: long press → `hold` (if set), a tap while on → `on_action`."""
    if hold and b.get("hold"):
        return b["hold"]
    if on and b.get("state") and b.get("on_action"):
        return b["on_action"]
    return {"action": b.get("action"), "args": b.get("args") or {}}


class Toggles:
    """On / off of the "toggle" buttons (the hub flips them on each tap). Survives hub restarts."""

    def __init__(self, file: Path):
        self.file = file
        self._lock = threading.Lock()
        self._data: dict[str, bool] | None = None

    def _load(self) -> dict[str, bool]:
        if self._data is None:
            try:
                raw = json.loads(self.file.read_text(encoding="utf-8"))
                self._data = {str(k): bool(v) for k, v in raw.items()} if isinstance(raw, dict) else {}
            except (OSError, ValueError):
                self._data = {}
        return self._data

    def get(self, bid: str) -> bool:
        with self._lock:
            return self._load().get(bid, False)

    def set(self, bid: str, on: bool) -> None:
        with self._lock:
            d = self._load()
            if d.get(bid, False) == on:
                return
            if on:
                d[bid] = True
            else:
                d.pop(bid, None)
            try:
                self.file.write_text(json.dumps(d, indent=1), encoding="utf-8")
            except OSError:
                log.exception("can't save %s", self.file)

    def flip(self, bid: str) -> bool:
        on = not self.get(bid)
        self.set(bid, on)
        return on


def is_on(b: dict, live: dict, toggles: Toggles) -> bool:
    st = b.get("state")
    if not st:
        return False
    if st == "toggle":
        return toggles.get(b.get("id") or "")
    return bool(live.get(st))


def states(buttons: list, live: dict, toggles: Toggles) -> dict[str, bool]:
    """{button id: on} for every two-state button (what the phone lights up)."""
    return {b["id"]: is_on(b, live, toggles) for b in walk(buttons) if b.get("state") and b.get("id")}


def phone_view(buttons: list, on: dict[str, bool], depth: int = 0) -> list[dict]:
    """What GET /api/buttons sends the phone: looks only (actions stay on the hub). A plain old button is still
    exactly {id, label, icon}."""
    out = []
    for b in buttons or []:
        if not isinstance(b, dict) or not b.get("id"):
            continue
        v = {k: b.get(k, "") for k in ("id", "label", "icon")}
        if b.get("color") in COLORS:
            v["color"] = b["color"]
        if b.get("action") == "folder":
            v["buttons"] = phone_view(b.get("buttons") or [], on, depth + 1) if depth < MAX_DEPTH else []
        if b.get("hold"):
            v["hold"] = True
        if b.get("state"):
            v["state"] = bool(on.get(b["id"]))
            if b.get("on"):
                v["on"] = b["on"]
        out.append(v)
    return out


def hub_vars(pc: dict | None, volume: int | None, muted: bool | None, media: dict | None) -> dict:
    """The live values the hub knows, as label text ({cpu} → "12")."""
    pc = pc or {}
    out = {"cpu": pc.get("cpu"), "ram": pc.get("ram"), "gpu": pc.get("gpu"), "gpu_temp": pc.get("gpu_temp"),
           "vram": pc.get("vram_used"),
           "volume": ("muted" if muted else volume) if volume is not None else None,
           "playing": (media or {}).get("title") or "", "artist": (media or {}).get("artist") or ""}
    return {k: ("" if v is None else v) for k, v in out.items()}
