"""Discover coding agents and install explicitly selected user-level integrations."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading

from config import APP_DIR, CREATE_NO_WINDOW

NAMES = {"claude": "Claude Code", "codex": "Codex", "antigravity": "Google Antigravity", "copilot": "VS Code Copilot"}
_lock = threading.Lock()
BRIDGE = APP_DIR / "hub" / "agent_bridge.py"


def discover():
    home = Path.home()
    appdata = Path(os.environ.get("APPDATA") or home / "AppData/Roaming")
    programs = Path(os.environ.get("LOCALAPPDATA") or home / "AppData/Local") / "Programs"
    codex = Path(os.environ.get("CODEX_HOME") or home / ".codex")
    claude = Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude")
    ag = home / ".gemini/config"
    vscode = appdata / "Code/User"
    copilot = Path(os.environ.get("COPILOT_HOME") or home / ".copilot")
    targets = {
        "claude": (bool(shutil.which("claude") or claude.is_dir() or list(home.glob(".claude-*/settings.json"))),
                   claude / "settings.json", home / ".claude.json", "Session status, permission alerts and phone approvals"),
        "codex": (bool(shutil.which("codex") or codex.is_dir()), codex / "hooks.json", codex / "config.toml",
                  "Session status and permission alerts"),
        "antigravity": (bool(shutil.which("agy") or shutil.which("antigravity") or
                             list((home / ".gemini").glob("antigravity*")) or (programs / "Antigravity").is_dir()),
                        ag / "hooks.json", ag / "mcp_config.json", "Session activity; answer prompts in the editor"),
        "copilot": (bool(list((home / ".vscode/extensions").glob("github.copilot*")) or
                        (vscode / "globalStorage/github.copilot-chat").exists()),
                    copilot / "hooks/sanad.json", vscode / "mcp.json", "Session activity and permission notifications"),
    }
    return [{"id": key, "name": NAMES[key], "installed": installed, "hooks": str(hooks), "mcp": str(mcp),
             "support": support, "can_mcp": key not in ("claude", "codex") or bool(shutil.which(key))}
            for key, (installed, hooks, mcp, support) in targets.items()]


def label(src):
    return NAMES.get(src, "Claude")


def _merge(path, change):
    """Fail closed on malformed/JSONC configs. Replace only after parsing and merging successfully."""
    with _lock:
        try:
            original = path.read_text(encoding="utf-8-sig") if path.exists() else "{}"
            data = json.loads(original)
            if not isinstance(data, dict):
                raise ValueError
            change(data)
        except (ValueError, TypeError, AttributeError):
            raise ValueError("Could not merge this configuration. Check its JSON in the editor first.") from None
        path.parent.mkdir(parents=True, exist_ok=True)
        target = path.with_name(path.name + ".sanad-tmp")
        target.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        target.replace(path)


def _command(agent, event):
    return f'"{sys.executable}" "{BRIDGE}" hook {agent} {event}'


def hook_config(agent):
    if agent == "copilot":
        events = {"sessionStart": "SessionStart", "userPromptSubmitted": "UserPromptSubmit",
                  "agentStop": "Stop", "sessionEnd": "SessionEnd", "notification": "Notification"}
        return {"version": 1, "hooks": {key: [{"type": "command", "powershell": "& " + _command(agent, event),
                                               "timeoutSec": 4}] for key, event in events.items()}}
    events = {"SessionStart": "SessionStart", "PreInvocation": "UserPromptSubmit", "Stop": "Stop"}
    return {"sanad-status": {key: [{"type": "command", "command": _command(agent, event), "timeout": 4}]
                             for key, event in events.items()}}


def _run(cmd):
    result = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=CREATE_NO_WINDOW, timeout=30)
    if result.returncode:
        raise ValueError("The agent could not update its configuration. Check its settings and retry.")


def hook_account(src, on):
    """Add (on) or remove Sanad's hooks for ONE Claude Code profile ("default", "work") or "codex". Only
    aisync.py calls this: Usage and AI Sessions follow one account list (settings.quota). Raises ValueError."""
    _run([sys.executable, str(APP_DIR / "install_hooks.py"), "--only", src, *([] if on else ["--remove"])])


def connect(agent, feature):
    """Hooks for Claude Code / Codex are not here: they follow Usage's account list (aisync.track / ui.ai_follow)."""
    row = next((r for r in discover() if r["id"] == agent and r["installed"]), None)
    if not row or feature not in ("hooks", "mcp"):
        raise ValueError("Choose an installed agent and a supported integration.")
    if feature == "hooks" and agent in ("claude", "codex"):
        raise ValueError("Claude Code and Codex join AI Sessions together with Usage: use Check for AI.")
    if feature == "hooks":
        config = hook_config(agent)
        def add(data):
            for k, v in config.items():
                if k in data and data[k] != v:
                    raise ValueError("Existing configuration")
                data[k] = v
        _merge(Path(row["hooks"]), add)
    elif agent in ("claude", "codex"):
        exe = shutil.which(agent)
        if not exe:
            raise ValueError("Install the agent CLI to register Sanad MCP.")
        scope = ["--scope", "user"] if agent == "claude" else []
        _run([exe, "mcp", "add", *scope, "sanad", "--", sys.executable, str(BRIDGE), "mcp"])
    else:
        def add(data):
            servers = data.setdefault("servers" if agent == "copilot" else "mcpServers", {})
            spec = {"command": sys.executable, "args": [str(BRIDGE), "mcp"]}
            if agent == "copilot":
                spec["type"] = "stdio"
            if "sanad" in servers and servers["sanad"] != spec:
                raise ValueError("Existing configuration")
            servers["sanad"] = spec
        _merge(Path(row["mcp"]), add)
    return "Connected. Start a new agent session to use Sanad."
