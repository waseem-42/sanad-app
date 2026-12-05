"""Updates for installed copies (2026-12-05, user: "make sure if we update the app they know about it").

Sanad-Setup.exe writes sanad/VERSION ("1.1.0"). Only then (an installed copy, not a git checkout: those use
github_sync) the hub asks GitHub's public Releases API of the public repo once a day (settings.updates.check) whether
a newer version is out. A newer one shows a bar in /admin ("Update now"), an event on the overview, and Jarvis
knows (tool `sanad_update`). Update now downloads that release's Sanad-Setup.exe (sha256 checked when GitHub gives
it) and runs it with --auto: it stops this hub, installs over it (the user's files are kept) and starts it again.
Sanad Pocket then offers its own "Update now" (the new APK is in the install). Nothing about the user is sent:
one anonymous GET to api.github.com. Tests replace _fetch / _download / _launch."""
import asyncio
import hashlib
import logging
import re
import subprocess
import tempfile
import time
from pathlib import Path

from config import APP_DIR, CREATE_NO_WINDOW, REPO_DIR

log = logging.getLogger("updates")
REPO = "waseem-42/sanad-app"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
VERSION_FILE = APP_DIR / "VERSION"
DAY = 24 * 3600
state = {"latest": "", "notes": "", "url": "", "sha256": "", "page": "", "checked": 0.0, "error": "", "installing": False}


def current() -> str:
    """This install's version, '' for a git checkout (no updates from here)."""
    try:
        return VERSION_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _tuple(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3]) or (0,)


def newer(latest: str, mine: str) -> bool:
    return bool(latest and mine) and _tuple(latest) > _tuple(mine)


def _fetch() -> dict:
    """The latest release as GitHub's JSON. Replaced in tests."""
    import httpx
    r = httpx.get(API, timeout=15, headers={"Accept": "application/vnd.github+json", "User-Agent": "Sanad"})
    r.raise_for_status()
    return r.json()


def check() -> dict:
    """Ask GitHub now. Blocking."""
    try:
        rel = _fetch()
    except Exception as e:                      # offline, rate limit
        state.update(error="Couldn't check for updates (offline?).", checked=time.time())
        log.info("update check failed: %s", e)
        return info()
    asset = next((a for a in rel.get("assets") or [] if a.get("name") == "Sanad-Setup.exe"), {})
    digest = str(asset.get("digest") or "")
    state.update(latest=str(rel.get("tag_name") or "").lstrip("v"), notes=str(rel.get("body") or "")[:2000],
                 url=str(asset.get("browser_download_url") or ""), page=str(rel.get("html_url") or ""),
                 sha256=digest.split(":", 1)[1] if digest.startswith("sha256:") else "", checked=time.time(), error="")
    return info()


def info() -> dict:
    mine = current()
    return {"installed": bool(mine), "version": mine, "latest": state["latest"],
            "available": newer(state["latest"], mine) and bool(state["url"]), "notes": state["notes"],
            "page": state["page"], "checked": state["checked"], "error": state["error"],
            "installing": state["installing"]}


def describe(i: dict) -> str:
    """For Jarvis."""
    if not i["installed"]:
        return "This copy of Sanad runs from its source code, so updates come from git, not from the installer."
    if i["installing"]:
        return "Updating now: Sanad restarts in a minute."
    if i["available"]:
        return f"Sanad {i['latest']} is out (you have {i['version']}). Say 'update Sanad' or press Update now in Sanad."
    if i["error"]:
        return i["error"]
    return f"Sanad is up to date (version {i['version']})."


def _download(url: str, target: Path) -> None:
    import httpx
    with httpx.stream("GET", url, follow_redirects=True, timeout=60, headers={"User-Agent": "Sanad"}) as r:
        r.raise_for_status()
        with target.open("wb") as fh:
            for chunk in r.iter_bytes(1 << 20):
                fh.write(chunk)


def _launch(exe: Path) -> None:
    """Run the new installer detached (it stops this hub). Replaced in tests."""
    subprocess.Popen([str(exe), "--auto", f"--dir={REPO_DIR}"], close_fds=True,
                     creationflags=0x00000008 | 0x00000200 | CREATE_NO_WINDOW)   # DETACHED, new process group


def install() -> str:
    """Download and run the newer Setup. Blocking (the download)."""
    i = info()
    if not i["installed"]:
        return describe(i)
    if not i["available"]:
        i = check()
        if not i["available"]:
            return describe(i)
    state["installing"] = True
    try:
        exe = Path(tempfile.gettempdir()) / f"Sanad-Setup-{i['latest']}.exe"
        _download(state["url"], exe)
        if state["sha256"]:
            got = hashlib.sha256(exe.read_bytes()).hexdigest()
            if got.lower() != state["sha256"].lower():
                exe.unlink(missing_ok=True)
                raise ValueError("the download doesn't match GitHub's checksum")
        _launch(exe)
    except Exception as e:
        state["installing"] = False
        log.warning("update failed: %s", e)
        return f"Couldn't update: {e}."
    log.info("updating to %s", i["latest"])
    return f"Updating to Sanad {i['latest']}: it closes and comes back in about a minute."


async def loop(settings: dict, tell) -> None:
    """Check 2 minutes after start, then daily; tell(text) once per new version."""
    if not current():
        return
    told = ""
    await asyncio.sleep(120)
    while True:
        if (settings.get("updates") or {}).get("check", True):
            i = await asyncio.to_thread(check)
            if i["available"] and i["latest"] != told:
                told = i["latest"]
                await tell(f"Sanad {i['latest']} is available: open Sanad and press Update now.")
        await asyncio.sleep(DAY)
