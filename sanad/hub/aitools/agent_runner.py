"""Send a task to Claude Code or Codex headlessly (read-only by default) and capture the answer."""
import glob
import logging
import os
import subprocess
import time
from pathlib import Path

from config import CLAUDE_PROFILES, CREATE_NO_WINDOW, DEFAULT_PROFILE, LOG_DIR, PROJECTS_DIR, claude_exe

log = logging.getLogger("runner")
DEFAULT_CWD = PROJECTS_DIR
TIMEOUT = 15 * 60


def codex_exe() -> str | None:
    hits = glob.glob(os.path.join(os.environ["LOCALAPPDATA"], "OpenAI", "Codex", "bin", "*", "codex.exe"))
    return max(hits, key=os.path.getmtime) if hits else None


def resolve_project(project: str | None) -> Path:
    """'safi' -> <projects folder>/Safi (case-insensitive); unknown -> projects root."""
    if project:
        for p in (DEFAULT_CWD.iterdir() if DEFAULT_CWD.is_dir() else ()):
            if p.is_dir() and p.name.lower() == project.lower().strip():
                return p
    return DEFAULT_CWD


def run(agent: str, prompt: str, project: str | None = None, profile: str = DEFAULT_PROFILE) -> str:
    cwd = resolve_project(project)
    env = os.environ.copy()
    if agent == "claude":
        if profile == "default":
            env.pop("CLAUDE_CONFIG_DIR", None)
        else:
            env["CLAUDE_CONFIG_DIR"] = str(CLAUDE_PROFILES.get(profile, CLAUDE_PROFILES[DEFAULT_PROFILE]))
        cmd = [claude_exe(), "-p", prompt, "--permission-mode", "plan"]
    elif agent == "codex":
        exe = codex_exe()
        if not exe:
            return "Codex CLI not found."
        cmd = [exe, "exec", "--sandbox", "read-only", "--skip-git-repo-check", prompt]
    else:
        return f"I can't send tasks to {agent}."

    log.info("ask %s (%s) in %s: %s", agent, profile, cwd, prompt)
    started = time.time()
    try:
        r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=TIMEOUT, stdin=subprocess.DEVNULL,
                           creationflags=CREATE_NO_WINDOW)
        out = (r.stdout or "").strip() or (r.stderr or "").strip()
    except subprocess.TimeoutExpired:
        out = "Timed out."
    except OSError as e:                     # not installed / not found: say so, never a silent dead task
        log.warning("ask %s: couldn't start it: %s", agent, e)
        out = (f"I couldn't start {'Claude Code' if agent == 'claude' else 'Codex'} on the PC ({e.strerror or e}). "
               "Is it installed?")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    (LOG_DIR / f"ask-{agent}-{stamp}.md").write_text(
        f"# {agent} ({profile}) in {cwd}\n\n**Prompt:** {prompt}\n\n"
        f"**Took:** {round(time.time() - started)}s\n\n---\n\n{out}\n", encoding="utf-8")
    return out
