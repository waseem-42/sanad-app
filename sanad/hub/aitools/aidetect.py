"""Check for AI (2026-12-10, user: "detect which AI tools I use and add them automatically ... so anyone can use it").

Finds the AI tools on this PC and whether each is signed in, read only: it looks at programs on PATH, install folders
and the tool's own login file, and never starts a tool, calls a server or changes a file. The rows feed:
  - Usage (quota.py) AND AI Sessions, as one list (aisync.py, 2026-12-11): every signed-in account with a usage
    reader (`usage=`) is followed automatically (settings.quota.auto, default on); the user can Add / Remove each one
    with one click (quota.added / removed). For Claude Code profiles and Codex the same list decides their activity
    hooks (aisync.reconcile / track edit the tool's settings file: this file still only reads).
  - Other AIs with hooks but no usage reader (Antigravity, Copilot): "Add to AI Sessions" (agent_registry.connect).

ADDING AN AI = one AI(...) entry in CATALOG below. Fields:
  home    the tool's own folder; "$ENV|default" uses the env var when set. Existing = installed.
  exe     program names on PATH (any one = installed)
  apps    more install files / folders, globs allowed ("~", %VAR% expanded)
  login   (file, "key.path", ...): signed in when any key path in that JSON file has a value; file relative to home
  who     key path in the login file for the account's display name (never an e-mail)
  sessions  agent_registry id: "Add to AI Sessions" connects it
  usage   quota.py reader that can show its limits ("claude", "codex")
  profiles  "claude": one row per Claude Code profile folder (~/.claude, ~/.claude-<name>)

Claude Code's sign-in (the "default · not signed in" bug, 2026-12-10): a profile is signed in when its
.credentials.json has claudeAiOauth.accessToken, OR when its .claude.json records an oauthAccount. ~/.claude is the
profile the Claude desktop app runs Claude Code in: the app hands Claude Code its login at start, so the token is
never written to ~/.claude/.credentials.json (that file then holds only plugin MCP tokens) while ~/.claude.json
still names the signed-in account. Its usage can't be read here (no token on disk): it shows as signed in through
the Claude app, and the app's own Settings → Usage shows the limits.
"""
from dataclasses import dataclass
import glob
import json
import os
from pathlib import Path
import shutil
import threading
import time

HOOK_MARKS = ("/api/agent-event", "agent_bridge.py")    # install_hooks.MARK / agent_registry.BRIDGE


@dataclass(frozen=True)
class AI:
    id: str
    name: str
    kind: str = "coding agent"            # coding agent | chat app | local models
    home: str = ""
    exe: tuple = ()
    apps: tuple = ()
    login: tuple = ()
    who: str = ""
    sessions: str = ""
    usage: str = ""
    profiles: str = ""


CATALOG = [
    AI("claude", "Claude Code", exe=("claude",), sessions="claude", usage="claude", profiles="claude"),
    AI("claude_app", "Claude app", "chat app",
       apps=("%LOCALAPPDATA%/AnthropicClaude", "%LOCALAPPDATA%/Packages/Claude_*", "%PROGRAMFILES%/WindowsApps/Claude_*")),
    AI("codex", "Codex", home="$CODEX_HOME|~/.codex", exe=("codex",),
       login=("auth.json", "tokens.access_token", "OPENAI_API_KEY"), sessions="codex", usage="codex"),
    AI("gemini", "Gemini CLI", exe=("gemini",), apps=("~/.gemini/settings.json", "~/.gemini/oauth_creds.json"),
       login=("~/.gemini/oauth_creds.json", "refresh_token", "access_token")),
    AI("antigravity", "Google Antigravity", exe=("agy", "antigravity"),
       apps=("%LOCALAPPDATA%/Programs/Antigravity", "~/.gemini/antigravity"), sessions="antigravity"),
    AI("copilot", "GitHub Copilot (VS Code)",
       apps=("~/.vscode/extensions/github.copilot*", "%APPDATA%/Code/User/globalStorage/github.copilot-chat"),
       sessions="copilot"),
    AI("cursor", "Cursor", exe=("cursor",), apps=("%LOCALAPPDATA%/Programs/cursor", "~/.cursor")),
    AI("windsurf", "Windsurf", exe=("windsurf",), apps=("%LOCALAPPDATA%/Programs/Windsurf", "~/.codeium/windsurf")),
    AI("kiro", "Kiro", exe=("kiro",), apps=("%LOCALAPPDATA%/Programs/Kiro", "~/.kiro")),
    AI("opencode", "OpenCode", exe=("opencode",), apps=("~/.local/share/opencode", "~/.config/opencode")),
    AI("qwen", "Qwen Code", exe=("qwen",), apps=("~/.qwen",)),
    AI("chatgpt", "ChatGPT app", "chat app", apps=("%LOCALAPPDATA%/Packages/OpenAI.ChatGPT-Desktop_*",
                                                  "%LOCALAPPDATA%/Programs/ChatGPT")),
    AI("lmstudio", "LM Studio", "local models", exe=("lms",),
       apps=("~/.lmstudio", "%LOCALAPPDATA%/Programs/LM Studio", "%LOCALAPPDATA%/Programs/Bionic")),
    AI("ollama", "Ollama", "local models", exe=("ollama",), apps=("~/.ollama", "%LOCALAPPDATA%/Programs/Ollama")),
]
BY_ID = {a.id: a for a in CATALOG}

_lock = threading.Lock()
_cache: dict = {"at": 0.0, "rows": []}
MAX_AGE = 600                 # seconds a scan is reused (quota reads it every 15 s)


def _path(s: str, base: Path | None = None) -> Path:
    if s.startswith("$") and "|" in s:
        var, default = s[1:].split("|", 1)
        s = os.environ.get(var) or default
    p = Path(os.path.expandvars(os.path.expanduser(s)))
    return p if p.is_absolute() or base is None else base / p


def _exists(p: Path) -> bool:
    s = str(p)
    if any(c in s for c in "*?["):
        return bool(glob.glob(s))
    try:
        return p.exists()
    except OSError:
        return False


def _json(p: Path) -> dict:
    try:
        d = json.loads(p.read_text(encoding="utf-8-sig"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _key(d: dict, path: str):
    for part in path.split("."):
        d = d.get(part) if isinstance(d, dict) else None
    return d


def _hooked(p: Path) -> bool:
    try:
        text = p.read_text(encoding="utf-8-sig")
    except OSError:
        return False
    return any(m in text for m in HOOK_MARKS)


# ---------------------------------------------------------------- Claude Code profiles
def claude_profiles() -> dict[str, Path]:
    """name -> config folder, read fresh (a profile made after the hub started shows up on the next scan).
    Same rule as config.CLAUDE_PROFILES."""
    home = Path.home()
    out = {"default": home / ".claude"}
    for p in sorted(home.glob(".claude-*")):
        if p.is_dir() and ((p / ".credentials.json").exists() or (p / "settings.json").exists() or (p / "projects").is_dir()):
            out[p.name.removeprefix(".claude-")] = p
    return out


def claude_login(folder: Path) -> dict:
    """{"state": "token" | "app" | "none", "plan", "account"}. token = Sanad can read its usage; app = signed in, but
    the token is held by the program that started Claude Code (the Claude desktop app for ~/.claude)."""
    o = _json(folder / ".credentials.json").get("claudeAiOauth") or {}
    if o.get("accessToken"):
        return {"state": "token", "plan": plan_label(o.get("subscriptionType")), "account": ""}
    home = Path.home()
    cfg = home / ".claude.json" if folder == home / ".claude" else folder / ".claude.json"
    acct = _json(cfg).get("oauthAccount") or {}
    if acct.get("accountUuid"):
        return {"state": "app", "plan": "", "account": str(acct.get("displayName") or "")}
    return {"state": "none", "plan": "", "account": ""}


def plan_label(sub) -> str:
    return {"max": "Max", "pro": "Pro", "team": "Team", "enterprise": "Enterprise"}.get((sub or "").lower(), sub or "")


# ---------------------------------------------------------------- scan
def _found(ai: AI) -> bool:
    if ai.home and _path(ai.home).is_dir():
        return True
    if any(shutil.which(e) for e in ai.exe):
        return True
    return any(_exists(_path(a)) for a in ai.apps)


def _signed_in(ai: AI):
    if not ai.login:
        return None, ""
    base = _path(ai.home) if ai.home else None
    d = _json(_path(ai.login[0], base))
    ok = any(_key(d, k) for k in ai.login[1:])
    return ok, (str(_key(d, ai.who) or "") if ok and ai.who else "")


def _hooks_file(ai: AI, home: Path | None, registry: dict) -> Path | None:
    if ai.profiles == "claude" and home is not None:
        return home / "settings.json"
    return Path(registry[ai.sessions]) if ai.sessions in registry else None


def _rows() -> list[dict]:
    from aitools import agent_registry
    registry = {r["id"]: r["hooks"] for r in agent_registry.discover()}
    app_found = _found(BY_ID["claude_app"])
    rows = []
    for ai in CATALOG:
        if not _found(ai) and not ai.profiles:
            continue
        if ai.profiles == "claude":
            for name, folder in claude_profiles().items():
                if not folder.is_dir():
                    continue
                login = claude_login(folder)
                how = {"token": "signed in", "none": "not signed in",
                       "app": "signed in through the Claude app" if app_found else "signed in (token kept by another app)"}
                hooks = _hooks_file(ai, folder, registry)
                rows.append({"id": f"claude:{name}", "ai": ai.id, "name": f"{ai.name} · {name}", "label": name,
                             "kind": ai.kind, "signed_in": login["state"] != "none", "how": how[login["state"]],
                             "login": login["state"], "plan": login["plan"], "account": login["account"],
                             "home": str(folder), "sessions": ai.sessions,
                             "connected": bool(hooks and _hooked(hooks)), "usage": ai.usage})
            continue
        ok, who = _signed_in(ai)
        hooks = _hooks_file(ai, None, registry) if ai.sessions else None
        rows.append({"id": ai.id, "ai": ai.id, "name": ai.name, "label": ai.name, "kind": ai.kind, "signed_in": ok,
                     "how": "installed" if ok is None else "signed in" if ok else "not signed in",
                     "login": "" if ok is None else "token" if ok else "none", "plan": "", "account": who,
                     "home": str(_path(ai.home)) if ai.home else "", "sessions": ai.sessions,
                     "connected": bool(hooks and _hooked(hooks)), "usage": ai.usage})
    return rows


def scan(max_age: float = MAX_AGE) -> list[dict]:
    """Every AI found on this PC (one row per Claude Code profile). max_age=0 = look again now."""
    with _lock:
        if max_age and _cache["rows"] and time.time() - _cache["at"] < max_age:
            return _cache["rows"]
        rows = _rows()
        _cache.update(at=time.time(), rows=rows)
        return rows


def in_usage(row: dict, conf: dict) -> bool:
    """Tracked in Usage: it has a usage reader, it is signed in, and the user added it or auto-add is on and they
    didn't remove it."""
    if not row.get("usage") or not row.get("signed_in"):
        return False
    rid = row["id"]
    if rid in (conf.get("added") or []):
        return True
    return bool(conf.get("auto", True)) and rid not in (conf.get("removed") or [])


def usage_accounts(conf: dict, max_age: float = MAX_AGE) -> list[dict]:
    return [r for r in scan(max_age) if in_usage(r, conf)]


def set_usage(conf: dict, rid: str, on: bool) -> dict:
    """The quota settings after one Add to Usage / Remove click (a new dict; the caller saves it)."""
    added = [x for x in conf.get("added") or [] if x != rid]
    removed = [x for x in conf.get("removed") or [] if x != rid]
    (added if on else removed).append(rid)
    return {**conf, "added": added, "removed": removed, **({"enabled": True} if on else {})}


def report(conf: dict, rows: list[dict] | None = None) -> list[dict]:
    """Scan rows + whether each is in Usage now, for /admin and Jarvis."""
    rows = scan(0) if rows is None else rows
    return [{**r, "in_usage": in_usage(r, conf) and bool(conf.get("enabled"))} for r in rows]


def find(rows: list[dict], name: str) -> list[dict]:
    """Rows matching a spoken / typed name: an id ("codex", "claude:work"), an AI ("claude" = every profile), a
    profile ("work") or part of a name ("copilot")."""
    n = (name or "").strip().lower()
    if not n:
        return []
    exact = [r for r in rows if n in (r["id"].lower(), r["ai"].lower(), r["label"].lower())]
    return exact or [r for r in rows if n in r["name"].lower()]


def describe(rows: list[dict]) -> str:
    """One spoken line: what was found and how it's signed in."""
    if not rows:
        return "I didn't find any AI tools on this PC."
    parts = []
    for r in rows:
        s = ("Claude " + r["label"] if r["ai"] == "claude" else r["name"]) + (f" ({r['how']})" if r["how"] != "installed" else "")
        extra = [x for x, on in (("in Usage", r.get("in_usage")), ("in AI Sessions", r["connected"])) if on]
        parts.append(s + (", " + " and ".join(extra) if extra else ""))
    return f"Found {len(rows)}: " + "; ".join(parts) + "."
