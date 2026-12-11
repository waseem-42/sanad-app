"""Add Sanad hooks to every Claude Code profile and to Codex, next to existing hooks:
status pings (async) + a blocking PermissionRequest hook so prompts can be answered on the phone (Claude only).

Usage:  uv run --project hub python install_hooks.py [--remove] [--agent claude|codex] [--only <profile>|codex]
--only: one Claude profile ("default", "work") or "codex" (hub/aitools/aisync.py adds / removes one account at a time).
Backups of each file go to sanad/backups/ before any change. Re-running is safe (idempotent).
"""
import os
import json
import shutil
import sys
import time
from pathlib import Path

HOME = Path.home()
APP = Path(__file__).resolve().parent
MARK = "/api/agent-event"   # identifies our status hook entries
APPROVAL_MARK = "/api/hooks/permission"   # the blocking Allow / Deny hook (Claude Code only)
APPROVAL_WAIT = 620          # seconds; the hub gives up first (approvals.timeout_seconds, max 600)

TARGETS = {
    # always ~/.claude, never CLAUDE_CONFIG_DIR: run from inside a profile's session (or a hub started from one) it
    # pointed "default" at that profile, so ~/.claude got no hooks (2026-12-11)
    "default": HOME / ".claude" / "settings.json",
    **{p.name[8:]: p / "settings.json" for p in sorted(HOME.glob(".claude-*")) if p.is_dir()},
    "codex": Path(os.environ.get("CODEX_HOME") or HOME / ".codex") / "hooks.json",
}

CLAUDE_EVENTS = ["UserPromptSubmit", "PostToolUse", "PermissionRequest", "Notification", "Stop", "SessionEnd"]
CODEX_EVENTS = ["UserPromptSubmit", "PostToolUse", "PermissionRequest", "Stop", "SessionEnd"]


def hook_cmd(src: str) -> str:
    # fails silently (exit 0) when the hub is not running; 204 response => prints nothing
    if src == "codex":
        # Codex runs hooks through PowerShell, which can't parse the curl line below (`@-`, `||`)
        return f'node "{(APP / "codex_hook.js").as_posix()}" "{MARK}?src={src}"'
    return f'curl.exe -s -m 2 --data-binary @- "http://127.0.0.1:8765/api/agent-event?src={src}" || exit 0'


def approval_cmd(src: str) -> str:
    # blocks until the phone answers; hub down / no answer -> empty output = Claude Code asks in the terminal
    return (f'curl.exe -s -m {APPROVAL_WAIT} --data-binary @- '
            f'"http://127.0.0.1:8765/api/hooks/permission?src={src}" || exit 0')


def is_ours(group: dict) -> bool:
    return any(MARK in h.get("command", "") or APPROVAL_MARK in h.get("command", "") for h in group.get("hooks", []))


def update(src: str, path: Path, remove: bool) -> None:
    if not path.exists() and (remove or not path.parent.is_dir()):
        print(f"skip {src}: {path} not found")
        return
    backup_dir = APP / "backups"
    backup_dir.mkdir(exist_ok=True)
    if path.exists():
        shutil.copy2(path, backup_dir / f"{src}-{path.name}.{time.strftime('%Y%m%d-%H%M%S')}.bak")

    data = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    hooks = data.setdefault("hooks", {})
    events = CODEX_EVENTS if src == "codex" else CLAUDE_EVENTS

    # drop our old entries everywhere, keep everything else untouched
    for ev in list(hooks):
        hooks[ev] = [g for g in hooks[ev] if not is_ours(g)]
        if not hooks[ev]:
            del hooks[ev]

    if not remove:
        for ev in events:
            # Codex caps SessionEnd hooks at 3 s (and warns when asked for more)
            h = {"type": "command", "command": hook_cmd(src), "timeout": 3 if ev == "SessionEnd" else 5}
            if src != "codex":
                h["async"] = True   # Claude Code: never block the agent on the status ping
            hooks.setdefault(ev, []).append({"matcher": "", "hooks": [h]} if ev in ("PostToolUse", "PermissionRequest")
                                            else {"hooks": [h]})
        if src != "codex":   # Allow / Deny from the phone
            hooks["PermissionRequest"].append({"matcher": "", "hooks": [
                {"type": "command", "command": approval_cmd(src), "timeout": APPROVAL_WAIT + 10}]})

    tmp = path.with_name(path.name + ".sanad-tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)
    print(f"{'removed' if remove else 'installed'} {src}: {path}")


def _arg(name: str) -> str | None:
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv[:-1] else None


if __name__ == "__main__":
    remove = "--remove" in sys.argv
    agent, only = _arg("--agent"), _arg("--only")
    if only is not None and only not in TARGETS:
        print(f"no such profile: {only}")
        sys.exit(1)
    for src, path in TARGETS.items():
        if only is not None and src != only:
            continue
        if agent is None or agent == ("codex" if src == "codex" else "claude"):
            update(src, path, remove)
