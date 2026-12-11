"""Claude Code permission prompts answered from the phone (idea taken from PhoneBox).

A blocking `PermissionRequest` hook (install_hooks.py) posts the request to /api/hooks/permission and waits.
The phone shows Allow / Deny; the hub answers the hook with the decision. No answer (phone away, night, timeout,
the user answered in the terminal first) = an empty reply, and Claude Code keeps asking in the terminal as usual.

"Always" (phone button, "Hey Jarvis, always allow", /admin) saves a rule in approval_rules.json; the next request
that matches it is allowed by the hub at once, without the phone (idea from OpenJarvis's proactive agent
"always yes"). Rules stay narrow on purpose: a command rule is a prefix like "git status" and never matches a
chained command (&&, ;, |, >, $( … ), and ( ) / { } because PowerShell runs a command inside them) or an option that
makes a tool run a program or write a file (--pre, --output, --upload-pack …). PowerShell rules are exact-only:
PowerShell runs code in so many argument forms that a prefix can't be checked safely (2026-12-10 review: a saved
"Get-Content" rule allowed "Get-Content (Start-Process calc)"). Edit / read rules cover one project folder, minus
.git / .claude / .env.
"""
import asyncio
import ctypes
import json
import logging
import os
import re
import secrets
import threading
import time
from pathlib import PurePath
from urllib.parse import urlparse

from config import APPROVAL_RULES_FILE, atomic_write_json, read_json

log = logging.getLogger("approvals")

RULES_FILE = APPROVAL_RULES_FILE
_rules_lock = threading.Lock()

# ------------------------------------------------------------------ "always allow" rules
CHAIN = re.compile(r"&&|\|\||[;|&`<>(){}\n\r]|\$\(")
# options that make an otherwise harmless tool run a program or write a file: a prefix rule never covers them
RISKY_OPT = re.compile(r"--(pre|output|upload-pack|receive-pack|exec|open-files-in-pager|compress-program|ext-diff"
                       r"|config-env)(=|$)", re.I)
# no rg (--pre runs a program) or sort (--compress-program); no git grep (-O runs a pager), fetch / pull (upload-pack,
# merges), reflog (expire / delete) or worktree (remove --force): those get exact rules only
SAFE_SINGLE = {"ls", "dir", "cat", "head", "tail", "wc", "pwd", "echo", "grep", "which", "where", "tree",
               "diff", "stat", "du", "df", "whoami", "date", "get-childitem", "get-content", "get-item",
               "select-string", "test-path", "get-location", "measure-object", "get-process", "get-date"}
GIT_SAFE = {"status", "diff", "log", "show", "add", "commit", "blame", "ls-files", "rev-parse", "describe", "shortlog"}
# tools whose second word is the real command ("npm test"); "run"/"exec" need the third word too ("npm run build")
RUNNERS = {"uv", "npm", "pnpm", "yarn", "bun", "poetry", "cargo", "go", "dotnet", "npx", "gh", "docker", "pytest",
           "ruff", "mypy", "tsc", "node", "python", "python3", "py", "pip", "pip3", "adb", "winget", "make"}
RUN_WORDS = {"run", "exec", "x", "-m", "test"}
NEVER_WIDE = {"shell", "-c", "eval", "-e", "install", "uninstall", "remove", "rm", "publish", "push", "delete",
              "reset", "kill", "--command", "-command", "api"}
THREE_WORDS = {"gh", "docker"}          # "gh pr" would cover merge / close too: keep "gh pr view"
INTERPRETERS = {"python", "python3", "py", "node", "bash", "sh", "cmd", "powershell", "pwsh", "pip", "pip3"}
EDIT_TOOLS = {"Edit", "MultiEdit", "Write", "NotebookEdit"}
NO_RULE_TOOLS = {"ExitPlanMode", "AskUserQuestion"}
SENSITIVE = re.compile(r"(^|[\\/])(\.git|\.claude)([\\/]|$)|(^|[\\/])\.env(\.[^\\/]*)?$|[\\/]\.ssh[\\/]", re.I)


LONG_CMD = 160     # an exact command longer than this (or multi-line) gets no "Always" button
LABEL_CMD = 48     # the command as shown in the "Always" label (desk phone button, hint, Pocket, /admin)


def _norm_cmd(cmd: str) -> str:
    return re.sub(r"[ \t]+", " ", (cmd or "").strip())


def _clip(text: str, n: int) -> str:
    return text if len(text) <= n else text[:n - 1].rstrip() + "…"


def command_prefix(cmd: str) -> str:
    """The narrowest useful rule for a command: 'git status -s' -> 'git status', 'npm run build -- x' ->
    'npm run build', 'ls -la src' -> 'ls'. Anything risky or unknown -> the exact command."""
    cmd = _norm_cmd(cmd)
    if not cmd or CHAIN.search(cmd):
        return cmd
    toks = cmd.split(" ")
    if any(RISKY_OPT.match(t) for t in toks[1:]):
        return cmd
    t0 = re.sub(r"\.exe$", "", toks[0].replace("\\", "/").split("/")[-1].lower())
    t1 = toks[1].lower() if len(toks) > 1 else ""
    if t0 in SAFE_SINGLE:
        return toks[0]
    if t0 == "git":
        return " ".join(toks[:2]) if t1 in GIT_SAFE else cmd
    if t0 in RUNNERS and t1 and (not t1.startswith("-") or t1 == "-m"):
        if t1 in NEVER_WIDE or (t0 in ("python", "python3", "py", "node") and t1 != "-m"):
            return cmd
        if t1 in RUN_WORDS or t0 in THREE_WORDS:
            t2 = toks[2].lower() if len(toks) > 2 else ""
            if t2 and not t2.startswith("-") and t2 not in NEVER_WIDE and t2 not in INTERPRETERS:
                return " ".join(toks[:3])
            return cmd
        return " ".join(toks[:2])
    return cmd


def _inside(path: str, folder: str) -> bool:
    if not path or not folder:
        return False
    p = os.path.normcase(os.path.normpath(path))
    f = os.path.normcase(os.path.normpath(folder))
    return p == f or p.startswith(f.rstrip("\\/") + os.sep)


def suggest_rule(tool: str, ti: dict, cwd: str) -> dict | None:
    """The rule an "Always" tap on this request would save (None = this kind is never automatic)."""
    ti = ti if isinstance(ti, dict) else {}
    project = PurePath(cwd or ".").name
    if not tool or tool in NO_RULE_TOOLS:
        return None
    if tool in ("Bash", "PowerShell"):
        cmd = _norm_cmd(ti.get("command") or "")
        if not cmd:
            return None
        pre = cmd if tool == "PowerShell" else command_prefix(cmd)      # PowerShell: exact rules only
        exact = pre == cmd
        if exact and ("\n" in cmd or len(cmd) > LONG_CMD):
            return None                      # a one-off script: a rule for it would never match again
        return {"kind": "command", "value": pre, "project": project,
                "label": f"“{_clip(pre, LABEL_CMD)}”" + ("" if exact else " commands") + f" in {project}"}
    if tool in EDIT_TOOLS or tool == "Read":
        path = ti.get("file_path") or ti.get("notebook_path") or ""
        if not cwd or not _inside(path, cwd) or SENSITIVE.search(path):
            return None
        kind = "read" if tool == "Read" else "edit"
        return {"kind": kind, "value": cwd, "project": project,
                "label": f"{'Read' if kind == 'read' else 'Edit'} files in {project}"}
    if tool == "WebFetch":
        host = (urlparse(ti.get("url") or "").hostname or "").lower()
        if not host:
            return None
        host = re.sub(r"^www\.", "", host)
        return {"kind": "fetch", "value": host, "project": "", "label": f"Fetch pages from {host}"}
    if isinstance(ti.get("command"), str):
        return None                          # another tool that runs a command (Monitor …): never a whole-tool rule
    return {"kind": "tool", "value": tool, "project": project, "label": f"{tool_title(tool)} in {project}"}


def rule_matches(rule: dict, tool: str, ti: dict, cwd: str) -> bool:
    ti = ti if isinstance(ti, dict) else {}
    kind, value = rule.get("kind"), rule.get("value") or ""
    project = rule.get("project") or ""
    if project and kind in ("command", "tool") and project.lower() != PurePath(cwd or ".").name.lower():
        return False
    if kind == "command":
        if tool not in ("Bash", "PowerShell") or not value:
            return False
        cmd = _norm_cmd(ti.get("command") or "")
        if cmd.lower() == value.lower():
            return True
        if tool == "PowerShell":                # ( ), { }, @( ), $( ) all run code there: exact rules only
            return False
        return (not CHAIN.search(cmd) and not CHAIN.search(value)
                and cmd.lower().startswith(value.lower() + " ")
                and not any(RISKY_OPT.match(t) for t in cmd[len(value):].split(" ")))
    if kind in ("edit", "read"):
        tools = EDIT_TOOLS if kind == "edit" else {"Read"}
        path = ti.get("file_path") or ti.get("notebook_path") or ""
        return tool in tools and _inside(path, value) and not SENSITIVE.search(path)
    if kind == "fetch":
        host = re.sub(r"^www\.", "", (urlparse(ti.get("url") or "").hostname or "").lower())
        return tool == "WebFetch" and bool(host) and (host == value or host.endswith("." + value))
    if kind == "tool":
        return tool == value and tool not in NO_RULE_TOOLS and not isinstance(ti.get("command"), str)
    return False


def load_rules() -> list[dict]:
    data = read_json(RULES_FILE, [], list)      # damaged = <name>.bad + a logged error, never a silent []
    return [r for r in data if isinstance(r, dict) and r.get("kind") and r.get("value")]


def save_rules(rules: list[dict]) -> list[dict]:
    out, seen = [], set()
    for r in rules:
        kind = r.get("kind")
        value = str(r.get("value") or "").strip()
        if kind not in ("command", "edit", "read", "fetch", "tool") or not value:
            continue
        if kind == "command":
            value = _norm_cmd(value)
        project = str(r.get("project") or "").strip()
        key = (kind, value.lower(), project.lower())
        if key in seen:
            continue
        seen.add(key)
        out.append({"id": str(r.get("id") or secrets.token_hex(4)), "kind": kind, "value": value, "project": project,
                    "label": str(r.get("label") or value)[:200], "created": r.get("created") or time.time(),
                    "uses": int(r.get("uses") or 0), "last": r.get("last") or 0})
    with _rules_lock:
        atomic_write_json(RULES_FILE, out, indent=2, ensure_ascii=False)
    return out


def add_rule(rule: dict) -> list[dict]:
    return save_rules(load_rules() + [{**rule, "created": time.time()}])


def match_rule(tool: str, ti: dict, cwd: str) -> dict | None:
    """The saved rule that allows this request (and counts the use), or None."""
    rules = load_rules()
    for r in rules:
        if rule_matches(r, tool, ti, cwd):
            r["uses"] = int(r.get("uses") or 0) + 1
            r["last"] = time.time()
            try:
                save_rules(rules)
            except OSError:
                pass
            return r
    return None

TOOL_TITLE = {
    "Bash": "Run a command", "PowerShell": "Run a command",
    "Edit": "Edit a file", "MultiEdit": "Edit a file", "Write": "Write a file",
    "NotebookEdit": "Edit a notebook", "Read": "Read a file",
    "WebFetch": "Fetch a web page", "WebSearch": "Search the web",
    "ExitPlanMode": "Start on the plan",
}


def tool_title(tool: str) -> str:
    if tool in TOOL_TITLE:
        return TOOL_TITLE[tool]
    if tool.startswith("mcp__"):
        return "Use " + tool[5:].replace("__", " › ")
    return "Use " + (tool or "a tool")


def _head(text: str, lines: int = 12) -> str:
    rows = text.split("\n")
    more = f"\n… ({len(rows) - lines} more lines)" if len(rows) > lines else ""
    return "\n".join(rows[:lines]) + more


def tool_detail(tool: str, ti: dict) -> str:
    if not isinstance(ti, dict):
        return ""
    s = None
    if tool in ("Bash", "PowerShell"):
        s = ti.get("command")
    elif tool in ("Edit", "MultiEdit", "Read", "NotebookEdit"):
        s = ti.get("file_path") or ti.get("notebook_path")
        if tool == "Edit" and ti.get("new_string"):
            s = f"{s}\n\n{_head(ti['new_string'])}"
    elif tool == "Write":
        s = f"{ti.get('file_path', '')}\n\n{_head(ti.get('content') or '')}"
    elif tool == "WebFetch":
        s = ti.get("url")
    elif tool == "WebSearch":
        s = ti.get("query")
    elif tool == "ExitPlanMode":
        s = _head(ti.get("plan") or "", 20)
    if not s:
        s = json.dumps(ti, indent=1, ensure_ascii=False)
    return s if len(s) <= 3000 else s[:3000] + "…"


def pc_idle_seconds() -> float:
    """How long the keyboard / mouse of this PC have not been touched."""
    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
    info = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    return ((ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0


def _questions(ti: dict) -> list[dict]:
    from aitools import aialerts
    return aialerts.questions_of(ti)


def _fingerprint(tool: str, ti) -> str:
    """What a request is about, to recognise its PostToolUse: the command / file / URL, else the whole input."""
    ti = ti if isinstance(ti, dict) else {}
    for k in ("command", "file_path", "notebook_path", "url", "query"):
        if ti.get(k):
            return f"{tool}\n{k}\n{_norm_cmd(str(ti[k])) if k == 'command' else ti[k]}"
    return f"{tool}\n" + json.dumps(ti, sort_keys=True, ensure_ascii=False, default=str)


def origin_of(src: str, payload: dict) -> dict:
    """Which Claude session (and subagent) a hook payload comes from, and the tool call it is about."""
    payload = payload if isinstance(payload, dict) else {}
    sid = str(payload.get("session_id") or payload.get("sessionId") or "?")
    return {"key": f"{src}:{sid}", "agent": str(payload.get("agent_id") or ""),
            "fp": _fingerprint(str(payload.get("tool_name") or ""), payload.get("tool_input"))}


# Later hook events of the same session that mean a waiting request was answered somewhere else (the PC terminal,
# Claude on the S22). Claude Code doesn't always end the blocking hook's curl when that happens, so the hub would
# keep the card on the desk phone until the timeout (2026-12-07: approved from the S22, the J6 kept "Run a command").
MOVED_ON = ("UserPromptSubmit", "Stop", "SessionEnd")


class Approvals:
    def __init__(self, notify):
        self.notify = notify                 # async callback(list) -> phone + admin
        self._pending: dict[str, dict] = {}  # id -> {"info": dict, "fut": Future}

    def snapshot(self) -> list[dict]:
        """Allow / Deny requests for the desk phone, /admin and voice ("allow" = the oldest). Questions are left out:
        only Sanad Pocket can answer those (it gets them as notifications, aialerts.attach)."""
        return sorted((p["info"] for p in self._pending.values() if not p["fut"].done() and p["info"].get("kind") != "question"),
                      key=lambda a: a["created"])

    def build(self, src: str, payload: dict, timeout: float) -> dict:
        tool = payload.get("tool_name") or ""
        ti = payload.get("tool_input") or {}
        now = time.time()
        rule = suggest_rule(tool, ti, payload.get("cwd") or "")
        return {"id": secrets.token_hex(8), "profile": src,
                "kind": "question" if tool == "AskUserQuestion" else "permission",
                "project": PurePath(payload.get("cwd") or ".").name,
                "session": (payload.get("session_id") or "")[:8],
                "tool": tool, "title": tool_title(tool), "detail": tool_detail(tool, ti),
                "description": ti.get("description", "") if isinstance(ti, dict) else "",
                "always": rule["label"] if rule else "",     # what "Always" would allow from now on ("" = no button)
                "questions": _questions(ti) if tool == "AskUserQuestion" else [],
                "created": now, "expires": now + timeout}

    async def ask(self, info: dict, gone, rule: dict | None = None, origin: dict | None = None) -> str | None:
        """Shows the request and waits for "allow" / "deny". gone(): async, True once the hook went away
        (the user answered in the terminal). Returns None for "no decision". rule: saved on "always".
        origin (origin_of): lets agent_event() drop the request once the session shows it was answered elsewhere."""
        fut = asyncio.get_running_loop().create_future()
        self._pending[info["id"]] = {"info": info, "fut": fut, "rule": rule, "origin": origin}
        log.info("approval %s: %s in %s (%s) sent to the phone", info["id"], info["title"], info["project"], info["profile"])
        await self.notify(self.snapshot(), info)
        try:
            while not fut.done():
                left = info["expires"] - time.time()
                if left <= 0:
                    log.info("approval %s: timed out", info["id"])
                    return None
                try:
                    return await asyncio.wait_for(asyncio.shield(fut), timeout=min(1.0, left))
                except asyncio.TimeoutError:
                    if await gone():
                        log.info("approval %s: answered in the terminal", info["id"])
                        return None
            return fut.result()
        finally:
            self._pending.pop(info["id"], None)
            await self.notify(self.snapshot(), None)

    def decide(self, aid: str, decision: str) -> bool:
        p = self._pending.get(aid)
        if decision not in ("allow", "deny", "skip", "always") or p is None or p["fut"].done():
            return False
        if p["info"].get("kind") == "question" and decision in ("allow", "always"):
            return False                     # a question needs an answer (answer()), not a bare "allow"
        if decision == "always":
            if not p.get("rule"):
                return False
            try:
                add_rule(p["rule"])
                log.info("approval %s: always (new rule: %s)", aid, p["rule"]["label"])
            except OSError as e:
                log.warning("couldn't save the rule (%s); allowing this one only", e)
            decision = "allow"
        log.info("approval %s: %s", aid, decision)
        p["fut"].set_result(None if decision == "skip" else decision)
        return True

    def agent_event(self, src: str, payload: dict) -> int:
        """A hook event (/api/agent-event) arrived: drop the requests it shows were answered somewhere else.
        - PostToolUse of the same tool call (same command / file / URL): it was allowed elsewhere and ran;
        - UserPromptSubmit / Stop / SessionEnd of the same session and agent: the turn moved on (denied, Esc).
        Other PostToolUse (a parallel tool or subagent of the session) and Notification events change nothing.
        Returns how many were dropped. Their hook gets "no decision"; Claude Code already has its answer."""
        if not isinstance(payload, dict) or not self._pending:
            return 0
        event = payload.get("hook_event_name") or payload.get("hookEventName") or payload.get("event") or ""
        if event != "PostToolUse" and event not in MOVED_ON:
            return 0
        o = origin_of(src, payload)
        n = 0
        for aid, p in list(self._pending.items()):
            po = p.get("origin")
            if not po or p["fut"].done() or po["key"] != o["key"]:
                continue
            if event == "PostToolUse":
                if po["fp"] != o["fp"]:
                    continue
            elif event != "SessionEnd" and po["agent"] != o["agent"]:
                continue                     # the main turn ended while a background subagent still waits
            log.info("approval %s: answered elsewhere (%s)", aid, event)
            p["fut"].set_result(None)
            n += 1
        return n

    def waiting(self) -> list[dict]:
        """Everything waiting for the user, questions too (Sanad Pocket → Control → Claude & Codex)."""
        return sorted((p["info"] for p in self._pending.values() if not p["fut"].done()), key=lambda a: a["created"])

    def answer(self, aid: str, answers: dict) -> bool:
        """Answers to an AskUserQuestion, from Sanad Pocket: {question text: chosen label(s) or typed text}."""
        p = self._pending.get(aid)
        if p is None or p["fut"].done() or p["info"].get("kind") != "question" or not isinstance(answers, dict):
            return False
        clean = {str(k)[:2000]: str(v)[:4000] for k, v in answers.items() if str(v).strip()}
        if not clean:
            return False
        log.info("approval %s: answered from the phone (%d)", aid, len(clean))
        p["fut"].set_result({"answers": clean})
        return True

    def decide_oldest(self, decision: str) -> dict | None:
        snap = self.snapshot()
        if snap and self.decide(snap[0]["id"], decision):
            return snap[0]
        return None
