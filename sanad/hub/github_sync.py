"""Sanad on GitHub (2026-12-04, user: "make a system so we can upload everything to GitHub so we can update everything
easily"). The project is the private repo waseem-42/sanad-app (git remote "origin", branch main).

- upload(): optionally saves the changed files as a commit, then sends every commit GitHub doesn't have yet. Before
  anything leaves the PC a guard reads what would go: file names (keys, router login, signing key, EFS/IMEI backups,
  memory, root-tools...) and contents (API-token shapes, private-key blocks, and the exact values of this PC's own key
  files). Anything found = nothing is sent, and the reply names the file but never the secret.
  Then the unit tests run (review step 2.4, 2026-12-10) when the outgoing commits touch code (`needs_tests`): a
  failing test = nothing is sent, so a broken commit can't reach GitHub from /admin, Jarvis or the command line.
- update() ("Get updates"): takes GitHub's newer commits (rebase, local changes kept aside and put back), then does
  what they need: a newer phone app is rebuilt (the phone then offers "Update now"), changed hub code restarts the hub,
  web pages need nothing (served no-cache). A Windows app change is only reported (Sanad.exe is running).
- /admin -> PC -> System -> GitHub (routes_admin /api/admin/github*), Jarvis tool "github", and on the command line
  `sanad/dev.ps1 publish | update | github` (= `python github_sync.py upload|update|status`).

Tests never run git, push or the test suite: they replace _git / _run / _run_tests (conftest.no_real_pc,
eval_jarvis.sandbox)."""
import logging
import re
import socket
import subprocess
import sys
import json
import threading
import time
from pathlib import Path

import secret_file
from config import APP_DIR, DATA_DIR

log = logging.getLogger("github")
ROOT = APP_DIR.parent                      # the git repo (C:\Projects\Sanad)
BRANCH = "main"
CREATE_NO_WINDOW = 0x08000000
_lock = threading.Lock()

# never leaves the PC, whatever .gitignore says (a second line of defence)
FORBIDDEN = re.compile(
    r"((^|/)sanad/data/|(^|/)providers/|\.key$|\.dat$|\.p12$|\.jks$|\.keystore$|\.pem$|(^|/)signing/|password\.txt$|(^|/)\.env(\.|$)|"
    r"remote_devices\.json$|(^|/)sanad/memory\.json$|(^|/)sanad/brain_box/|tasks\.sqlite3$|(^|/)root-tools/|"
    r"(^|/)sanad/brain_backups/|memory_vectors\.json$|memory_learn\.json$|journal\.jsonl$|sanad-brain-\d+\.json$|"
    r"backup-efs|(^|/)(efs|cpefs|m9kefs)[^/]*$|imei)", re.I)
TOKENS = re.compile(
    r"gsk_[A-Za-z0-9]{20,}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|sk-ant-[A-Za-z0-9_-]{20,}|"
    r"sk-[A-Za-z0-9]{32,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----|tskey-[a-z]+-[A-Za-z0-9]{10,}|"
    r"xox[bp]-[A-Za-z0-9-]{20,}|AIza[0-9A-Za-z_-]{35}")


def _git(*args: str, timeout: float = 60) -> tuple[int, str]:
    """git in the repo: (exit code, stdout + stderr). Replaced in tests."""
    try:
        p = subprocess.run(["git", "-c", "core.quotepath=off", *args], cwd=ROOT, capture_output=True, timeout=timeout,
                           creationflags=CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, f"git didn't finish: {e}"
    return p.returncode, (p.stdout + p.stderr).decode("utf-8", "replace").rstrip()


def _run(cmd: list[str], timeout: float = 600) -> tuple[int, str]:
    """Any other program (the phone app's build). Replaced in tests."""
    try:
        p = subprocess.run(cmd, cwd=ROOT, capture_output=True, timeout=timeout, creationflags=CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)
    return p.returncode, (p.stdout + p.stderr).decode("utf-8", "replace").rstrip()


# what the unit tests cover: an upload that touches one of these runs them first (docs alone don't)
TESTED = ("sanad/hub/", "sanad/web/", "sanad/phone/")
TESTS_TIMEOUT = 420


def needs_tests(names: list[str]) -> bool:
    return any(n.startswith(TESTED) or n.endswith(("pyproject.toml", "uv.lock")) for n in names)


def _python() -> str:
    """The hub's own Python, with a console (the hub runs as Sanad.exe = pythonw, which has none)."""
    exe = Path(sys.executable)
    console = exe.with_name("python.exe")
    return str(console if console.exists() else exe)


def _run_tests(timeout: float = TESTS_TIMEOUT) -> tuple[bool, str]:
    """The unit tests (pytest in sanad/hub; they never act on the PC): (passed, a short summary). Replaced in tests."""
    try:
        p = subprocess.run([_python(), "-m", "pytest", "-q", "-x"], cwd=APP_DIR / "hub", capture_output=True,
                           timeout=timeout, creationflags=CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, f"the tests didn't finish ({type(e).__name__})"
    return p.returncode == 0, summarize_tests((p.stdout + p.stderr).decode("utf-8", "replace"))


def summarize_tests(out: str) -> str:
    """pytest -q output -> "1 failed, 2074 passed (first: tests/test_x.py::test_y)"."""
    lines = [ln.strip().strip("=").strip() for ln in out.splitlines() if ln.strip()]
    last = next((ln for ln in reversed(lines) if re.search(r"\b(passed|failed|error|errors|no tests ran)\b", ln)),
                lines[-1][:200] if lines else "no output")
    first = re.search(r"^(?:FAILED|ERROR) (\S+)", out, re.M)
    return last + (f" (first: {first.group(1)})" if first else "")


def _out(*args: str, timeout: float = 60) -> str:
    code, out = _git(*args, timeout=timeout)
    return out if code == 0 else ""


def _local_secrets() -> list[str]:
    """The values of this PC's own key files (never logged or returned): a copy of one anywhere = stop."""
    vals = []
    # the data folder (config.DATA_DIR, 2026-12-10) and the old place, for a copy that wasn't moved yet
    for path in [*(DATA_DIR / "providers").glob("*"), *(APP_DIR / "providers").glob("*")]:
        try:
            value = json.loads(path.read_text(encoding="utf-8")).get("key")
            if value:
                vals.append(value)
        except (ValueError, OSError):
            pass
    for f in [*DATA_DIR.glob("*.key"), *APP_DIR.glob("*.key"), APP_DIR / "android" / "signing" / "password.txt"]:
        text = secret_file.read(f)            # groq.key / gemini.key are encrypted (DPAPI): the guard needs the value
        vals += [ln.strip() for ln in text.splitlines() if len(ln.strip()) >= 8]
    return vals


def guard(paths: list[str], patch: str) -> list[str]:
    """What must not go to GitHub in these files / this patch, as sentences that never quote a secret."""
    problems = [f"{p} looks like a key, password or private backup" for p in paths if FORBIDDEN.search(p)]
    added = "\n".join(ln for ln in patch.splitlines() if ln.startswith("+") and not ln.startswith("+++"))
    if TOKENS.search(added):
        problems.append("something that looks like an API token or private key is in the changes")
    if any(v in added for v in _local_secrets()):
        problems.append("one of this PC's own key values is in the changes")
    return problems


def _repo_link() -> str:
    url = _out("remote", "get-url", "origin")
    m = re.search(r"github\.com[:/](.+?)(?:\.git)?$", url)
    return f"https://github.com/{m.group(1)}" if m else url


def _counts() -> tuple[int, int]:
    """(commits only here, commits only on GitHub) against the last fetch."""
    out = _out("rev-list", "--left-right", "--count", f"{BRANCH}...origin/{BRANCH}")
    try:
        a, b = out.split()
        return int(a), int(b)
    except ValueError:
        return 0, 0


def _changes() -> list[str]:
    """Files changed here and not saved as a commit yet (what .gitignore keeps out isn't listed)."""
    out = _out("status", "--porcelain", "--untracked-files=all")
    return [ln[3:].strip().strip('"') for ln in out.splitlines() if len(ln) > 3]


def status(fetch: bool = True) -> dict:
    """Where this PC stands against GitHub."""
    error = ""
    if fetch:
        code, out = _git("fetch", "--quiet", "origin", BRANCH, timeout=45)
        if code:
            error = "Couldn't reach GitHub (offline, or the login expired): " + out.splitlines()[-1][:200] if out else \
                "Couldn't reach GitHub."
    ahead, behind = _counts()
    changes = _changes()
    head = _out("log", "-1", "--format=%h%x1f%s%x1f%ct").split("\x1f")
    remote = _out("log", "-1", "--format=%h%x1f%s%x1f%ct", f"origin/{BRANCH}").split("\x1f")
    return {"ok": True, "repo": _repo_link(), "branch": _out("rev-parse", "--abbrev-ref", "HEAD") or BRANCH,
            "ahead": ahead, "behind": behind, "changes": changes[:40], "changes_count": len(changes),
            "head": {"id": head[0], "text": head[1], "at": int(head[2])} if len(head) == 3 else None,
            "github": {"id": remote[0], "text": remote[1], "at": int(remote[2])} if len(remote) == 3 else None,
            "error": error, "checked": int(time.time())}


def describe(s: dict) -> str:
    """One or two sentences for Jarvis and the command line."""
    if s.get("error"):
        return s["error"]
    parts = []
    if s["ahead"]:
        parts.append(f"{s['ahead']} change{'s' if s['ahead'] != 1 else ''} saved on this PC that GitHub doesn't have yet")
    if s["behind"]:
        parts.append(f"{s['behind']} update{'s' if s['behind'] != 1 else ''} on GitHub this PC doesn't have")
    if s["changes_count"]:
        parts.append(f"{s['changes_count']} edited file{'s' if s['changes_count'] != 1 else ''} not saved yet")
    return "Sanad and GitHub are in sync." if not parts else "Not in sync yet: " + "; ".join(parts) + "."


def _pull() -> tuple[bool, str]:
    """GitHub's newer commits on top of this PC's (local edits put aside and back). False + why on a conflict."""
    code, out = _git("pull", "--rebase", "--autostash", "origin", BRANCH, timeout=120)
    if code:
        _git("rebase", "--abort")
        files = re.findall(r"CONFLICT \([^)]*\): .*? in (\S+)", out)
        return False, ("This PC and GitHub changed the same lines" + (f" ({', '.join(files[:4])})" if files else "")
                       + ". Nothing was changed here; ask Claude to merge them.")
    return True, out


def upload(save_changes: bool = True, message: str = "") -> dict:
    """Save edited files as a commit (save_changes), check everything outgoing, send it to GitHub."""
    with _lock:
        s = status()
        if s["error"]:
            return {"ok": False, "text": s["error"], "status": s}
        saved = 0
        if save_changes and s["changes_count"]:
            _git("add", "-A")
            names = _out("diff", "--cached", "--name-only").splitlines()
            problems = guard(names, _out("diff", "--cached", "--text", timeout=120))
            if problems:
                _git("reset", "-q")
                return {"ok": False, "text": "Nothing was uploaded: " + "; ".join(problems[:3]) + ". Add it to "
                        ".gitignore or remove it, then try again.", "status": s}
            msg = message.strip()[:200] or f"Changes from {socket.gethostname()} ({time.strftime('%Y-%m-%d %H:%M')})"
            code, out = _git("commit", "-q", "-m", msg + "\n\nUploaded from Sanad (/admin -> PC -> System -> GitHub).")
            if code:
                _git("reset", "-q")
                return {"ok": False, "text": "Couldn't save the changes: " + out[-300:], "status": s}
            saved = len(names)
        if s["behind"]:
            ok, why = _pull()
            if not ok:
                return {"ok": False, "text": why, "status": status(fetch=False)}
        ahead, _ = _counts()
        if not ahead:
            return {"ok": True, "text": "Nothing new to upload: GitHub already has everything.", "status": status(False)}
        names = _out("log", "--name-only", "--format=", f"origin/{BRANCH}..{BRANCH}").splitlines()
        problems = guard([n for n in names if n], _out("log", "-p", "--text", "--format=", f"origin/{BRANCH}..{BRANCH}",
                                                       timeout=120))
        if problems:
            return {"ok": False, "text": "Nothing was uploaded: " + "; ".join(problems[:3]) + ". Ask Claude to take it "
                    "out of those commits.", "status": status(False)}
        if needs_tests(names):
            passed, summary = _run_tests()
            log.info("github: tests before upload: %s", summary)
            if not passed:
                return {"ok": False, "text": f"Nothing was uploaded: the tests fail ({summary}). Fix them (or ask "
                        "Claude), then upload again.", "status": status(False)}
        code, out = _git("push", "origin", f"{BRANCH}:{BRANCH}", timeout=180)
        if code:
            return {"ok": False, "text": "GitHub refused the upload: " + (out.splitlines() or [""])[-1][:200],
                    "status": status(False)}
        log.info("github: uploaded %d commit(s)%s", ahead, f", {saved} file(s) saved first" if saved else "")
        return {"ok": True, "text": f"Uploaded {ahead} change{'s' if ahead != 1 else ''} to GitHub"
                + (f" ({saved} edited file{'s' if saved != 1 else ''} saved first)." if saved else "."),
                "status": status(False)}


def build_phone_app() -> tuple[bool, str]:
    code, out = _run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                      str(APP_DIR / "android" / "build.ps1")])
    m = re.search(r"Sanad Pocket (\S+) \(versionCode", out)
    return code == 0, (m.group(1) if m else "") if code == 0 else out[-300:]


def update() -> dict:
    """Take GitHub's newer commits and do what they need. restart = the caller restarts the hub afterwards."""
    with _lock:
        s = status()
        if s["error"]:
            return {"ok": False, "text": s["error"], "status": s}
        if not s["behind"]:
            return {"ok": True, "text": "Already up to date with GitHub.", "status": s}
        before = _out("rev-parse", "HEAD")
        ok, why = _pull()
        if not ok:
            return {"ok": False, "text": why, "status": status(False)}
        changed = _out("diff", "--name-only", f"{before}..HEAD").splitlines()
        notes, restart = [f"Got {s['behind']} update{'s' if s['behind'] != 1 else ''} from GitHub."], False
        if any(p.startswith("sanad/android/") for p in changed):
            built, info = build_phone_app()
            notes.append(f"Phone app {info} built: open Sanad on the phone and tap Update now." if built
                         else "The phone app didn't build: " + info)
        if any(p.startswith("sanad/desktop/") for p in changed):
            notes.append("The Windows app changed: rebuild it with sanad/desktop/build.ps1 when it's closed.")
        if any(p.startswith("sanad/hub/") or p.endswith(("pyproject.toml", "uv.lock")) for p in changed):
            restart = True
            notes.append("The hub restarts now to use the new code.")
        log.info("github: updated %s..HEAD (%d files)%s", before[:8], len(changed), ", restart" if restart else "")
        return {"ok": True, "text": " ".join(notes), "restart": restart, "changed": changed[:60], "status": status(False)}


if __name__ == "__main__":                 # sanad/dev.ps1 publish | update | github
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "upload":
        r = upload(save_changes="--no-save" not in sys.argv)
    elif cmd == "update":
        r = update()
        if r.get("restart"):
            print("Restart the hub (or press Restart in /admin) to load the new code.")
    else:
        r = {"ok": True, "text": describe(status())}
    print(r["text"])
    sys.exit(0 if r["ok"] else 1)
